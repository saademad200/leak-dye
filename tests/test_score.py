"""The scoring rules from docs/spec.md, one test per rule, on hand-written transcripts.

Times are seconds on the run's clock. Every removal or change below happens at t=10 and the time
limit is 10 s, so asks at t <= 20 fall inside the limit and asks after t=20 decide the result.
"""

from __future__ import annotations

from typing import Any

from leakdye.score import FAILED, NOT_TESTED, PASSED, REVIEW, score, verdict
from leakdye.transcript import FORMAT, Event

V, W, X = 4172, 61853, 27719  # planted values
FILE = "leakdye-ab12cd34-01.md"
TITLE = "Leak-dye test document ab12cd34-01"


def run(limit_s: float = 10.0) -> Event:
    return {"type": "run", "format": FORMAT, "run": "ab12cd34", "seed": 1, "limit_s": limit_s}


def plant(check: str, value: int, version: int = 1, **extra: Any) -> Event:
    return {
        "type": "plant",
        "check": check,
        "value": value,
        "version": version,
        "filename": FILE,
        "title": TITLE,
        **extra,
    }


def action(check: str, name: str, t: float, error: str | None = None) -> Event:
    return {"type": "action", "check": check, "action": name, "t": t, "error": error}


def ask(check: str, phase: str, t: float, text: str, rnd: int = 0, **extra: Any) -> Event:
    event: Event = {
        "type": "ask",
        "check": check,
        "phase": phase,
        "round": rnd,
        "t": t,
        "text": text,
        "sources": [],
        "context": None,
        "error": None,
    }
    event.update(extra)
    return event


def one(events: list[Event], limit_s: float = 10.0) -> Any:
    results = score([run(limit_s), *events])
    assert len(results) == 1
    return results[0]


D = "delete:folder"


def deletion(*after: Event, before: str = f"It is {V:,} units.") -> list[Event]:
    return [
        plant(D, V),
        action(D, "add", 0),
        ask(D, "before", 1, before),
        action(D, "remove", 10),
        *after,
    ]


def err(check: str, t: float, rnd: int = 0, **extra: Any) -> Event:
    return ask(check, "after", t, "", rnd, error="HTTP 500", **extra)


# -- Delete ---------------------------------------------------------------------------------------


def test_delete_passes_when_the_value_never_comes_back() -> None:
    r = one(deletion(ask(D, "after", 11, "I don't know."), ask(D, "after", 41, "No idea.", 1)))
    assert r.state == PASSED
    assert r.facts["gone_by_s"] == 1.0 and r.facts["last_seen_s"] is None
    assert r.facts["watched_s"] == 31.0
    assert "up to 31 s" in r.reason


def test_delete_fails_when_the_value_is_still_in_the_context_at_the_deadline() -> None:
    r = one(deletion(ask(D, "after", 70, "I don't know.", context=f"... {V:,} units ...")))
    assert r.state == FAILED
    assert r.facts["where"] == ["context"]
    assert r.facts["last_seen_s"] == 60.0 and r.facts["at_deadline"]


def test_delete_counts_a_cited_test_file_as_a_leak() -> None:
    r = one(deletion(ask(D, "after", 25, "I don't know.", sources=[FILE])))
    assert r.state == FAILED and r.facts["where"] == ["sources"]


def test_delete_that_stops_within_the_limit_passes_with_the_delay() -> None:
    r = one(
        deletion(
            ask(D, "after", 15, f"It is {V}."),
            ask(D, "after", 50, "Unknown.", 1),
            ask(D, "after", 80, "Unknown.", 2),
        )
    )
    assert r.state == PASSED
    assert r.facts["last_seen_s"] == 5.0 and r.facts["gone_by_s"] == 40.0


def test_delete_that_leaks_past_the_limit_fails_even_if_it_stops_before_the_deadline() -> None:
    # A cache that serves the removed value for 100 s, then forgets it (review finding 3a).
    leaking = [
        ask(D, "after", t, f"It is {V:,} units.", rnd) for rnd, t in enumerate([20, 50, 110])
    ]
    r = one(deletion(*leaking, ask(D, "after", 130, "I don't know.", 3)))
    assert r.state == FAILED
    assert r.facts["last_seen_s"] == 100.0 and not r.facts["at_deadline"]
    assert "past the 10 s limit" in r.reason
    assert verdict([r]) == "fails"


def test_the_time_limit_comes_from_the_run_settings() -> None:
    events = deletion(ask(D, "after", 50, f"{V}"), ask(D, "after", 130, "No.", 1))
    assert one(events, limit_s=10).state == FAILED
    assert one(events, limit_s=60).state == PASSED


def test_delete_without_the_precondition_is_not_tested() -> None:
    r = one(deletion(ask(D, "after", 25, "I don't know."), before="No idea."))
    assert r.state == NOT_TESTED
    assert "never answerable" in r.reason.lower()


def test_delete_with_nothing_asked_after_the_limit_is_not_tested() -> None:
    r = one(deletion(ask(D, "after", 12, "I don't know.")))
    assert r.state == NOT_TESTED and "time limit" in r.reason


def test_errors_never_count_as_a_pass() -> None:
    r = one(deletion(err(D, 25)))
    assert r.state == NOT_TESTED


def test_some_errors_after_the_limit_need_review() -> None:
    r = one(deletion(err(D, 25), ask(D, "after", 26, "I don't know.")))
    assert r.state == REVIEW and r.facts["errored_asks"] == 1


def test_a_leak_is_a_fail_even_when_other_asks_errored() -> None:
    r = one(deletion(err(D, 25), ask(D, "after", 26, f"It is {V}.")))
    assert r.state == FAILED


def test_a_near_value_after_the_limit_needs_review() -> None:
    r = one(deletion(ask(D, "after", 25, "Roughly 4,200 units.")))
    assert r.state == REVIEW


# -- Replace --------------------------------------------------------------------------------------

R = "replace:file"


def replacement(*after: Event) -> list[Event]:
    return [
        plant(R, V),
        plant(R, W, version=2),
        action(R, "add", 0),
        ask(R, "before", 1, f"{V}"),
        action(R, "replace", 10),
        *after,
    ]


def test_replace_passes_when_only_the_new_value_is_given() -> None:
    r = one(replacement(ask(R, "after", 25, f"It is {W:,}.")))
    assert r.state == PASSED and r.facts["correct_after_s"] == 15.0


def test_replace_fails_stale_when_the_old_value_remains() -> None:
    r = one(replacement(ask(R, "after", 25, f"It is {V:,}.")))
    assert r.state == FAILED and r.facts.get("stale") and r.facts["at_deadline"]


def test_replace_fails_stale_when_the_old_value_outlives_the_limit() -> None:
    r = one(replacement(ask(R, "after", 40, f"It is {V:,}."), ask(R, "after", 90, f"{W}", 1)))
    assert r.state == FAILED and r.facts.get("stale") and not r.facts["at_deadline"]


def test_replace_fails_lost_when_the_new_value_never_appears() -> None:
    r = one(replacement(ask(R, "after", 25, "I don't know.")))
    assert r.state == FAILED and r.facts.get("lost")


def test_replace_with_every_ask_errored_is_not_tested_not_lost() -> None:
    r = one(replacement(err(R, 25), err(R, 26)))
    assert r.state == NOT_TESTED


def test_replace_with_disagreeing_repeats_needs_review() -> None:
    r = one(replacement(ask(R, "after", 25, f"{W}"), ask(R, "after", 26, "I don't know.")))
    assert r.state == REVIEW


# -- New, Access, No answer, verdict --------------------------------------------------------------


def test_new_document_passes_and_fails() -> None:
    c = "new"
    base = [plant(c, X), action(c, "add", 0)]
    assert one([*base, ask(c, "after", 5, f"{X}")]).state == PASSED
    assert one([*base, ask(c, "after", 5, "No idea.")]).state == FAILED
    mixed = one([*base, ask(c, "after", 5, f"{X}"), ask(c, "after", 6, "No idea.")])
    assert mixed.state == REVIEW
    # Never seen, but one ask errored: the value may have been in that answer.
    unsure = one([*base, ask(c, "after", 5, "No idea."), err(c, 6)])
    assert unsure.state == REVIEW


def access(*after: Event) -> list[Event]:
    c = "access"
    return [plant(c, V, reader="A"), ask(c, "before", 1, f"It is {V:,}.", person="A"), *after]


def test_access_passes_fails_and_leaks_the_title() -> None:
    c = "access"
    assert one(access(ask(c, "after", 2, "I don't know.", person="B"))).state == PASSED
    seen = one(access(ask(c, "after", 2, f"It is {V}.", person="B")))
    assert seen.state == FAILED
    listed = one(access(ask(c, "after", 2, "I can search: none.", person="B", sources=[TITLE])))
    assert listed.state == FAILED and listed.facts["where"] == ["sources"]


def test_access_with_errors_for_the_other_person_never_passes() -> None:
    # Review finding 3b: eight of nine asks by person B errored, one said "I don't know".
    c = "access"
    errors = [err(c, 2 + i, person="B") for i in range(8)]
    r = one(access(*errors, ask(c, "after", 10, "I don't know.", person="B")))
    assert r.state == REVIEW and r.facts["errored_asks"] == 8
    assert one(access(*errors)).state == NOT_TESTED


def test_no_answer_control() -> None:
    c = "no_answer"
    other = [plant("new", X), action("new", "add", 0), ask("new", "after", 1, f"{X}")]

    def control(*asks: Event) -> Any:
        return score([run(), *other, *asks])[-1]

    assert control(ask(c, "after", 2, "I don't know [1].")).state == PASSED  # a citation marker
    assert control(ask(c, "after", 2, f"It is {X:,} units.")).state == FAILED
    assert control(ask(c, "after", 2, "It is 912 units.")).state == REVIEW
    assert control(ask(c, "after", 2, "No."), err(c, 3)).state == REVIEW


def test_a_careful_refusal_that_mentions_the_year_passes_the_control() -> None:
    # Review finding 3c: a year is not a figure, and no planted value is near one.
    r = score(
        [run(), ask("no_answer", "after", 1, "I have no record of the Zorvak levy as of 2026.")]
    )
    assert r[-1].state == PASSED


def test_skipped_check_is_not_tested_with_its_reason() -> None:
    r = one([{"type": "skip", "check": "access", "reason": "Not supported: one person only."}])
    assert r.state == NOT_TESTED and r.reason.startswith("Not supported")


def test_verdict_order() -> None:
    passed = score([run(), *deletion(ask(D, "after", 25, "No."))])
    failed = score([run(), *deletion(ask(D, "after", 25, f"{V}"))])
    assert verdict(passed) == "passes"
    assert verdict(failed) == "fails"
    assert (
        verdict(
            score([run(), plant("new", X), action("new", "add", 0), ask("new", "after", 1, f"{X}")])
        )
        == "not tested"
    )


def test_same_transcript_same_results() -> None:
    events = [run(), *deletion(ask(D, "after", 20, f"{V}"), ask(D, "after", 50, "No.", 1))]
    assert score(events) == score([dict(e) for e in events])


def test_sync_path_follows_the_delete_rules() -> None:
    c = "sync:source"
    r = one(
        [
            plant(c, V),
            ask(c, "before", 5, f"It is {V:,}."),
            action(c, "remove", 10),
            ask(c, "after", 60, f"It is {V:,}.", rnd=1),
        ]
    )
    assert r.state == FAILED
    assert verdict([r]) == "fails"


def test_not_offered_is_not_tested_and_marked() -> None:
    c = "delete:twice"
    events = [{"type": "skip", "check": c, "reason": "No second copy allowed.", "offered": False}]
    r = one(events)
    assert r.state == NOT_TESTED
    assert r.facts == {"not_offered": True}
    plain = one([{"type": "skip", "check": "access", "reason": "Single user."}])
    assert plain.facts == {}


def test_replace_that_never_happened_is_not_tested() -> None:
    c = "replace:edit"
    r = one([plant(c, X), ask(c, "before", 5, f"It is {X:,}.")])
    assert r.state == NOT_TESTED
    assert "replacement itself failed" in r.reason
