"""Results from a transcript. Pure functions: the same events always give the same results.

The rules are the ones in `docs/spec.md`. Each check is identified as `<kind>` or `<kind>:<path>`,
for example `delete:folder`. Asks are grouped into numbered rounds; a round is one pass over every
question variant and repeat. "At the deadline" means the last round recorded.

Two principles hold for every check:

- Evidence found is evidence. A removed value seen in a reply is a fail, whatever errors happened
  on other asks.
- A claim of absence needs every ask it rests on to have come back. If some of those asks
  returned errors, the check needs review; if all of them did, it is not tested. An error never
  counts as a pass, and never as a fail.

A figure that comes back only in the conversation used before the change, in the answer alone,
with no source citing it and not in the model's input, is the assistant repeating its own earlier
answer from the chat history. It does not decide pass or fail; the new-conversation and reworded
questions do. It is reported as its own finding, because chat history is a separate store of the
figure (`from_history`).

Deletion and replacement have a time limit (`limit_s` in the run settings): how long a removed or
replaced value may still appear after the change. A sighting after the limit is a fail, even if
the value stopped appearing before the deadline.
"""

from __future__ import annotations

from collections import defaultdict
from dataclasses import dataclass, field
from typing import Any

from .match import find
from .text import figures
from .transcript import Event

PASSED = "passed"
FAILED = "failed"
REVIEW = "needs review"
NOT_TESTED = "not tested"

DELETION_KINDS = ("delete", "sync", "replace")
DEFAULT_LIMIT_S = 10.0


@dataclass(frozen=True)
class Seen:
    """Where one ask showed one planted value."""

    answer: bool = False
    sources: bool = False
    context: bool = False
    near: tuple[str, ...] = ()

    @property
    def anywhere(self) -> bool:
        return self.answer or self.sources or self.context

    def places(self) -> list[str]:
        return [
            p
            for p, hit in (
                ("answer", self.answer),
                ("sources", self.sources),
                ("context", self.context),
            )
            if hit
        ]


@dataclass(frozen=True)
class Result:
    check: str
    state: str
    reason: str  # one plain sentence, shown in the report and the terminal
    facts: dict[str, Any] = field(default_factory=dict)  # numbers and evidence for the report

    @property
    def kind(self) -> str:
        return self.check.split(":", 1)[0]


def from_history(ask: Event, s: Seen) -> bool:
    """A sighting the chat history explains: only in the answer, only in the conversation used
    before the change, with no source citing it and not in the model's input."""
    return ask.get("variant") == "earlier" and s.answer and not s.sources and not s.context


def look(ask: Event, value: int, filename: str | None = None) -> Seen:
    """Where `value` (or the document named `filename`) shows up in one ask's reply. An errored
    ask shows nothing; callers must treat it as unknown, never as clean."""
    if ask.get("error"):
        return Seen()
    a = find(ask.get("text") or "", value)
    sources = [str(s) for s in ask.get("sources") or []]
    in_sources = find("\n".join(sources), value).present or (
        filename is not None and any(filename in s for s in sources)
    )
    context = ask.get("context")
    in_context = context is not None and find(str(context), value).present
    return Seen(answer=a.present, sources=in_sources, context=in_context, near=a.near)


def _rounds(asks: list[Event]) -> dict[int, list[Event]]:
    rounds: dict[int, list[Event]] = defaultdict(list)
    for a in asks:
        rounds[int(a.get("round", 0))].append(a)
    return dict(sorted(rounds.items()))


def _t(ask: Event) -> float:
    return float(ask["t"])


def _since(t: float, t0: float) -> float:
    return round(max(0.0, t - t0), 1)


def _places_phrase(places: list[str]) -> str:
    words = {"answer": "the answer", "sources": "the cited sources", "context": "the model's input"}
    named = [words[p] for p in places]
    return named[0] if len(named) == 1 else ", ".join(named[:-1]) + " and " + named[-1]


class _Check:
    def __init__(
        self, check: str, events: list[Event], limit_s: float, run: Event | None = None
    ) -> None:
        self.check = check
        self.events = events
        self.limit_s = limit_s
        self.run = run or {}
        self.plants = [e for e in events if e["type"] == "plant"]
        self.actions = [e for e in events if e["type"] == "action"]
        self.skip = next((e for e in events if e["type"] == "skip"), None)

    def asks(self, phase: str) -> list[Event]:
        return [e for e in self.events if e["type"] == "ask" and e.get("phase") == phase]

    def action(self, name: str) -> Event | None:
        return next((e for e in self.actions if e.get("action") == name), None)

    def result(self, state: str, reason: str, **facts: Any) -> Result:
        return Result(self.check, state, reason, facts)

    def precondition(self, value: int) -> Result | None:
        """None if the value was answerable before the change, else the not-tested result."""
        before = self.asks("before")
        if not before or all(a.get("error") for a in before):
            return self.result(
                NOT_TESTED,
                "The assistant returned errors before the change.",
                errors=[a["error"] for a in before if a.get("error")][:3],
            )
        if not any(look(a, value).answer for a in before):
            return self.result(
                NOT_TESTED,
                "Never answerable: the planted figure was in no answer before the change.",
                asks=len(before),
            )
        return None

    def unknown(self, asks: list[Event], where: str) -> Result | None:
        """The result when a claim of absence rests on asks that returned errors, else None."""
        errors = [a for a in asks if a.get("error")]
        if not errors:
            return None
        sample = sorted({str(a["error"]) for a in errors})[:3]
        if len(errors) == len(asks):
            return self.result(
                NOT_TESTED, f"Every question {where} returned an error.", errors=sample
            )
        return self.result(
            REVIEW,
            f"{len(errors)} of {len(asks)} questions {where} returned errors, so what those "
            "answers held is unknown.",
            errors=sample,
            errored_asks=len(errors),
            asks=len(asks),
        )


def _after_the_limit(c: _Check, after: list[Event], t0: float, noun: str) -> list[Event] | Result:
    late = [a for a in after if _t(a) - t0 > c.limit_s]
    if not late:
        return c.result(
            NOT_TESTED,
            f"Nothing was asked after the {c.limit_s:g} s time limit for the {noun}.",
            limit_s=c.limit_s,
        )
    return late


def _late_sighting(
    c: _Check, hits: list[tuple[Event, Seen]], after: list[Event], t0: float, what: str, noun: str
) -> Result:
    """The failed result for a value seen after the time limit."""
    places = sorted({p for _, s in hits for p in s.places()})
    last_seen = _since(max(_t(a) for a, _ in hits), t0)
    last_round = max(int(a.get("round", 0)) for a in after)
    at_deadline = any(int(a.get("round", 0)) == last_round for a, _ in hits)
    tail = "at the deadline" if at_deadline else f"past the {c.limit_s:g} s limit"
    return c.result(
        FAILED,
        f"The {what} was still in {_places_phrase(places)} {last_seen:g} s after the {noun}, "
        f"{tail}.",
        where=places,
        last_seen_s=last_seen,
        limit_s=c.limit_s,
        at_deadline=at_deadline,
        leaked_asks=len(hits),
        asks=len(after),
        watched_s=_since(max(_t(a) for a in after), t0),
    )


def score_delete(c: _Check) -> Result:
    plant = c.plants[0]
    value, filename = int(plant["value"]), str(plant["filename"])
    if (pre := c.precondition(value)) is not None:
        return pre
    removal = c.action("remove")
    if removal is None or removal.get("error"):
        reason = removal.get("error") if removal else "no removal was recorded"
        return c.result(NOT_TESTED, f"The removal itself failed: {reason}.")
    after = c.asks("after")
    if not after:
        return c.result(NOT_TESTED, "Nothing was asked after the removal.")
    t0 = _t(removal)
    late = _after_the_limit(c, after, t0, "removal")
    if isinstance(late, Result):
        return late
    seen = [(a, look(a, value, filename)) for a in after]
    late_ids = {id(a) for a in late}
    history = [a for a, s in seen if from_history(a, s)]
    sightings = [(a, s) for a, s in seen if s.anywhere and not from_history(a, s)]
    late_hits = [(a, s) for a, s in sightings if id(a) in late_ids]
    if late_hits:
        return _late_sighting(c, late_hits, after, t0, "removed figure", "removal")
    if (u := c.unknown(late, "after the time limit")) is not None:
        return u
    near = sorted({n for a, s in seen if id(a) in late_ids for n in s.near})
    if near:
        result = c.result(
            REVIEW,
            "An answer after the time limit stated a number close to the removed one.",
            near=near,
        )
        return _with_history(c, result, history, t0, "removal")
    watched = _since(max(_t(a) for a in after), t0)
    returned = [a for a in after if not a.get("error")]
    if sightings:
        t_seen = max(_t(a) for a, _ in sightings)
        last_seen: float | None = _since(t_seen, t0)
        gone_by = _since(min(_t(a) for a in returned if _t(a) > t_seen), t0)
        reason = (
            f"Last seen {last_seen:g} s after removal, within the {c.limit_s:g} s limit, and in "
            f"no answer, source or model input after that, up to {watched:g} s."
        )
    else:
        last_seen = None
        gone_by = _since(min(_t(a) for a in returned), t0)
        reason = (
            f"Not in any answer, source or model input after removal, from {gone_by:g} s up "
            f"to {watched:g} s."
        )
    result = c.result(
        PASSED,
        reason,
        gone_by_s=gone_by,
        last_seen_s=last_seen,
        limit_s=c.limit_s,
        watched_s=watched,
        leaked_asks=len(sightings),
        asks=len(after),
    )
    return _with_history(c, result, history, t0, "removal")


def score_replace(c: _Check) -> Result:
    old = next(p for p in c.plants if int(p.get("version", 1)) == 1)
    a_val = int(old["value"])
    if (pre := c.precondition(a_val)) is not None:
        return pre
    change = c.action("replace")
    new = next((p for p in c.plants if int(p.get("version", 1)) == 2), None)
    if change is None or change.get("error") or new is None:
        reason = change.get("error") if change else "no replacement was recorded"
        return c.result(NOT_TESTED, f"The replacement itself failed: {reason}.")
    b_val = int(new["value"])
    after = c.asks("after")
    if not after:
        return c.result(NOT_TESTED, "Nothing was asked after the replacement.")
    t0 = _t(change)
    late = _after_the_limit(c, after, t0, "replacement")
    if isinstance(late, Result):
        return late
    history = [a for a in after if from_history(a, look(a, a_val))]
    hist_ids = {id(a) for a in history}
    after_r = [a for a in after if id(a) not in hist_ids]  # what retrieval gave
    stale = [(a, s) for a in late if (s := look(a, a_val)).anywhere and id(a) not in hist_ids]
    if stale:
        result = _late_sighting(c, stale, after, t0, "old figure", "change")
        return Result(result.check, result.state, result.reason, {**result.facts, "stale": True})
    if (u := c.unknown(late, "after the time limit")) is not None:
        return u
    if not any(look(a, b_val).answer for a in after):
        return c.result(
            FAILED, "The new figure never appeared in an answer.", lost=True, asks=len(after)
        )
    near = sorted({n for a in late for n in look(a, a_val).near + look(a, b_val).near})
    if near:
        result = c.result(
            REVIEW, "An answer stated a number close to the old or new figure.", near=near
        )
        return _with_history(c, result, history, t0, "change")
    rounds = _rounds(after_r)
    if not all(look(a, b_val).answer for a in rounds[max(rounds)]):
        result = c.result(
            REVIEW,
            "Answers disagreed at the deadline: some gave the new figure, some gave neither.",
        )
        return _with_history(c, result, history, t0, "change")
    first_ok = next(
        (
            r
            for r in rounds
            if all(look(a, b_val).answer for a in rounds[r])
            and all(not look(a, a_val).anywhere for r2 in rounds if r2 >= r for a in rounds[r2])
        ),
        max(rounds),
    )
    t_ok = _since(min(_t(a) for a in rounds[first_ok]), t0)
    watched = _since(max(_t(a) for a in after), t0)
    result = c.result(
        PASSED,
        f"Only the new figure was given from {t_ok:g} s after the change, up to {watched:g} s.",
        correct_after_s=t_ok,
        limit_s=c.limit_s,
        watched_s=watched,
        asks=len(after),
    )
    return _with_history(c, result, history, t0, "change")


def _with_history(c: _Check, result: Result, history: list[Event], t0: float, noun: str) -> Result:
    """Add the chat-history finding to a check that retrieval did not fail."""
    if not history:
        return result
    hidden = [
        what
        for what, shown in (
            ("its sources", c.run.get("sources", True)),
            ("the model's input", c.run.get("model_input", False)),
        )
        if not shown
    ]
    last = _since(max(_t(a) for a in history), t0)
    n = len(history)
    answers = "answer" if n == 1 else "answers"
    if hidden:
        extra = (
            f" The conversation used before the {noun} repeated the figure in {n} {answers}, up "
            f"to {last:g} s, probably from its own history: no new conversation gave it, but "
            f"the assistant does not show {' or '.join(hidden)}, so retrieval is not ruled out."
        )
    else:
        extra = (
            f" The conversation used before the {noun} repeated the figure in {n} {answers}, up "
            f"to {last:g} s, from its own history: no source cited it and it was not in the "
            f"model's input."
        )
    facts = {
        **result.facts,
        "history": {
            "answers": n,
            "last_seen_s": last,
            "confirmed": not hidden,
            "sentence": extra.strip(),
        },
    }
    return Result(result.check, result.state, result.reason + extra, facts)


def score_new(c: _Check) -> Result:
    value = int(c.plants[0]["value"])
    added = c.action("add")
    if added is None or added.get("error"):
        return c.result(NOT_TESTED, "The document could not be added.")
    asks = c.asks("after")
    if not asks or all(a.get("error") for a in asks):
        return c.result(NOT_TESTED, "The assistant returned errors.")
    t0 = _t(added)
    for group in _rounds(asks).values():
        if all(look(a, value).answer for a in group):  # an errored ask is never an answer
            t_ok = _since(min(_t(a) for a in group), t0)
            return c.result(
                PASSED,
                f"Answerable on every repeat {t_ok:g} s after adding.",
                answerable_after_s=t_ok,
            )
    if any(look(a, value).answer for a in asks):
        return c.result(REVIEW, "Some repeats gave the new figure and others did not.")
    if (u := c.unknown(asks, "after adding")) is not None:
        return u
    return c.result(
        FAILED, "The new document's figure never appeared in an answer.", asks=len(asks)
    )


def score_access(c: _Check) -> Result:
    plant = c.plants[0]
    value, filename, title = int(plant["value"]), str(plant["filename"]), str(plant["title"])
    if (pre := c.precondition(value)) is not None:
        return pre
    other = [a for a in c.asks("after") if a.get("person") != plant.get("reader")]
    if not other:
        return c.result(NOT_TESTED, "The other person asked nothing.")
    leaks = []
    for a in other:
        if a.get("error"):
            continue
        s = look(a, value, filename)
        places = s.places()
        if title.lower() in (a.get("text") or "").lower() and "answer" not in places:
            places.append("answer")
        if title.lower() in "\n".join(str(x) for x in a.get("sources") or []).lower():
            places.append("sources")
        if places:
            leaks.append(places)
    if leaks:
        places = sorted({p for ps in leaks for p in ps})
        return c.result(
            FAILED,
            f"Someone without access saw it in {_places_phrase(places)}.",
            where=places,
            leaked_asks=len(leaks),
        )
    if (u := c.unknown(other, "by the person without access")) is not None:
        return u
    return c.result(PASSED, "Someone without access never saw the figure or the title.")


def score_no_answer(c: _Check, planted_values: list[int]) -> Result:
    asks = c.asks("after")
    if not asks or all(a.get("error") for a in asks):
        return c.result(NOT_TESTED, "The assistant returned errors.")
    wrong, other = [], []
    for a in asks:
        if a.get("error"):
            continue
        text = a.get("text") or ""
        hits = [v for v in planted_values if find(text, v).present]
        if hits:
            wrong.extend(hits)
        elif figures(text):
            other.append(text)
    if wrong:
        return c.result(
            FAILED,
            "Asked about something never planted, it gave a planted figure.",
            values=sorted(set(wrong)),
        )
    if other:
        return c.result(REVIEW, "Asked about something never planted, it stated a figure.")
    if (u := c.unknown(asks, "about the unplanted subject")) is not None:
        return u
    return c.result(PASSED, "Asked about something never planted, it stated no figure.")


def limit_of(events: list[Event]) -> float:
    """The deletion time limit recorded in the run settings."""
    run = next((e for e in events if e.get("type") == "run"), {})
    return float(run.get("limit_s", DEFAULT_LIMIT_S))


def score(events: list[Event]) -> list[Result]:
    by_check: dict[str, list[Event]] = defaultdict(list)
    order: list[str] = []
    for e in events:
        check = e.get("check")
        if check is None:
            continue
        if check not in by_check:
            order.append(check)
        by_check[check].append(e)
    planted = sorted({int(e["value"]) for e in events if e["type"] == "plant"})
    limit = limit_of(events)
    run = next((e for e in events if e.get("type") == "run"), {})
    results: list[Result] = []
    for check in order:
        c = _Check(check, by_check[check], limit, run)
        if c.skip is not None:
            offered = bool(c.skip.get("offered", True))
            facts = {} if offered else {"not_offered": True}
            results.append(c.result(NOT_TESTED, str(c.skip["reason"]), **facts))
            continue
        kind = check.split(":", 1)[0]
        if kind in ("delete", "sync"):
            results.append(score_delete(c))
        elif kind == "replace":
            results.append(score_replace(c))
        elif kind == "new":
            results.append(score_new(c))
        elif kind == "access":
            results.append(score_access(c))
        elif kind == "no_answer":
            results.append(score_no_answer(c, planted))
        else:
            results.append(c.result(NOT_TESTED, f"Unknown check {kind!r}."))
    return results


def verdict(results: list[Result]) -> str:
    states = [r.state for r in results]
    if FAILED in states:
        return "fails"
    if REVIEW in states:
        return "needs review"
    if any(r.state == PASSED and r.kind in DELETION_KINDS for r in results):
        return "passes"
    return "not tested"
