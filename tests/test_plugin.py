"""The Claude Code plugin: its manifest, and its MCP server driven over stdio the way Claude Code
drives it, running this checkout of the kit ($LEAKDYE_PLUGIN_KIT). No network."""

from __future__ import annotations

import json
import os
import subprocess
import sys
from pathlib import Path
from typing import Any

import pytest

APP = Path(__file__).resolve().parent.parent
PLUGIN = APP / "plugin"
TOKEN = "sk-canary-plugin-41c09d"


class Server:
    def __init__(self, tmp: Path, kit: Path | None = APP, **env: str) -> None:
        full = {k: v for k, v in os.environ.items() if not k.startswith("LEAKDYE")}
        full.update(LEAKDYE_PLUGIN_DATA=str(tmp / "data"), LEAKDYE_PROJECT=str(tmp), **env)
        if kit is not None:
            full["LEAKDYE_PLUGIN_KIT"] = str(kit)
        self.proc = subprocess.Popen(
            [sys.executable, str(PLUGIN / "mcp/server.py")],
            stdin=subprocess.PIPE,
            stdout=subprocess.PIPE,
            text=True,
            env=full,
            cwd=tmp,
        )
        self.n = 0
        init = self.request("initialize", {"protocolVersion": "2025-06-18", "capabilities": {}})
        assert init["serverInfo"]["name"] == "leak-dye"

    def request(self, method: str, params: dict[str, Any] | None = None) -> Any:
        self.n += 1
        message = {"jsonrpc": "2.0", "id": self.n, "method": method, "params": params or {}}
        assert self.proc.stdin and self.proc.stdout
        self.proc.stdin.write(json.dumps(message) + "\n")
        self.proc.stdin.flush()
        while True:
            reply = json.loads(self.proc.stdout.readline())
            if reply.get("id") == self.n:
                return reply["result"]

    def call(self, name: str, **arguments: Any) -> tuple[bool, str]:
        out = self.request("tools/call", {"name": name, "arguments": arguments})
        return bool(out["isError"]), str(out["content"][0]["text"])

    def close(self) -> None:
        assert self.proc.stdin
        self.proc.stdin.close()
        self.proc.wait(timeout=30)


@pytest.fixture
def server(tmp_path: Path):  # type: ignore[no-untyped-def]
    s = Server(tmp_path)
    yield s
    s.close()


def test_manifest_and_marketplace() -> None:
    manifest = json.loads((PLUGIN / ".claude-plugin/plugin.json").read_text())
    assert manifest["name"] == "leak-dye" and manifest["license"] == "MIT"
    assert manifest["author"]["name"]
    server = manifest["mcpServers"]["leak-dye"]
    assert server["command"] == "python3"
    assert server["args"] == ["${CLAUDE_PLUGIN_ROOT}/mcp/server.py"]
    market = json.loads((APP / ".claude-plugin/marketplace.json").read_text())
    assert market["plugins"][0]["source"] == "./plugin"
    assert market["plugins"][0]["name"] == manifest["name"]
    pyproject = (APP / "pyproject.toml").read_text()
    version = pyproject.split('version = "', 1)[1].split('"', 1)[0]
    assert manifest["version"] == version  # the plugin and the kit release together
    assert (PLUGIN / "kit/uv.lock").stat().st_size < 256 * 1024
    assert not (PLUGIN / "bin").exists()


def test_every_tool_says_whether_it_changes_anything(server: Server) -> None:
    tools = {t["name"]: t for t in server.request("tools/list")["tools"]}
    assert set(tools) == {
        "setup", "demo", "doctor", "plan_run", "run", "show", "report", "compare", "cleanup",
    }  # fmt: skip
    hints = {
        n: (t["annotations"]["readOnlyHint"], t["annotations"]["destructiveHint"])
        for n, t in tools.items()
    }
    assert hints["doctor"] == hints["plan_run"] == hints["show"] == (True, False)
    assert hints["run"] == hints["cleanup"] == (False, True)
    for t in tools.values():
        assert "token" not in json.dumps(t["inputSchema"]).lower()  # never an argument


def test_the_demo_through_the_plugin(server: Server, tmp_path: Path) -> None:
    error, text = server.call("demo", sample="leaky")
    assert not error and "Fails. Deleting a folder leaves its files answerable." in text
    assert "(exit code 1: fails, as expected)" in text
    assert list((tmp_path / "leakdye-runs").glob("leakdye-report-*.html"))
    error, text = server.call("show", run="59df17a1", check="delete:folder")
    assert not error and "Delete the folder" in text
    error, text = server.call("demo", sample="careful")
    assert not error and "(exit code 0: passes, as expected)" in text


def test_a_run_needs_a_plan_and_remote_ok_for_a_public_address(
    server: Server, tmp_path: Path
) -> None:
    error, text = server.call("run", plan="deadbeef")
    assert error and "Call plan_run first" in text
    error, text = server.call("run", plan="../../etc")
    assert error and "not a run id" in text
    plans = tmp_path / "data/plans"
    plans.mkdir(parents=True)
    plan = {"format": "leakdye-plan/1", "run": "abcd1234", "url": "https://chat.example.com"}
    (plans / "leakdye-plan-abcd1234.json").write_text(json.dumps({**plan, "local": False}))
    error, text = server.call("run", plan="abcd1234")
    assert error and "remote_ok true" in text
    error, text = server.call("doctor", adapter="byhand", url="http://x")  # needs a terminal
    assert error and "/leak-dye:byhand" in text


def test_before_setup_every_kit_tool_says_to_call_setup(tmp_path: Path) -> None:
    s = Server(tmp_path, kit=None)
    try:
        error, text = s.call("demo")
        assert error and "Call the setup tool first" in text
    finally:
        s.close()


def test_the_server_hides_the_token_whatever_the_kit_prints(tmp_path: Path) -> None:
    fake_kit = tmp_path / "kit"
    (fake_kit / "leakdye").mkdir(parents=True)
    (fake_kit / "leakdye/__init__.py").write_text("")
    (fake_kit / "leakdye/__main__.py").write_text(
        "import os\nprint('header Bearer', os.environ['LEAKDYE_TOKEN'])\n"
    )
    s = Server(tmp_path, kit=fake_kit, LEAKDYE_TOKEN=TOKEN)
    try:
        _, text = s.call("demo")
        assert "header Bearer [token]" in text and TOKEN not in text
    finally:
        s.close()


def test_an_http_config_must_be_inside_the_project(server: Server, tmp_path: Path) -> None:
    outside = tmp_path.parent / "outside.toml"
    outside.write_text("[assistant]\n")
    for path in (str(outside), "../outside.toml", "/etc/hostname"):
        error, text = server.call("doctor", adapter_config=path)
        assert error and "inside the project folder" in text, path
    error, text = server.call("doctor", adapter="openwebui", adapter_config="c.toml")
    assert error and "for the http adapter" in text
    error, text = server.call("doctor")
    assert error and "url is required" in text


def test_an_http_config_reaches_the_kit(tmp_path: Path) -> None:
    config = (APP / "examples/openwebui.toml").read_text(encoding="utf-8")
    (tmp_path / "assistant.toml").write_text(
        config.replace("http://127.0.0.1:8080", "http://127.0.0.1:9"), encoding="utf-8"
    )
    s = Server(tmp_path, LEAKDYE_TOKEN=TOKEN)
    try:
        error, text = s.call("doctor", adapter_config="assistant.toml", model="leakdye-standin")
    finally:
        s.close()
    # The kit read the config: it named the assistant and tried the config's address.
    assert error and "could not reach Open WebUI at http://127.0.0.1:9" in text


def test_the_server_hides_what_a_config_reads_from_the_environment(tmp_path: Path) -> None:
    fake_kit = tmp_path / "kit"
    (fake_kit / "leakdye").mkdir(parents=True)
    (fake_kit / "leakdye/__init__.py").write_text("")
    (fake_kit / "leakdye/__main__.py").write_text(
        "import os\nprint('key was', os.environ['MY_RAG_KEY'])\n"
    )
    (tmp_path / "c.toml").write_text('[auth]\nheaders = { X-Key = "{env.MY_RAG_KEY}" }\n')
    s = Server(tmp_path, kit=fake_kit, MY_RAG_KEY="rag-key-canary-0d93e1")
    try:
        _, text = s.call("doctor", adapter_config="c.toml")
        assert "key was [token]" in text and "rag-key-canary-0d93e1" not in text
    finally:
        s.close()
