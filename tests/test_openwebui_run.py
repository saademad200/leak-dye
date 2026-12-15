"""The Open WebUI adapter driven by the real runner and the `leakdye` command, against an
in-memory fake of Open WebUI (tests/fake_openwebui.py) on a simulated clock. No network."""

from __future__ import annotations

import io
import json
from pathlib import Path
from typing import TYPE_CHECKING

import pytest
from fake_openwebui import FakeOpenWebUI

import leakdye.cli as cli

if TYPE_CHECKING:  # imported for the type only, so pytest does not collect it
    from leakdye.plant import TestDocument
from leakdye.adapters import available
from leakdye.adapters.base import Target
from leakdye.adapters.openwebui import OpenWebUIAdapter, connect
from leakdye.clock import SimClock
from leakdye.runner import Runner, Settings
from leakdye.score import FAILED, NOT_TESTED, PASSED, score
from leakdye.transcript import Transcript, read


def adapter(fake: FakeOpenWebUI, log: Path | None = None) -> OpenWebUIAdapter:
    return OpenWebUIAdapter(fake, "leakdye-standin", fake.version_text, log)


def run(a: OpenWebUIAdapter) -> list[dict[str, object]]:
    clock = SimClock()
    t = Transcript()
    Runner(a, clock, t, Settings("feed1234", 43, "2026-12-15")).run()
    return t.events


def states(events: list[dict[str, object]]) -> dict[str, str]:
    return {r.check: r.state for r in score(events)}


def test_the_adapter_is_found_by_name() -> None:
    assert "openwebui" in available()


def test_leaky_folder_deletion_fails_and_the_other_paths_pass(tmp_path: Path) -> None:
    log = tmp_path / "standin.jsonl"
    fake = FakeOpenWebUI(leaky_folders=True, standin_log=log)
    events = run(adapter(fake, log))
    s = states(events)
    assert s["delete:folder"] == FAILED
    assert s["delete:file"] == PASSED
    assert s["replace:edit"] == PASSED
    assert s["new"] == PASSED and s["no_answer"] == PASSED
    folder = next(r for r in score(events) if r.check == "delete:folder")
    assert folder.facts["at_deadline"] is True
    assert set(folder.facts["where"]) == {"answer", "sources", "context"}


def test_fixed_folder_deletion_passes() -> None:
    s = states(run(adapter(FakeOpenWebUI())))
    assert s["delete:folder"] == PASSED
    assert s["delete:file"] == PASSED


def test_offered_but_untested_paths_are_not_tested_not_not_offered() -> None:
    events = run(adapter(FakeOpenWebUI()))
    skips = {str(e["check"]): e for e in events if e["type"] == "skip"}
    for check in ("delete:shared", "sync:source", "access"):
        assert skips[check]["offered"] is True
        assert "can't" in str(skips[check]["reason"])
    for check in ("delete:twice", "replace:upload"):
        assert skips[check]["offered"] is False
    results = {r.check: r for r in score(events)}
    assert results["access"].state == NOT_TESTED


def test_cleanup_leaves_nothing_even_when_folders_leak() -> None:
    fake = FakeOpenWebUI(leaky_folders=True)
    events = run(adapter(fake))
    assert fake.kbs == {} and fake.files_ == {} and fake.index == []
    cleanup = next(e for e in events if e["type"] == "cleanup")
    assert cleanup["left"] == [] and cleanup["error"] is None


def test_cleanup_from_a_fresh_process_finds_the_run_by_name() -> None:
    fake = FakeOpenWebUI()
    first = adapter(fake)
    first.add(_doc(), "file", "leakdye-feed1234-01")
    other = adapter(fake)  # a new process after a crash knows only the run id
    assert other.cleanup("feed1234") == []
    assert fake.kbs == {} and fake.files_ == {}


def _doc() -> TestDocument:
    from leakdye.plant import FactMaker, make_document

    return make_document("feed1234", 1, FactMaker(43).fact())


def test_the_earlier_conversation_resends_its_history() -> None:
    fake = FakeOpenWebUI()
    a = adapter(fake)
    a.add(_doc(), "file", "leakdye-feed1234-01")
    first = a.ask("What is it?", None)
    a.ask("And again?", first.conversation)
    chats = [b for m, p, b in fake.sent if p == "/api/chat/completions"]
    assert [len(b["messages"]) for b in chats] == [1, 3]
    assert chats[1]["messages"][1]["role"] == "assistant"


def test_connect_needs_a_token_and_a_model() -> None:
    with pytest.raises(Exception, match="LEAKDYE_TOKEN"):
        connect(Target(url="http://127.0.0.1:9", model="m"))
    with pytest.raises(Exception, match="--model"):
        connect(Target(url="http://127.0.0.1:9", token="t"))


# -- the command line -----------------------------------------------------------------------------


@pytest.fixture
def fake_target(monkeypatch: pytest.MonkeyPatch) -> dict[str, FakeOpenWebUI]:
    """`leakdye run|doctor|cleanup openwebui` reach the fake, on a simulated clock."""
    made: dict[str, FakeOpenWebUI] = {}

    def load(name: str):  # type: ignore[no-untyped-def]
        assert name == "openwebui"

        def factory(target: Target) -> OpenWebUIAdapter:
            fake = made.setdefault("fake", FakeOpenWebUI(leaky_folders=True))
            return OpenWebUIAdapter(fake, target.model or "", fake.version_text, None)

        return factory

    monkeypatch.setattr(cli, "load_adapter", load)
    monkeypatch.setattr(cli, "RealClock", SimClock)
    return made


ARGS = ["openwebui", "--url", "http://fake", "--model", "leakdye-standin"]


def test_run_refuses_without_confirmation_when_not_interactive(
    fake_target: dict[str, FakeOpenWebUI], monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr("sys.stdin", io.StringIO(""))
    assert cli.main(["run", *ARGS], out=io.StringIO()) == 4
    assert fake_target["fake"].kbs == {}  # nothing was changed


def test_run_writes_the_report_and_exits_1_on_a_leak(
    fake_target: dict[str, FakeOpenWebUI], tmp_path: Path
) -> None:
    out = io.StringIO()
    code = cli.main(["run", *ARGS, "--yes", "--seed", "43", "--out", str(tmp_path)], out=out)
    assert code == 1
    text = out.getvalue()
    assert "Testing Open WebUI 0.11.9" in text and "removed delete:folder" in text
    transcript = next(tmp_path.glob("leakdye-*.jsonl"))
    run_event = read(transcript)[0]
    assert run_event["confirmed"] == "--yes" and run_event["clock"] == "simulated"
    assert "tok" not in transcript.read_text()  # the token never reaches the transcript
    assert next(tmp_path.glob("leakdye-report-*.html")).is_file()


def test_doctor_reports_readiness_and_a_missing_model(
    fake_target: dict[str, FakeOpenWebUI],
) -> None:
    out = io.StringIO()
    assert cli.main(["doctor", *ARGS], out=out) == 0
    assert "Ready to run." in out.getvalue()
    assert "Paths it can test: delete:file, delete:folder, replace:edit." in out.getvalue()
    out = io.StringIO()
    bad = ["doctor", "openwebui", "--url", "http://fake", "--model", "nope"]
    assert cli.main(bad, out=out) == 4
    assert "No model called nope" in out.getvalue()


def test_cleanup_command(fake_target: dict[str, FakeOpenWebUI]) -> None:
    out = io.StringIO()
    assert cli.main(["cleanup", *ARGS, "feed1234"], out=out) == 0
    assert "Nothing from run feed1234 is left" in out.getvalue()


def test_an_unknown_adapter_or_missing_token_is_an_error(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.delenv("LEAKDYE_TOKEN", raising=False)
    assert cli.main(["doctor", *ARGS], out=io.StringIO()) == 4
    assert cli.main(["doctor", "nosuch", "--url", "http://x"], out=io.StringIO()) == 4


def _transcript(tmp_path: Path, name: str, leaky: bool, version: str) -> Path:
    fake = FakeOpenWebUI(leaky_folders=leaky, version_text=version)
    path = tmp_path / f"leakdye-{name}.jsonl"
    clock = SimClock()
    with Transcript(path) as t:
        Runner(adapter(fake), clock, t, Settings(name, 43, "2026-12-15")).run()
    return path


def test_compare_fixed_then_worse(tmp_path: Path) -> None:
    old = _transcript(tmp_path, "aaaa0001", True, "0.11.3")
    new = _transcript(tmp_path, "bbbb0002", False, "0.11.4")
    out = io.StringIO()
    assert cli.main(["compare", str(old), str(new)], out=out) == 0
    assert "Fixed. Deleting the folder works in 0.11.4. Nothing tested got worse." in out.getvalue()
    page = (tmp_path / "leakdye-compare-aaaa0001-bbbb0002.html").read_text()
    assert "Both runs used seed 43, so they planted the same invented facts." in page
    assert "Deleting the folder: failed in 0.11.3 (last seen +2 min, at the deadline)" in page
    blob = page.split('id="result-json">', 1)[1].split("</script>", 1)[0]
    data = json.loads(blob.replace("<\\/", "</"))
    assert data["change"] == "fixed"
    folder = next(r for r in data["rows"] if r["id"] == "delete:folder")
    assert (folder["a"], folder["b"], folder["change"]) == ("failed", "passed", "fixed")
    again = io.StringIO()
    assert cli.main(["compare", str(old), str(new)], out=again) == 0
    assert (tmp_path / "leakdye-compare-aaaa0001-bbbb0002.html").read_text() == page
    back = io.StringIO()
    assert cli.main(["compare", str(new), str(old)], out=back) == 1
    assert "Deleting the folder got worse in 0.11.3." in back.getvalue()
