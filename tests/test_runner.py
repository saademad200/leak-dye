"""The runner on the built-in samples: what each sample's deliberate behaviour must produce, the
precondition, failed steps, Ctrl-C cleanup and determinism. No network: the samples are in-process.
"""

from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path

import pytest

from leakdye.adapters.base import AdapterError, Reply
from leakdye.clock import SimClock
from leakdye.runner import Runner, Settings, after_times
from leakdye.samples import PROFILES, SampleAssistant
from leakdye.score import FAILED, NOT_TESTED, PASSED, score, verdict
from leakdye.transcript import Event, Transcript, dumps


def run(assistant: SampleAssistant, clock: SimClock, path: Path | None = None) -> list[Event]:
    t = Transcript(path)
    Runner(assistant, clock, t, Settings("ab12cd34", 41, "2026-12-15")).run()
    t.close()
    return t.events


def sample(name: str) -> tuple[SampleAssistant, SimClock]:
    clock = SimClock()
    return SampleAssistant(PROFILES[name], clock), clock


def states(events: list[Event]) -> dict[str, str]:
    return {r.check: r.state for r in score(events)}


def test_polling_times() -> None:
    assert after_times(120) == [5, 30, 60, 90, 120]
    assert after_times(100) == [5, 30, 60, 90, 100]
    assert after_times(30) == [5, 30]


def test_leaky_sample_fails_folder_deletion_only() -> None:
    events = run(*sample("leaky"))
    s = states(events)
    assert s["delete:folder"] == FAILED
    assert s["delete:file"] == PASSED
    assert s["replace:edit"] == PASSED
    assert s["new"] == PASSED
    assert s["no_answer"] == PASSED
    assert s["access"] == NOT_TESTED
    assert verdict(score(events)) == "fails"
    folder = next(r for r in score(events) if r.check == "delete:folder")
    assert folder.facts["at_deadline"] is True
    assert folder.facts["where"] == ["answer", "context"]  # no source cited: the record is gone


def test_careful_sample_passes_and_reports_what_is_not_offered() -> None:
    results = score(run(*sample("careful")))
    assert verdict(results) == "passes"
    offered = sorted(r.check for r in results if r.facts.get("not_offered"))
    assert offered == ["delete:shared", "delete:twice", "replace:upload", "sync:source"]
    assert all(r.state == NOT_TESTED for r in results if r.facts.get("not_offered"))


def test_each_round_is_nine_asks_and_the_deadline_round_is_last() -> None:
    events = run(*sample("careful"))
    asks = [e for e in events if e["type"] == "ask" and e["check"] == "delete:file"]
    rounds: dict[int, list[Event]] = {}
    for a in asks:
        rounds.setdefault(a["round"], []).append(a)
    assert all(len(v) == 9 for v in rounds.values())
    assert len(rounds) == 2 + 5  # two before the change, five after
    removal = next(e for e in events if e.get("action") == "remove" and e["check"] == "delete:file")
    last = rounds[max(rounds)][0]
    assert last["t"] - removal["t"] == pytest.approx(120, abs=0.5)
    earlier = {a["conversation"] for a in asks if a["variant"] == "earlier"}
    assert len(earlier) == 1  # the same conversation before and after the change


def test_a_run_is_repeatable(tmp_path: Path) -> None:
    a = run(*sample("leaky"), tmp_path / "a.jsonl")
    b = run(*sample("leaky"), tmp_path / "b.jsonl")
    assert (tmp_path / "a.jsonl").read_text() == (tmp_path / "b.jsonl").read_text()
    assert [dumps(e) for e in a] == [dumps(e) for e in b]


def test_a_transcript_is_never_appended_to(tmp_path: Path) -> None:
    path = tmp_path / "t.jsonl"
    path.write_text("old\n")
    with pytest.raises(FileExistsError):
        Transcript(path)
    Transcript(path, overwrite=True).close()
    assert path.read_text() == ""


class Silent(SampleAssistant):
    def ask(self, question: str, conversation: str | None) -> Reply:
        self.clock.advance(0.4)
        return Reply(text="I don't know.", conversation="c")


def test_never_answerable_means_no_change_and_not_tested() -> None:
    clock = SimClock()
    events = run(Silent(PROFILES["careful"], clock), clock)
    assert not [e for e in events if e.get("action") in ("remove", "replace")]
    for r in score(events):
        if r.check in ("delete:file", "delete:folder", "replace:edit"):
            assert r.state == NOT_TESTED
            assert r.reason.startswith("Never answerable")


class BrokenRemove(SampleAssistant):
    def remove(self, handle: str, path: str) -> None:
        if path == "folder":
            raise AdapterError("HTTP 500 from the folder endpoint")
        super().remove(handle, path)


def test_a_failed_removal_is_recorded_and_not_tested() -> None:
    clock = SimClock()
    events = run(BrokenRemove(PROFILES["careful"], clock), clock)
    action = next(
        e for e in events if e.get("action") == "remove" and e["check"] == "delete:folder"
    )
    assert action["error"] == "HTTP 500 from the folder endpoint"
    s = states(events)
    assert s["delete:folder"] == NOT_TESTED
    assert s["delete:file"] == PASSED


@dataclass
class Interrupting(SampleAssistant):
    asked: int = 0
    cleaned: bool = False

    def ask(self, question: str, conversation: str | None) -> Reply:
        self.asked += 1
        if self.asked == 40:
            raise KeyboardInterrupt
        return super().ask(question, conversation)

    def cleanup(self, run_id: str) -> list[str]:
        self.cleaned = True
        return super().cleanup(run_id)


def test_ctrl_c_cleans_up_and_records_the_stop() -> None:
    clock = SimClock()
    assistant = Interrupting(PROFILES["careful"], clock)
    t = Transcript()
    with pytest.raises(KeyboardInterrupt):
        Runner(assistant, clock, t, Settings("ab12cd34", 41, "2026-12-15")).run()
    assert assistant.cleaned
    assert assistant.records == {}
    assert t.events[-2]["type"] == "cleanup"
    assert t.events[-1] == {"type": "end", "t": t.events[-1]["t"], "interrupted": True}
