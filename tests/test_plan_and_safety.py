"""Plans, the footprint check, the address warning and the token rule, through the `leakdye`
command against the in-memory fake of Open WebUI on a simulated clock. No network."""

from __future__ import annotations

import io
import json
from dataclasses import dataclass
from pathlib import Path
from typing import Any

import pytest
from fake_openwebui import FakeOpenWebUI

import leakdye.cli as cli
from leakdye.adapters.base import Target
from leakdye.adapters.openwebui import OpenWebUIAdapter, OpenWebUIError
from leakdye.clock import SimClock
from leakdye.plan import read_plan
from leakdye.transcript import read
from leakdye.where import looks_local

TOKEN = "sk-canary-9f3a1c7e5b2d4086"
ARGS = ["openwebui", "--url", "http://fake", "--model", "leakdye-standin"]


@dataclass
class Echoing(FakeOpenWebUI):
    """A server that quotes the request's token back: in the error for a folder deletion and in
    every chat answer."""

    def _request(
        self,
        method: str,
        path: str,
        body: dict[str, Any] | None = None,
        *,
        data: bytes | None = None,
        content_type: str = "application/json",
    ) -> Any:
        if "/folder/" in path and method == "DELETE":
            raise OpenWebUIError(f"{method} {path} -> HTTP 500: bad header Bearer {self.token}")
        out = super()._request(method, path, body, data=data, content_type=content_type)
        if path.startswith("/api/chat/completions") and isinstance(out, dict):
            for choice in out.get("choices", []):
                choice["message"]["content"] += f" (seen: Authorization: Bearer {self.token})"
        return out


def use(monkeypatch: pytest.MonkeyPatch, fake: FakeOpenWebUI) -> FakeOpenWebUI:
    """`leakdye … openwebui` reaches `fake`, with the token from the environment."""

    def load(name: str):  # type: ignore[no-untyped-def]
        def factory(target: Target) -> OpenWebUIAdapter:
            fake.token = target.token
            return OpenWebUIAdapter(fake, target.model or "", fake.version_text, None)

        return factory

    monkeypatch.setattr(cli, "load_adapter", load)
    monkeypatch.setattr(cli, "RealClock", SimClock)
    monkeypatch.setenv("LEAKDYE_TOKEN", TOKEN)
    return fake


def plan(tmp_path: Path, *extra: str) -> Path:
    out = io.StringIO()
    assert cli.main(["plan", *ARGS, "--seed", "43", "--out", str(tmp_path), *extra], out=out) == 0
    return next(tmp_path.glob("leakdye-plan-*.json"))


def test_the_run_does_what_the_plan_said(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    fake = use(monkeypatch, FakeOpenWebUI(leaky_folders=True))
    path = plan(tmp_path)
    assert fake.files_ == {} and fake.kbs == {}  # planning changed nothing
    p = read_plan(path)
    code = cli.main(
        ["run", "--plan", str(path), "--yes", "--out", str(tmp_path)], out=io.StringIO()
    )
    assert code == 1
    events = read(tmp_path / f"leakdye-{p['run']}.jsonl")
    planted = [(e["filename"], e["value"]) for e in events if e["type"] == "plant"]
    assert planted == [(d["filename"], d["value"]) for d in p["documents"]]
    steps = [(e["check"], e["action"], e["path"]) for e in events if e["type"] == "action"]
    assert steps == [(s["check"], s["action"], s["path"]) for s in p["steps"]]
    asked = {(e["check"], e["variant"], e["question"]) for e in events if e["type"] == "ask"}
    assert asked == {(q["check"], q["variant"], q["question"]) for q in p["questions"]}


def test_the_plan_names_every_document_step_and_question(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    use(monkeypatch, FakeOpenWebUI())
    out = io.StringIO()
    assert cli.main(["plan", *ARGS, "--seed", "43", "--out", str(tmp_path)], out=out) == 0
    text = out.getvalue()
    p = read_plan(next(tmp_path.glob("leakdye-plan-*.json")))
    assert "Nothing has been changed yet." in text
    for d in p["documents"]:
        if d["version"] == 1:
            assert d["filename"] in text and f"{d['value']:,}" in text
    for q in p["questions"]:
        assert q["question"] in text
    assert f"removes everything named leakdye-{p['run']}" in text
    assert "still there" in text  # the Open WebUI adapter checks its footprint


def test_a_plan_runs_once_and_refuses_contradicting_flags(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    use(monkeypatch, FakeOpenWebUI())
    path = plan(tmp_path)
    run = ["run", "--plan", str(path), "--yes", "--out", str(tmp_path)]
    assert cli.main([*run, "--seed", "44"], out=io.StringIO()) == 4
    assert cli.main([*run, "--url", "http://other"], out=io.StringIO()) == 4
    assert cli.main(run, out=io.StringIO()) == 0
    assert cli.main(run, out=io.StringIO()) == 4  # it has run already


def test_footprint_counts_what_was_there_and_names_what_went_missing(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    fake = FakeOpenWebUI()
    for i in range(35):  # more than one page of knowledge bases
        fake.kbs[f"theirs-{i}"] = f"Team docs {i}"
    fake.files_["their-file"] = {"filename": "handbook.pdf", "text": "Real content."}
    use(monkeypatch, fake)
    out = io.StringIO()
    code = cli.main(["run", *ARGS, "--yes", "--seed", "43", "--out", str(tmp_path)], out=out)
    assert code == 0
    assert "Everything else: All 36 items that were there before the run are still there." in (
        out.getvalue()
    )
    assert len(fake.kbs) == 35 and "their-file" in fake.files_
    data = json.loads(next(tmp_path.glob("leakdye-*.jsonl")).read_text().splitlines()[-2])
    assert data["type"] == "cleanup" and data["checked"] == 36 and data["missing"] == []

    # Someone else deletes a knowledge base while a second run is going.
    original = fake.remove_file

    def remove_and_more(knowledge_id: str, file_id: str) -> None:
        fake.kbs.pop("theirs-3", None)
        original(knowledge_id, file_id)

    monkeypatch.setattr(fake, "remove_file", remove_and_more)
    out = io.StringIO()
    second = tmp_path / "second"
    cli.main(
        [
            "run",
            *ARGS,
            "--yes",
            "--seed",
            "44",
            "--out",
            str(second),
            "--json",
            str(second / "r.json"),
        ],
        out=out,
    )
    assert "Warning: 1 of the 36 items" in out.getvalue()
    assert "knowledge base theirs-3" in out.getvalue()
    result = json.loads((second / "r.json").read_text())
    assert result["footprint"]["missing"] == ["knowledge base theirs-3"]
    page = next(second.glob("leakdye-report-*.html")).read_text()
    assert "knowledge base theirs-3" in page


def test_the_token_is_never_written_anywhere(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    use(monkeypatch, Echoing(leaky_folders=True))
    summary = tmp_path / "summary.md"
    monkeypatch.setenv("GITHUB_STEP_SUMMARY", str(summary))
    out = io.StringIO()
    path = plan(tmp_path)
    run = ["run", "--plan", str(path), "--yes", "--out", str(tmp_path)]
    run += ["--json", str(tmp_path / "r.json"), "--junit", str(tmp_path / "j.xml")]
    cli.main(run, out=out)
    cli.main(["doctor", *ARGS], out=out)
    p = read_plan(path)
    cli.main(["cleanup", *ARGS, p["run"]], out=out)
    written = {f.name: f.read_text(encoding="utf-8") for f in tmp_path.iterdir() if f.is_file()}
    assert {"r.json", "j.xml", "summary.md"} <= set(written)
    assert any(n.startswith("leakdye-report-") for n in written)
    transcript = written[f"leakdye-{p['run']}.jsonl"]
    assert "[token]" in transcript  # the echoes were there, and were replaced
    captured = capsys.readouterr()
    for name, text in [*written.items(), ("terminal", out.getvalue()), ("stderr", captured.err)]:
        assert TOKEN not in text, name


def test_errors_on_stderr_hide_the_token(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    def load(name: str):  # type: ignore[no-untyped-def]
        def factory(target: Target) -> OpenWebUIAdapter:
            raise OpenWebUIError(f"GET /api/version -> HTTP 401: token {target.token} refused")

        return factory

    monkeypatch.setattr(cli, "load_adapter", load)
    monkeypatch.setenv("LEAKDYE_TOKEN", TOKEN)
    assert cli.main(["doctor", *ARGS], out=io.StringIO()) == 4
    err = capsys.readouterr().err
    assert "token [token] refused" in err and TOKEN not in err


@pytest.mark.parametrize(
    ("url", "local"),
    [
        ("http://127.0.0.1:18080", True),
        ("http://localhost:3000", True),
        ("http://[::1]:8080", True),
        ("http://192.168.1.20", True),
        ("http://10.0.0.5:8080", True),
        ("http://openwebui:8080", True),
        ("https://chat.internal", True),
        ("https://staging.example.com", True),
        ("https://qa-chat.example.com", True),
        ("https://chat-dev.example.com", True),
        ("https://chat.example.com", False),
        ("https://8.8.8.8", False),
        ("https://contest.example.com", False),  # "test" inside a word is not a test host
    ],
)
def test_which_addresses_look_like_a_test_space(url: str, local: bool) -> None:
    assert looks_local(url) is local


def test_a_public_address_gets_a_warning_before_anything_changes(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    use(monkeypatch, FakeOpenWebUI())
    out = io.StringIO()
    args = ["openwebui", "--url", "https://chat.example.com", "--model", "leakdye-standin"]
    cli.main(["plan", *args, "--seed", "43", "--out", str(tmp_path)], out=out)
    assert "Warning: https://chat.example.com does not look like a test space." in out.getvalue()
    out = io.StringIO()
    cli.main(["doctor", *args], out=out)
    assert out.getvalue().startswith("Warning: chat.example.com does not look like")


def test_a_short_token_is_hidden_as_a_word_only() -> None:
    from leakdye.transcript import scrub

    assert scrub("plain text, token x here", ("x",)) == "plain text, token [token] here"
    assert scrub(["a sk-12345678 b"], ("sk-12345678",)) == ["a [token] b"]
