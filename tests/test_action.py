"""The GitHub Action's step (action/leakdye_action.py) with its inputs as environment variables,
as the runner passes them. No network: a real assistant is the in-memory fake of Open WebUI."""

from __future__ import annotations

import importlib.util
import json
import os
import re
from pathlib import Path
from types import ModuleType

import pytest
from fake_openwebui import FakeOpenWebUI, ToOpenWebUI
from fake_simple_rag import SimpleRag

import leakdye.cli as cli
from leakdye.adapters.base import Target
from leakdye.adapters.httpapi import connect
from leakdye.adapters.openwebui import OpenWebUIAdapter
from leakdye.clock import SimClock

APP = Path(__file__).resolve().parent.parent
TOKEN = "sk-canary-action-77d1e2"


def glue() -> ModuleType:
    spec = importlib.util.spec_from_file_location(
        "leakdye_action", APP / "action/leakdye_action.py"
    )
    assert spec and spec.loader
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def step(tmp_path: Path, **inputs: str) -> tuple[int, dict[str, str]]:
    """Run the step with these inputs; return its exit code and the outputs it set."""
    outputs = tmp_path / "github_output"
    env = {k: v for k, v in os.environ.items() if not k.startswith("INPUT_")}
    env.update({f"INPUT_{k.upper()}": v for k, v in inputs.items()})
    env["INPUT_OUT"] = str(tmp_path / "results")
    env["GITHUB_OUTPUT"] = str(outputs)
    code = glue().main(env)
    lines = outputs.read_text().splitlines() if outputs.exists() else []
    return code, dict(line.split("=", 1) for line in lines)


def fake(monkeypatch: pytest.MonkeyPatch, leaky: bool = True) -> None:
    made = FakeOpenWebUI(leaky_folders=leaky)

    def load(name: str):  # type: ignore[no-untyped-def]
        def factory(target: Target) -> OpenWebUIAdapter:
            made.token = target.token
            return OpenWebUIAdapter(made, target.model or "", made.version_text, None)

        return factory

    monkeypatch.setattr(cli, "load_adapter", load)
    monkeypatch.setattr(cli, "RealClock", SimClock)


def test_the_leaky_demo_fails_with_exit_1(tmp_path: Path) -> None:
    code, out = step(tmp_path, demo="leaky")
    assert code == 1
    assert out["verdict"] == "fails" and out["exit-code"] == "1"
    assert Path(out["report"]).is_file() and Path(out["junit"]).is_file()
    assert json.loads(Path(out["json"]).read_text())["run"] == out["run-id"]


def test_the_careful_demo_passes(tmp_path: Path) -> None:
    code, out = step(tmp_path, demo="careful")
    assert code == 0 and out["verdict"] == "passes"


def test_an_unreachable_assistant_is_an_error_never_a_pass(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("LEAKDYE_TOKEN", TOKEN)
    results = tmp_path / "results"
    results.mkdir()
    (results / "leakdye-result.json").write_text('{"verdict": "passes", "run": "old"}')
    code, out = step(tmp_path, adapter="openwebui", url="http://127.0.0.1:9", model="m")
    assert code == 4
    assert out["verdict"] == "error" and out["exit-code"] == "4" and out["run-id"] == ""


def test_bad_inputs_are_errors(tmp_path: Path) -> None:
    assert step(tmp_path)[1]["verdict"] == "error"  # neither adapter nor demo
    assert step(tmp_path, demo="sometimes")[0] == 4
    assert step(tmp_path, adapter="openwebui")[0] == 4  # no url


def test_a_public_address_stops_before_anything_changes(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    fake(monkeypatch)
    monkeypatch.setenv("LEAKDYE_TOKEN", TOKEN)
    code, out = step(tmp_path, adapter="openwebui", url="https://chat.example.com", model="m")
    assert code == 4 and out["verdict"] == "error"
    assert "allow-remote: true" in capsys.readouterr().out
    assert not list((tmp_path / "results").glob("leakdye-plan-*"))


def test_a_real_run_plans_first_then_carries_out_the_plan(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    fake(monkeypatch)
    monkeypatch.setenv("LEAKDYE_TOKEN", TOKEN)
    monkeypatch.setenv("GITHUB_ACTIONS", "true")
    summary = tmp_path / "summary.md"
    monkeypatch.setenv("GITHUB_STEP_SUMMARY", str(summary))
    code, out = step(
        tmp_path,
        adapter="openwebui",
        url="http://127.0.0.1:18080",
        model="leakdye-standin",
        seed="43",
        options="timeout=30",
    )
    assert code == 1 and out["verdict"] == "fails"
    log = capsys.readouterr().out
    assert log.index("$ leakdye plan openwebui") < log.index("Nothing has been changed yet.")
    assert log.index("Nothing has been changed yet.") < log.index("$ leakdye run --plan")
    assert "**Fails.**" in summary.read_text()
    # The token: only in the runner's mask command, which the runner hides from the log.
    assert [line for line in log.splitlines() if TOKEN in line] == [f"::add-mask::{TOKEN}"]
    files = [p for p in (tmp_path / "results").iterdir() if p.is_file()]
    for p in [*files, summary, tmp_path / "github_output"]:
        assert TOKEN not in p.read_text(encoding="utf-8"), p.name


def test_every_input_reaches_the_step() -> None:
    text = (APP / "action.yml").read_text()
    declared = re.findall(r"^  ([a-z-]+):\n    description:", text.split("outputs:")[0], re.M)
    for name in declared:
        if name == "token":
            assert "LEAKDYE_TOKEN: ${{ inputs.token }}" in text
        else:
            env = "INPUT_" + name.upper().replace("-", "_")
            assert f"{env}: ${{{{ inputs.{name} }}}}" in text, name
    assert "${{ inputs." not in text.split("run: ")[-1]  # no input pasted into the script


# -- the http adapter, from a config file in the repository ---------------------------------------

OWUI = APP / "examples" / "openwebui.toml"
SIMPLE = APP / "tests" / "configs" / "simple.toml"
KEY = "key-canary-action-4c9b0e"


def http(monkeypatch: pytest.MonkeyPatch, send: object) -> None:
    def load(name: str):  # type: ignore[no-untyped-def]
        assert name == "http"
        return lambda target: connect(target, send=send)  # type: ignore[arg-type]

    monkeypatch.setattr(cli, "load_adapter", load)
    monkeypatch.setattr(cli, "RealClock", SimClock)


def test_a_config_alone_runs_the_http_adapter(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    http(monkeypatch, ToOpenWebUI(FakeOpenWebUI(leaky_folders=True)))
    monkeypatch.setenv("LEAKDYE_TOKEN", TOKEN)
    code, out = step(tmp_path, adapter_config=str(OWUI), model="leakdye-standin", seed="43")
    assert code == 1 and out["verdict"] == "fails"
    log = capsys.readouterr().out
    assert f"$ leakdye plan http --config {OWUI} --model leakdye-standin" in log


def test_secrets_the_config_reads_are_masked(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    http(monkeypatch, SimpleRag(key=KEY, token=TOKEN, leaky_delete=True))
    monkeypatch.setenv("LEAKDYE_TOKEN", TOKEN)
    monkeypatch.setenv("SIMPLE_KEY", KEY)
    monkeypatch.setenv("GITHUB_ACTIONS", "true")
    code, out = step(tmp_path, adapter_config=str(SIMPLE), seed="43")
    assert code == 1 and out["verdict"] == "fails"
    log = capsys.readouterr().out
    masked = [f"::add-mask::{TOKEN}", f"::add-mask::{KEY}"]
    assert [line for line in log.splitlines() if TOKEN in line or KEY in line] == masked
    for f in (tmp_path / "results").iterdir():
        assert KEY not in f.read_text(encoding="utf-8") and TOKEN not in f.read_text(), f.name


def test_a_config_with_a_public_address_stops_before_anything_changes(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    fake = SimpleRag(key=KEY, token=TOKEN)
    http(monkeypatch, fake)
    monkeypatch.setenv("LEAKDYE_TOKEN", TOKEN)
    monkeypatch.setenv("SIMPLE_KEY", KEY)
    config = tmp_path / "public.toml"
    text = SIMPLE.read_text(encoding="utf-8").replace(
        "http://127.0.0.1:8765", "https://rag.example.com"
    )
    config.write_text(text, encoding="utf-8")
    code, out = step(tmp_path, adapter_config=str(config))
    assert code == 4 and out["verdict"] == "error"
    assert "allow-remote: true" in capsys.readouterr().out
    assert fake.seen == []


def test_config_inputs_that_do_not_fit_are_errors(tmp_path: Path) -> None:
    assert step(tmp_path, adapter="openwebui", adapter_config=str(OWUI))[0] == 4
    missing = step(tmp_path, adapter_config=str(tmp_path / "nope.toml"))
    assert missing[0] == 4 and missing[1]["verdict"] == "error"
