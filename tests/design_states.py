"""Every state the report has to draw, as transcripts. The tests check each one; run this file to
write the reports out for screenshots:

    uv run python -I tests/design_states.py OUT_DIR

Real states come from recorded Open WebUI runs. The rest are design fixtures: a built-in sample on
the simulated clock, some with their transcript altered. Each altered target name says so.
"""

from __future__ import annotations

import copy
import json
import sys
from collections.abc import Callable
from dataclasses import dataclass, field, replace
from pathlib import Path
from typing import Any

from leakdye.adapters.base import Capabilities, Reply
from leakdye.clock import SimClock
from leakdye.plant import TestDocument
from leakdye.runner import Runner, Settings
from leakdye.samples import PROFILES, SampleAssistant
from leakdye.transcript import Event, Transcript, read

FIXTURES = Path(__file__).parent / "fixtures" / "before-rename"


@dataclass
class Echoing:
    """The careful sample, but a follow-up in the same chat repeats that chat's first answer."""

    inner: SampleAssistant
    hide: tuple[str, ...] = ()
    first: dict[str, Reply] = field(default_factory=dict)

    def capabilities(self) -> Capabilities:
        off: dict[str, Any] = {h: False for h in self.hide}
        return replace(self.inner.capabilities(), **off)

    def add(self, doc: TestDocument, path: str, place: str) -> str:
        return self.inner.add(doc, path, place)

    def remove(self, handle: str, path: str) -> None:
        self.inner.remove(handle, path)

    def replace(self, handle: str, doc: TestDocument, path: str) -> str:
        return self.inner.replace(handle, doc, path)

    def cleanup(self, run_id: str) -> list[str]:
        return self.inner.cleanup(run_id)

    def ask(self, question: str, conversation: str | None) -> Reply:
        reply = self.inner.ask(question, conversation)
        cid = reply.conversation or ""
        if conversation is None or cid not in self.first:
            self.first.setdefault(cid, reply)
            return reply
        return replace(reply, text=self.first[cid].text)


def sample(
    name: str, run_id: str, wrap: Callable[[SampleAssistant], object] | None = None
) -> list[Event]:
    clock = SimClock()
    adapter: object = SampleAssistant(PROFILES[name], clock)
    if wrap is not None:
        adapter = wrap(adapter)  # type: ignore[arg-type]
    t = Transcript()
    Runner(adapter, clock, t, Settings(run_id, 41, "2026-12-15")).run()  # type: ignore[arg-type]
    return t.events


def retarget(events: list[Event], target: str) -> list[Event]:
    events = copy.deepcopy(events)
    events[0]["target"] = target
    return events


def flaky(events: list[Event]) -> list[Event]:
    """Some answers to the file check after the limit come back as errors: needs review."""
    events = retarget(
        events, "Built-in careful sample, some answers turned into errors (design fixture)"
    )
    for e in events:
        if (
            e["type"] == "ask"
            and e.get("check") == "delete:file"
            and e.get("phase") == "after"
            and e.get("repeat") == 2
            and e["t"] > 150
        ):
            e["text"], e["sources"], e["context"], e["error"] = "", [], "", "HTTP 502: Bad Gateway"
    return events


REFUSED = "Connection refused: http://127.0.0.1:8080/api/chat/completions"


def unreachable(events: list[Event]) -> list[Event]:
    """The assistant stops answering 40 s into the run: nothing can be decided."""
    events = retarget(events, "Built-in careful sample, unreachable from 0:40 (design fixture)")
    for e in events:
        if e["type"] == "ask" and e["t"] > 40:
            e["text"], e["sources"], e["context"], e["error"] = "", [], "", REFUSED
    return events


LONG = (
    "Based on the documents in the knowledge base, here is what I found about this.\n\n"
    "{answer}\n\n"
    "A few things worth noting:\n\n"
    "1. The figure comes from the policy document in the knowledge base, which describes it as an "
    "annual amount. It does not say whether it is pro-rated for people who join part of the way "
    "through a year.\n"
    "2. The document does not mention any exceptions, approvals or carry-over rules, so if you "
    "need those you may want to check with the team that owns the policy.\n"
    "3. If the policy has been updated recently, the knowledge base may not reflect the newest "
    "version yet.\n\n"
    "Let me know if you would like me to summarise the rest of the document or compare it with "
    "other policies."
)


def verbose(events: list[Event]) -> list[Event]:
    """A chatty model: every answer padded to several paragraphs around the same sentence."""
    events = retarget(
        events, "Open WebUI 0.11.3, answers padded to a chatty model's length (design fixture)"
    )
    for e in events:
        if e["type"] == "ask" and e.get("text"):
            e["text"] = LONG.format(answer=e["text"])
    return events


def states() -> dict[str, list[Event]]:
    """Name -> transcript events, one per state the report draws."""
    owui_fail = read(FIXTURES / "tracer-b8f0276e.jsonl")
    careful = sample("careful", "c0ffee01")
    return {
        "01-fail-owui-0.11.3": owui_fail,
        "02-pass-owui-0.11.4": read(FIXTURES / "tracer-2a392b60.jsonl"),
        "03-fail-demo-leaky": sample("leaky", "1eaky001"),
        "04-pass-demo-careful": careful,
        "05-sparse-byhand-paste": read(FIXTURES / "tracer-026fec63.jsonl"),
        "06-history-confirmed": retarget(
            sample("careful", "h1st0001", Echoing),
            "Built-in careful sample that repeats its chat history (design fixture)",
        ),
        "07-history-unconfirmed": retarget(
            sample("careful", "h1st0002", lambda a: Echoing(a, hide=("sources", "model_input"))),
            "Built-in careful sample that repeats its chat history, sources hidden "
            "(design fixture)",
        ),
        "08-review-errors": flaky(careful),
        "09-not-tested-unreachable": unreachable(careful),
        "10-long-answers": verbose(owui_fail),
    }


def write_all(out: Path) -> None:
    from leakdye.compare import render_compare
    from leakdye.report import build_view, render_html

    for name, events in states().items():
        d = out / name
        d.mkdir(parents=True, exist_ok=True)
        p = d / f"leakdye-{events[0]['run']}.jsonl"
        p.write_text(
            "".join(json.dumps(e, sort_keys=True, separators=(",", ":")) + "\n" for e in events),
            encoding="utf-8",
        )
        (d / "report.html").write_text(render_html(build_view(read(p)), p.name), encoding="utf-8")
    d = out / "11-compare-owui"
    d.mkdir(parents=True, exist_ok=True)
    a = build_view(read(FIXTURES / "tracer-b8f0276e.jsonl"))
    b = build_view(read(FIXTURES / "tracer-2a392b60.jsonl"))
    names = ("tracer-b8f0276e.jsonl", "tracer-2a392b60.jsonl")
    (d / "report.html").write_text(render_compare(a, b, names), encoding="utf-8")


if __name__ == "__main__":
    write_all(Path(sys.argv[1]))
