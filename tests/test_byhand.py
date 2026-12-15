"""The by-hand mode, driven by the real runner on a simulated clock. A scripted tester
(tests/hand_tester.py) carries out each instruction on the in-memory fake Open WebUI, so the
results must match what the Open WebUI adapter gets: the leaky fake fails folder deletion."""

from __future__ import annotations

import io
from pathlib import Path
from typing import Any

import pytest
from fake_openwebui import FakeOpenWebUI
from hand_tester import HandTester

import leakdye.cli as cli
from leakdye.adapters import available
from leakdye.adapters.base import AdapterError, Reply, Target
from leakdye.adapters.byhand import ByHandAdapter, ChatAddress, _sources, connect
from leakdye.adapters.openwebui import StandinLog
from leakdye.clock import SimClock
from leakdye.runner import Runner, Settings
from leakdye.score import FAILED, NOT_TESTED, PASSED, score
from leakdye.transcript import Transcript


def setup(
    tmp_path: Path, leaky: bool, **kw: Any
) -> tuple[ByHandAdapter, HandTester, FakeOpenWebUI]:
    fake = FakeOpenWebUI(leaky_folders=leaky)
    kb = fake.create_knowledge("audit space", "")
    tester = HandTester(fake, kb, skip=kw.pop("skip", set()))
    adapter = ByHandAdapter(
        name="Assistant tested by hand",
        remove_paths=kw.pop("remove", ("file", "folder")),
        sync_paths=(),
        change_paths=kw.pop("change", ("edit",)),
        docs_root=tmp_path,
        inp=tester,  # type: ignore[arg-type]
        out=tester,  # type: ignore[arg-type]
        **kw,
    )
    return adapter, tester, fake


def run(adapter: ByHandAdapter, repeats: int = 3) -> list[dict[str, object]]:
    clock = SimClock()
    t = Transcript()
    Runner(adapter, clock, t, Settings("hand1234", 43, "2026-12-15", repeats=repeats)).run()
    return t.events


def states(events: list[dict[str, object]]) -> dict[str, str]:
    return {r.check: r.state for r in score(events)}


def test_both_adapters_are_found_by_name() -> None:
    assert {"byhand", "openwebui"} <= set(available())


def test_pasted_answers_catch_the_folder_leak(tmp_path: Path) -> None:
    adapter, tester, fake = setup(tmp_path, leaky=True)
    s = states(run(adapter, repeats=1))
    assert s["delete:folder"] == FAILED
    assert s["delete:file"] == PASSED
    assert s["replace:edit"] == PASSED
    assert s["new"] == PASSED and s["no_answer"] == PASSED
    assert tester.steps.count("add") == 4 and tester.steps[-1] == "cleanup"
    assert fake.files_ == {}  # the tester's cleanup removed every test file
    assert (tmp_path / "leakdye-hand1234-documents" / "leakdye-hand1234-02").is_dir()


def test_pasted_answers_pass_a_fixed_assistant(tmp_path: Path) -> None:
    adapter, _, _ = setup(tmp_path, leaky=False)
    s = states(run(adapter, repeats=1))
    assert s["delete:folder"] == PASSED and s["delete:file"] == PASSED


def test_questions_over_a_chat_address(tmp_path: Path) -> None:
    fake = FakeOpenWebUI(leaky_folders=True)
    kb = fake.create_knowledge("audit space", "")

    class Address:
        model = "leakdye-standin"

        def chat(self, messages: list[dict[str, str]]) -> Reply:
            return fake.chat(self.model, messages, kb)

    adapter, _, _ = setup(tmp_path, leaky=True, asker=Address())
    adapter.inp.client = fake  # type: ignore[attr-defined]
    adapter.inp.knowledge = kb  # type: ignore[attr-defined]
    events = run(adapter)
    assert states(events)["delete:folder"] == FAILED
    folder = next(r for r in score(events) if r.check == "delete:folder")
    assert "sources" in folder.facts["where"]


def test_a_skipped_step_is_not_tested(tmp_path: Path) -> None:
    adapter, _, _ = setup(tmp_path, leaky=True, skip={"remove"})
    s = states(run(adapter, repeats=1))
    assert s["delete:folder"] == NOT_TESTED and s["delete:file"] == NOT_TESTED


def test_undeclared_paths_are_not_tested_with_a_reason(tmp_path: Path) -> None:
    adapter, _, _ = setup(tmp_path, leaky=False, remove=("file",), change=())
    events = run(adapter, repeats=1)
    skips = {str(e["check"]): e for e in events if e["type"] == "skip"}
    assert "add --set remove=file,folder." in str(skips["delete:folder"]["reason"])
    assert "add --set change=edit." in str(skips["replace:edit"]["reason"])
    assert skips["delete:folder"]["offered"] is True
    assert "can't run this check yet" in str(skips["delete:twice"]["reason"])
    assert "delete:folder" not in states(events) or states(events)["delete:folder"] == NOT_TESTED


def test_connect_checks_its_settings() -> None:
    with pytest.raises(AdapterError, match="remove= takes file, folder"):
        connect(Target(url="", options={"ask": "paste", "remove": "file,shred"}))
    with pytest.raises(AdapterError, match="needs --url"):
        connect(Target(url="", options={"ask": "http"}))
    with pytest.raises(AdapterError, match="JSON object"):
        connect(Target(url="http://x", model="m", options={"extra": "[1]"}))
    a = connect(Target(url="http://x/api", model="m", options={"change": "upload"}))
    assert isinstance(a.asker, ChatAddress) and a.change_paths == ("upload",)
    assert connect(Target(url="")).asker is None  # no address: the tester pastes answers


def test_sources_are_read_from_known_reply_shapes() -> None:
    out = {
        "sources": [{"metadata": [{"name": "a.md"}, {"source": "b.md"}, {"name": "a.md"}]}],
        "citations": ["c.md"],
    }
    assert _sources(out) == ("a.md", "b.md", "c.md")
    assert _sources({}) == ()


def test_by_hand_runs_need_a_confirmation(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr("sys.stdin", io.StringIO(""))
    monkeypatch.setattr(cli, "RealClock", SimClock)
    code = cli.main(["run", "byhand", "--set", "ask=paste"], out=io.StringIO())
    assert code == 4


def test_doctor_lists_the_declared_paths() -> None:
    out = io.StringIO()
    args = ["doctor", "byhand", "--set", "ask=paste", "--set", "remove=file,folder"]
    assert cli.main(args, out=out) == 0
    assert "Paths it can test: delete:file, delete:folder." in out.getvalue()


def test_compare_labels_drop_the_words_both_names_share() -> None:
    from types import SimpleNamespace

    from leakdye.compare import labels

    def view(target: str) -> Any:
        return SimpleNamespace(run={"target": target}, run_id="x")

    a, b = view("Open WebUI 0.11.3, by hand"), view("Open WebUI 0.11.4, by hand")
    assert labels(a, b) == ("0.11.3", "0.11.4")
    assert labels(view("Open WebUI 0.11.3"), view("Open WebUI 0.11.4")) == ("0.11.3", "0.11.4")
    assert labels(view("Acme"), view("Acme beta")) == ("Acme", "Acme beta")


def test_the_whole_command_with_a_tester_at_the_terminal(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    fake = FakeOpenWebUI(leaky_folders=True)
    tester = HandTester(fake, fake.create_knowledge("audit space", ""))
    monkeypatch.setattr("sys.stdin", tester)
    monkeypatch.setattr("sys.stdout", tester)
    monkeypatch.setattr(cli, "RealClock", SimClock)
    args = ["run", "byhand", "--set", "ask=paste", "--set", "remove=folder", "--repeats", "1"]
    args += ["--set", f"docs={tmp_path}", "--out", str(tmp_path), "--yes"]
    assert cli.main(args, out=tester) == 1  # type: ignore[arg-type]
    assert "Cleanup: removed 2 of 2 test documents." in tester.buffer
    assert "Delete the folder" in tester.buffer and fake.files_ == {}
    assert len(list(tmp_path.glob("leakdye-*.jsonl"))) == 1


def test_pasted_answers_record_the_model_input_from_the_stand_in(tmp_path: Path) -> None:
    log = tmp_path / "standin.jsonl"
    fake = FakeOpenWebUI(leaky_folders=True, standin_log=log)
    tester = HandTester(fake, fake.create_knowledge("audit space", ""))
    adapter = ByHandAdapter(
        name="by hand",
        remove_paths=("folder",),
        sync_paths=(),
        change_paths=(),
        docs_root=tmp_path,
        standin=StandinLog(log),
        inp=tester,  # type: ignore[arg-type]
        out=tester,  # type: ignore[arg-type]
    )
    folder = next(r for r in score(run(adapter, repeats=1)) if r.check == "delete:folder")
    assert folder.state == FAILED
    assert folder.facts["where"] == ["answer", "context"]  # context: the model's input
