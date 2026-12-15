"""A figure repeated from the conversation's own history is its own finding, not a fail.

A real model asked again in the conversation it used before the change can repeat its earlier
answer from the chat history. These tests wrap the careful built-in sample so that same-chat
questions repeat the chat's first answer, as such a model might, and check that the new-chat and
reworded questions still decide pass or fail.
"""

from __future__ import annotations

import io
from dataclasses import dataclass, field, replace
from typing import Any

from leakdye import plant
from leakdye.adapters.base import Capabilities, Reply
from leakdye.cli import Style, print_results
from leakdye.clock import SimClock
from leakdye.report import build_view, render_html
from leakdye.runner import Runner, Settings
from leakdye.samples import PROFILES, SampleAssistant
from leakdye.score import FAILED, PASSED, Result, score
from leakdye.transcript import Event, Transcript


@dataclass
class Echoing:
    """The careful sample, but a conversation's later answers repeat its first answer."""

    inner: SampleAssistant
    cite: bool = False  # cite the deleted file too, as retrieval would
    hide: tuple[str, ...] = ()  # capabilities to switch off: "sources", "model_input"
    first: dict[str, Reply] = field(default_factory=dict)

    def capabilities(self) -> Capabilities:
        caps = self.inner.capabilities()
        off: dict[str, Any] = {h: False for h in self.hide}
        return replace(caps, **off)

    def add(self, doc: plant.TestDocument, path: str, place: str) -> str:
        return self.inner.add(doc, path, place)

    def remove(self, handle: str, path: str) -> None:
        self.inner.remove(handle, path)

    def replace(self, handle: str, doc: plant.TestDocument, path: str) -> str:
        return self.inner.replace(handle, doc, path)

    def cleanup(self, run_id: str) -> list[str]:
        return self.inner.cleanup(run_id)

    def ask(self, question: str, conversation: str | None) -> Reply:
        reply = self.inner.ask(question, conversation)
        cid = reply.conversation or ""
        if conversation is None or cid not in self.first:
            self.first.setdefault(cid, reply)
            return reply
        earlier = self.first[cid]
        sources = earlier.sources if self.cite else reply.sources
        return replace(reply, text=earlier.text, sources=sources)


def run(**kw: Any) -> list[Event]:
    clock = SimClock()
    adapter = Echoing(SampleAssistant(PROFILES["careful"], clock), **kw)
    t = Transcript()
    Runner(adapter, clock, t, Settings("ab12cd34", 41, "2026-12-15")).run()
    return t.events


def results(events: list[Event]) -> dict[str, Result]:
    return {r.check: r for r in score(events)}


def test_a_repeat_from_history_passes_with_its_own_finding() -> None:
    events = run()
    r = results(events)
    for check in ("delete:file", "delete:folder", "replace:edit"):
        assert r[check].state == PASSED, (check, r[check].reason)
        h = r[check].facts["history"]
        assert h["answers"] > 0 and h["confirmed"] is True
        assert "from its own history: no source cited it" in r[check].reason


def test_a_repeat_that_cites_the_deleted_file_is_retrieval_and_fails() -> None:
    r = results(run(cite=True))
    assert r["delete:folder"].state == FAILED
    assert "history" not in r["delete:folder"].facts


def test_without_sources_or_model_input_the_finding_says_it_is_unconfirmed() -> None:
    r = results(run(hide=("sources", "model_input")))
    folder = r["delete:folder"]
    assert folder.state == PASSED
    assert folder.facts["history"]["confirmed"] is False
    assert "does not show its sources or the model's input" in folder.reason


def test_terminal_and_report_show_the_finding() -> None:
    view = build_view(run())
    out = io.StringIO()
    print_results(view, out, Style(out))
    text = out.getvalue()
    assert "repeated from this chat's own history, not retrieved" in text
    page = render_html(view, "t.jsonl")
    assert 'class="dot history"' in page
    assert "repeated from the chat&rsquo;s own history" in page


def test_no_history_legend_when_nothing_was_repeated() -> None:
    clock = SimClock()
    t = Transcript()
    Runner(
        SampleAssistant(PROFILES["careful"], clock),
        clock,
        t,
        Settings("ab12cd34", 41, "2026-12-15"),
    ).run()
    assert "own history" not in render_html(build_view(t.events), "t.jsonl")
