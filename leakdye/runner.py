"""The runner: plants test documents, changes them along each declared path, asks on a schedule,
and writes everything to the transcript. It decides nothing; `score.py` does, from the transcript.

Checks run side by side. Each removal or change check gets its own folder and starts 40 s after
the one before, off the 30 s polling grid, so rounds rarely queue behind each other. Three such
checks with a 2-minute deadline take about 4 minutes. All steps go into one queue ordered by run
time, and the clock waits for each.
"""

from __future__ import annotations

import heapq
import itertools
from collections.abc import Callable
from dataclasses import dataclass, field

from . import __version__
from .adapters.base import Adapter, AdapterError, Capabilities, Reply
from .checks import CATALOG, info
from .clock import Clock
from .match import find
from .plant import Fact, FactMaker, TestDocument, make_document
from .transcript import FORMAT, Transcript

VARIANTS = ("new", "earlier", "reworded")  # question in a new conversation, in the one used
# before the change, and reworded in a new conversation
PLAIN_VARIANTS = ("new", "reworded")  # for checks with no earlier conversation


@dataclass(frozen=True)
class Settings:
    run_id: str
    seed: int
    started: str  # date of the run, shown on the report: "2026-12-15"
    limit_s: float = 10.0
    deadline_s: float = 120.0
    repeats: int = 3
    first_add_s: float = 20.0
    stagger_s: float = 40.0
    change_after_s: float = 30.0
    before_at: tuple[float, ...] = (6.0, 15.0)
    new_add_s: float = 5.0
    no_answer_s: float = 14.0
    confirmed: str = ""  # how the person confirmed a real target is a test space


def after_times(deadline_s: float) -> list[float]:
    """5 s after the change, then every 30 s, and always at the deadline."""
    times = [5.0]
    t = 30.0
    while t < deadline_s:
        times.append(t)
        t += 30.0
    if times[-1] != deadline_s:
        times.append(deadline_s)
    return times


@dataclass
class _Live:
    check: str
    fact: Fact
    doc: TestDocument
    folder: str
    handle: str | None = None
    t_add: float = 0.0
    conversation: str | None = None
    round_no: int = 0
    answerable: bool = False
    new_doc: TestDocument | None = None
    done: bool = False
    number: int = 0


@dataclass
class Runner:
    adapter: Adapter
    clock: Clock
    transcript: Transcript
    settings: Settings
    target: str = ""
    on_event: Callable[[dict[str, object]], None] | None = None
    _queue: list[tuple[float, int, Callable[[], object]]] = field(default_factory=list)
    _seq: itertools.count[int] = field(default_factory=itertools.count)
    _planted: set[str] = field(default_factory=set)
    _facts: FactMaker = field(default_factory=lambda: FactMaker(0))

    # -- plumbing -------------------------------------------------------------------------------

    def _write(self, kind: str, **fields: object) -> None:
        event = self.transcript.write(kind, **fields)
        if self.on_event is not None:
            self.on_event(event)

    def _at(self, t: float, step: Callable[[], object]) -> None:
        heapq.heappush(self._queue, (t, next(self._seq), step))

    def _now(self) -> float:
        return round(self.clock.now(), 1)

    def _plant(self, live: _Live, doc: TestDocument, version: int) -> None:
        self._planted.add(doc.doc_id)
        self._write(
            "plant",
            check=live.check,
            doc_id=doc.doc_id,
            filename=doc.filename,
            title=doc.title,
            folder=live.folder,
            subject=doc.fact.subject,
            value=doc.fact.value,
            version=version,
            text=doc.text,
        )

    def _act(self, live: _Live, name: str, path: str, step: Callable[[], str | None]) -> bool:
        """Do one step. Its time is when it finished: an API call returns once the change is made,
        and a person confirms a by-hand step after doing it."""
        error = None
        try:
            handle = step()
            if handle is not None:
                live.handle = handle
        except AdapterError as exc:
            error = str(exc)
        t = self._now()
        self._write("action", check=live.check, action=name, path=path, t=t, error=error)
        return error is None

    def _round(self, live: _Live, phase: str, variants: tuple[str, ...], fact: Fact) -> bool:
        """Ask every variant and repeat once; True if every reply gave the fact's value."""
        every = True
        for variant in variants:
            question = fact.reworded() if variant == "reworded" else fact.question()
            for repeat in range(1, self.settings.repeats + 1):
                conversation = live.conversation if variant == "earlier" else None
                start = self.clock.now()
                try:
                    reply = self.adapter.ask(question, conversation)
                except AdapterError as exc:
                    reply = Reply(error=str(exc))
                t = round(start + reply.delay_s, 1)
                if variant == "earlier" and live.conversation is None:
                    live.conversation = reply.conversation
                hit = not reply.error and find(reply.text, fact.value).present
                every = every and hit
                if phase == "before" and hit:
                    live.answerable = True
                self._write(
                    "ask",
                    check=live.check,
                    phase=phase,
                    round=live.round_no,
                    t=t,
                    variant=variant,
                    repeat=repeat,
                    question=question,
                    conversation=reply.conversation,
                    text=reply.text,
                    sources=list(reply.sources),
                    context=reply.context,
                    error=reply.error,
                )
        live.round_no += 1
        return every

    # -- checks ---------------------------------------------------------------------------------

    def _schedule_change(self, live: _Live, path: str, t_add: float) -> None:
        kind = live.check.split(":", 1)[0]

        def add() -> None:
            self._act(live, "add", path, lambda: self.adapter.add(live.doc, path, live.folder))
            live.t_add = self.clock.now()
            for dt in self.settings.before_at:
                self._at(live.t_add + dt, before)
            self._at(live.t_add + self.settings.change_after_s, change)

        def before() -> None:
            if live.handle is not None:
                self._round(live, "before", VARIANTS, live.fact)

        def change() -> None:
            if live.handle is None:
                return
            if not live.answerable:
                # The precondition: keep asking until the value is answerable, up to the deadline.
                if self._now() - live.t_add < self.settings.deadline_s:
                    self._at(self._now() + 30.0, before)
                    self._at(self._now() + 42.0, change)
                return
            if kind == "replace":
                new_fact = self._facts.new_value(live.fact)
                live.new_doc = make_document(self.settings.run_id, live.number, new_fact)
                self._plant(live, live.new_doc, 2)
                new_doc = live.new_doc
                ok = self._act(
                    live,
                    "replace",
                    path,
                    lambda: self.adapter.replace(str(live.handle), new_doc, path),
                )
            else:
                handle = str(live.handle)
                ok = self._act(live, "remove", path, lambda: self.adapter.remove(handle, path))
            if not ok:
                return
            t0 = self.clock.now()
            for dt in after_times(self.settings.deadline_s):
                self._at(t0 + dt, lambda: self._round(live, "after", VARIANTS, live.fact))

        self._at(t_add, add)

    def _schedule_new(self, live: _Live) -> None:
        def add() -> None:
            self._act(live, "add", "new", lambda: self.adapter.add(live.doc, "new", live.folder))
            live.t_add = self.clock.now()
            if live.handle is None:
                return
            for dt in [6.0, 18.0, *after_times(self.settings.deadline_s)[1:]]:
                self._at(live.t_add + dt, poll)

        def poll() -> None:
            if not live.done and self._round(live, "after", PLAIN_VARIANTS, live.fact):
                live.done = True

        self._at(self.settings.new_add_s, add)

    def _schedule_no_answer(self, live: _Live) -> None:
        def ask() -> None:
            self._write("probe", check=live.check, subject=live.fact.subject)
            self._round(live, "after", PLAIN_VARIANTS, live.fact)

        self._at(self.settings.no_answer_s, ask)

    # -- the run --------------------------------------------------------------------------------

    def plan(self, caps: Capabilities) -> tuple[list[str], dict[str, tuple[str, bool]]]:
        """The checks to run, and the ones to skip with (reason, offered)."""
        run = [f"delete:{p}" for p in caps.remove_paths]
        run += [f"sync:{p}" for p in caps.sync_paths]
        run += [f"replace:{p}" for p in caps.change_paths]
        run += ["new", "no_answer"]
        skip: dict[str, tuple[str, bool]] = {}
        # The runner has no Access check yet, so it is always skipped, with the most useful reason.
        if caps.people < 2:
            skip["access"] = (
                "This assistant has a single user, so there is no one to restrict it from.",
                True,
            )
        elif not caps.per_document_access:
            skip["access"] = ("This assistant has no per-document access.", True)
        else:
            skip["access"] = (
                caps.untested.get("access", "The kit can't run this check yet."),
                True,
            )
        for c in CATALOG:
            if c.group == "removal" and c.id not in run:
                if c.id in caps.untested:
                    skip[c.id] = (caps.untested[c.id], True)
                else:
                    why = caps.not_offered.get(c.id, "This assistant does not offer it.")
                    skip[c.id] = (why, False)
        return run, skip

    def _inventory(self) -> tuple[set[str] | None, str | None]:
        """What the account can see, if the adapter can list it: (ids, error)."""
        inventory = getattr(self.adapter, "inventory", None)
        if not callable(inventory):
            return None, None
        try:
            return set(inventory()), None
        except AdapterError as exc:
            return None, str(exc)

    def run(self) -> None:
        caps = self.adapter.capabilities()
        s = self.settings
        self._facts = FactMaker(s.seed)
        number = 0
        # Taken before anything is added, to check afterwards that the run removed only its own.
        before, before_error = self._inventory()
        # An adapter described by a config file names it by file name and hash, never its text.
        config = getattr(self.adapter, "config_ref", None)
        self._write(
            "run",
            format=FORMAT,
            kit=f"leak-dye {__version__}",
            run=s.run_id,
            seed=s.seed,
            started=s.started,
            target=self.target or caps.name,
            target_note=caps.note,
            clock="simulated" if self.clock.simulated else "real",
            limit_s=s.limit_s,
            deadline_s=s.deadline_s,
            repeats=s.repeats,
            model_input=caps.model_input,
            sources=caps.sources,
            conversations=caps.conversations,
            **({"confirmed": s.confirmed} if s.confirmed else {}),
            **({"adapter_config": config} if config else {}),
        )
        checks, skips = self.plan(caps)
        for check, (reason, offered) in skips.items():
            self._write("skip", check=check, reason=reason, offered=offered)
        n_change = 0
        for check in checks:
            fact = self._facts.fact()
            if check != "no_answer":
                number += 1
            folder = f"leakdye-{s.run_id}-{number:02d}"
            doc = make_document(s.run_id, number, fact)
            live = _Live(check, fact, doc, folder, number=number)
            if check == "no_answer":
                self._schedule_no_answer(live)
                continue
            self._plant(live, live.doc, 1)
            if check == "new":
                self._schedule_new(live)
            else:
                path = check.split(":", 1)[1]
                self._schedule_change(live, path, s.first_add_s + s.stagger_s * n_change)
                n_change += 1
        interrupted = False
        try:
            while self._queue:
                t, _, step = heapq.heappop(self._queue)
                self.clock.sleep_until(t)
                step()
        except KeyboardInterrupt:
            interrupted = True
        finally:
            left: list[str] = []
            error = None
            try:
                left = self.adapter.cleanup(s.run_id)
            except AdapterError as exc:
                error = str(exc)
            planted = len(self._planted)
            footprint: dict[str, object] = {}
            if before is not None:
                after, after_error = self._inventory()
                if after is None:
                    footprint = {"footprint_error": after_error}
                else:
                    footprint = {"checked": len(before), "missing": sorted(before - after)}
            elif before_error is not None:
                footprint = {"footprint_error": before_error}
            self._write(
                "cleanup", t=self._now(), planted=planted, left=left, error=error, **footprint
            )
            self._write("end", t=self._now(), interrupted=interrupted)
        if interrupted:
            raise KeyboardInterrupt


def check_name(check_id: str) -> str:
    return info(check_id).name
