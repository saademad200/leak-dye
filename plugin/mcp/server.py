#!/usr/bin/env python3
"""leak-dye's MCP server for Claude Code.

It uses the standard library only, so it starts at once on any Python 3.8 or later. The kit itself
is installed by the `setup` tool, into the plugin's data folder, from the lock file in `../kit`,
which pins one commit of leak-dye. Every other tool runs that installed kit as a separate process.

The token comes only from the environment ($LEAKDYE_TOKEN). No tool takes it as an argument, and
every result has any copy of it replaced by [token] before it is sent.

For development, LEAKDYE_PLUGIN_KIT may name a leak-dye checkout to run instead of the pinned one.
"""

from __future__ import annotations

import hashlib
import json
import os
import re
import shutil
import signal
import subprocess
import sys
import threading
from collections.abc import Callable
from pathlib import Path
from typing import Any

VERSION = "0.2.0"
ROOT = Path(__file__).resolve().parent.parent
KIT_PROJECT = ROOT / "kit"
PROTOCOLS = ("2025-11-25", "2025-06-18", "2025-03-26", "2024-11-05")
TOKEN_VAR = "LEAKDYE_TOKEN"
HIDDEN = "[token]"

_write_lock = threading.Lock()
_children: dict[Any, subprocess.Popen[str]] = {}  # request id -> running kit process


# -- places ---------------------------------------------------------------------------------------


def _env_path(name: str) -> Path | None:
    value = os.environ.get(name, "")
    if not value or "${" in value:  # unset, or a variable the host did not fill in
        return None
    return Path(value)


def data_dir() -> Path:
    return _env_path("LEAKDYE_PLUGIN_DATA") or Path.home() / ".leakdye-plugin"


def project_dir() -> Path:
    return _env_path("LEAKDYE_PROJECT") or Path.cwd()


def venv_python() -> Path:
    venv = data_dir() / "venv"
    return venv / ("Scripts/python.exe" if os.name == "nt" else "bin/python")


def lock_hash() -> str:
    lock = KIT_PROJECT / "uv.lock"
    return hashlib.sha256(lock.read_bytes()).hexdigest() if lock.is_file() else ""


def find_uv() -> str | None:
    found = shutil.which("uv")
    if found:
        return found
    home = Path.home()
    for p in (home / ".local/bin/uv", home / ".cargo/bin/uv", Path("/opt/homebrew/bin/uv")):
        if p.is_file():
            return str(p)
    return None


def kit_command() -> tuple[list[str] | None, dict[str, str], str]:
    """How to start the kit: (command, extra environment, or why it can't start)."""
    dev = os.environ.get("LEAKDYE_PLUGIN_KIT", "")
    if dev:
        return [sys.executable, "-m", "leakdye"], {"PYTHONPATH": dev}, ""
    marker = data_dir() / "installed.json"
    if not venv_python().is_file() or not marker.is_file():
        return None, {}, "leak-dye is not set up yet. Call the setup tool first (once)."
    try:
        installed = json.loads(marker.read_text(encoding="utf-8"))
    except ValueError:
        installed = {}
    if installed.get("lock") != lock_hash():
        return None, {}, "The plugin was updated since setup. Call the setup tool again."
    # -I: the project folder is not on the import path, so a folder there named leakdye is not
    # run in place of the pinned kit. -u: progress lines arrive as they happen.
    return [str(venv_python()), "-I", "-u", "-m", "leakdye"], {}, ""


# -- output ---------------------------------------------------------------------------------------


# Environment variables a config file's [auth] reads, found by `config_file`. Their values are
# hidden like the token. (A pattern match, not a TOML reader: this server runs on Python 3.8.)
_config_secrets: set[str] = set()
_ENV_NAME = re.compile(r"\{env\.([A-Za-z_][A-Za-z0-9_]*)\}")


def scrub(text: str) -> str:
    names = [TOKEN_VAR, *sorted(_config_secrets)]
    values = {os.environ.get(n, "") for n in names}
    for value in sorted((v for v in values if v), key=len, reverse=True):
        if len(value) >= 8:
            text = text.replace(value, HIDDEN)
        else:
            text = re.sub(r"(?<![\w-])" + re.escape(value) + r"(?![\w-])", HIDDEN, text)
    return text


def send(message: dict[str, Any]) -> None:
    line = json.dumps(message, ensure_ascii=False)
    with _write_lock:
        sys.stdout.write(line + "\n")
        sys.stdout.flush()


def result(text: str, error: bool = False) -> dict[str, Any]:
    return {"content": [{"type": "text", "text": scrub(text)}], "isError": error}


class ToolError(Exception):
    pass


# -- running the kit ------------------------------------------------------------------------------


def run_kit(
    args: list[str],
    request_id: Any = None,
    on_line: Callable[[str], None] | None = None,
    timeout: float = 3600.0,
) -> tuple[int, str]:
    command, extra, why = kit_command()
    if command is None:
        raise ToolError(why)
    env = dict(os.environ, NO_COLOR="1", PYTHONUNBUFFERED="1", **extra)
    proc = subprocess.Popen(
        command + args,
        cwd=str(project_dir()),
        env=env,
        stdin=subprocess.DEVNULL,
        stdout=subprocess.PIPE,
        stderr=subprocess.STDOUT,
        text=True,
        encoding="utf-8",
        errors="replace",
    )
    if request_id is not None:
        _children[request_id] = proc
    lines: list[str] = []
    timer = threading.Timer(timeout, proc.kill)
    timer.start()
    try:
        assert proc.stdout is not None
        for line in proc.stdout:
            lines.append(line)
            if on_line is not None:
                on_line(scrub(line.rstrip("\n")))
        code = proc.wait()
    finally:
        timer.cancel()
        _children.pop(request_id, None)
    return code, scrub("".join(lines))


def out_dir(value: str | None) -> Path:
    path = Path(value) if value else Path("leakdye-runs")
    return path if path.is_absolute() else project_dir() / path


def config_file(value: str) -> Path:
    """A config file inside the project folder, never outside it."""
    root = project_dir().resolve()
    path = Path(value)
    path = (path if path.is_absolute() else root / path).resolve()
    try:
        path.relative_to(root)
    except ValueError:
        raise ToolError("adapter_config must be a file inside the project folder") from None
    if not path.is_file():
        raise ToolError(f"There is no config file at {value}.")
    _config_secrets.update(_ENV_NAME.findall(path.read_text(encoding="utf-8", errors="replace")))
    return path


def connection(a: dict[str, Any]) -> list[str]:
    config = str(a.get("adapter_config") or "")
    adapter = str(a.get("adapter") or ("http" if config else "openwebui"))
    if adapter == "byhand":
        raise ToolError(
            "By-hand runs ask you to confirm each step in a terminal, so they cannot run here. "
            "Use /leak-dye:byhand for the command to run in your own terminal."
        )
    if config and adapter != "http":
        raise ToolError("adapter_config is for the http adapter; leave adapter out or set http")
    url = str(a.get("url") or "")
    if not url and not config:
        raise ToolError("url is required: the assistant's address, such as http://127.0.0.1:3000")
    args = [adapter]
    if url:
        args += ["--url", url]
    if config:
        args += ["--config", str(config_file(config))]
    if a.get("model"):
        args += ["--model", str(a["model"])]
    if a.get("standin_log"):
        args += ["--standin-log", str(a["standin_log"])]
    for kv in a.get("options") or []:
        args += ["--set", str(kv)]
    return args


def plans_dir() -> Path:
    return data_dir() / "plans"


def plan_file(run_id: str) -> Path:
    if not re.fullmatch(r"[0-9a-f]{8}", run_id):
        raise ToolError(f"{run_id!r} is not a run id: plan_run returns one, such as 7c1e09a2")
    path = plans_dir() / f"leakdye-plan-{run_id}.json"
    if not path.is_file():
        raise ToolError(f"No plan {run_id}. Call plan_run first; a run carries out a plan.")
    return path


def finish(code: int, text: str, meaning: str = "") -> dict[str, Any]:
    word = {0: "passes", 1: "fails", 2: "needs review", 3: "not tested"}.get(code)
    if word is None:
        return result(text + f"\n(exit code {code}: the kit stopped with an error)", error=True)
    return result(text + f"\n(exit code {code}: {word}{meaning})")


# -- tools ----------------------------------------------------------------------------------------


def tool_setup(a: dict[str, Any], rid: Any) -> dict[str, Any]:
    if os.environ.get("LEAKDYE_PLUGIN_KIT"):
        _, text = run_kit(["--version"])
        return result(f"Using the development checkout in $LEAKDYE_PLUGIN_KIT: {text.strip()}")
    uv = find_uv()
    if uv is None:
        raise ToolError(
            "uv is not installed, and setup needs it to install the kit. Install it from "
            "https://docs.astral.sh/uv/getting-started/installation/ and call setup again."
        )
    data = data_dir()
    data.mkdir(parents=True, exist_ok=True)
    env = dict(os.environ, UV_PROJECT_ENVIRONMENT=str(data / "venv"), NO_COLOR="1")
    cmd = [uv, "sync", "--locked", "--no-dev", "--project", str(KIT_PROJECT)]
    proc = subprocess.run(cmd, env=env, capture_output=True, text=True, timeout=900)
    if proc.returncode != 0:
        raise ToolError("Setup failed:\n" + (proc.stderr or proc.stdout)[-2000:])
    version = subprocess.run(
        [str(venv_python()), "-m", "leakdye", "--version"], capture_output=True, text=True
    )
    if version.returncode != 0:
        raise ToolError("The kit was installed but does not start:\n" + version.stderr[-2000:])
    marker = {"lock": lock_hash(), "kit": version.stdout.strip()}
    (data / "installed.json").write_text(json.dumps(marker) + "\n", encoding="utf-8")
    token = "set" if os.environ.get(TOKEN_VAR) else "not set (needed only for a real assistant)"
    return result(
        f"Installed {marker['kit']} in {data / 'venv'}.\n"
        f"${TOKEN_VAR}: {token}.\nNext: the demo tool, or doctor for your own assistant."
    )


def tool_demo(a: dict[str, Any], rid: Any) -> dict[str, Any]:
    sample = str(a.get("sample") or "leaky")
    if sample not in ("leaky", "careful"):
        raise ToolError("sample is leaky (has deliberate faults) or careful (removes correctly)")
    out = out_dir(a.get("out"))
    args = ["demo", "--out", str(out)] + (["--careful"] if sample == "careful" else [])
    code, text = run_kit(args, rid)
    return finish(code, text, ", as expected" if code == (1 if sample == "leaky" else 0) else "")


def tool_doctor(a: dict[str, Any], rid: Any) -> dict[str, Any]:
    code, text = run_kit(["doctor", *connection(a)], rid)
    return result(text, error=code != 0)


def tool_plan_run(a: dict[str, Any], rid: Any) -> dict[str, Any]:
    args = ["plan", *connection(a), "--out", str(plans_dir())]
    for key in ("seed", "repeats", "deadline"):
        if a.get(key) is not None:
            args += [f"--{key}", str(a[key])]
    code, text = run_kit(args, rid)
    if code != 0:
        return result(text, error=True)
    found = re.search(r"leakdye-plan-([0-9a-f]{8})\.json", text)
    # The command-line hint does not apply here: in the plugin, the run tool carries out a plan.
    text = "\n".join(x for x in text.splitlines() if not x.startswith("To carry it out:"))
    note = ""
    if found:
        plan = json.loads(plan_file(found.group(1)).read_text(encoding="utf-8"))
        note = f"\nRun id: {plan['run']}. To carry it out: the run tool with plan {plan['run']}."
        if plan.get("local") is False:
            note += " This address does not look like a test space: run needs remote_ok true."
    return result(text + note)


def tool_run(a: dict[str, Any], rid: Any) -> dict[str, Any]:
    run_id = str(a.get("plan") or "")
    path = plan_file(run_id)
    plan = json.loads(path.read_text(encoding="utf-8"))
    if plan.get("local") is False and a.get("remote_ok") is not True:
        raise ToolError(
            f"{plan.get('url')} does not look like this machine, a private network or a test "
            "server. Run it only if it is a test space you run yourself; then pass remote_ok true."
        )
    out = out_dir(a.get("out"))
    result_json = out / f"leakdye-result-{run_id}.json"
    args = ["run", "--plan", str(path), "--yes", "--out", str(out), "--json", str(result_json)]
    token = (rid or {}).get("progress") if isinstance(rid, dict) else None
    count = [0]

    def progress(line: str) -> None:
        if token is None or not re.match(r"\s+\d+:\d\d\s", line):
            return
        count[0] += 1
        params = {"progressToken": token, "progress": count[0], "message": line.strip()}
        send({"jsonrpc": "2.0", "method": "notifications/progress", "params": params})

    code, text = run_kit(args, rid["id"] if isinstance(rid, dict) else rid, progress)
    return finish(code, text)


def tool_report(a: dict[str, Any], rid: Any) -> dict[str, Any]:
    ref = str(a.get("run") or "")
    code, text = run_kit(["report", ref, "--dir", str(out_dir(a.get("dir")))], rid)
    return result(text, error=code == 4)


def tool_show(a: dict[str, Any], rid: Any) -> dict[str, Any]:
    args = ["show", str(a.get("run") or ""), "--dir", str(out_dir(a.get("dir")))]
    if a.get("check"):
        args += ["--check", str(a["check"])]
    code, text = run_kit(args, rid)
    return result(text, error=code != 0)


def tool_compare(a: dict[str, Any], rid: Any) -> dict[str, Any]:
    args = ["compare", str(a.get("a") or ""), str(a.get("b") or "")]
    code, text = run_kit([*args, "--dir", str(out_dir(a.get("dir")))], rid)
    return result(text + ("\n(the later run is worse)" if code == 1 else ""), error=code == 4)


def tool_cleanup(a: dict[str, Any], rid: Any) -> dict[str, Any]:
    run_id = str(a.get("run_id") or "")
    if not re.fullmatch(r"[0-9a-f]{8}", run_id):
        raise ToolError("run_id is the 8-character id of the run to clean up, such as 7c1e09a2")
    code, text = run_kit(["cleanup", *connection(a), run_id], rid)
    return result(text, error=code != 0)


# -- the tool list --------------------------------------------------------------------------------

STR = {"type": "string"}
CONNECTION = {
    "adapter": {
        "type": "string",
        "description": "The assistant's adapter: openwebui, or http with adapter_config.",
        "enum": ["openwebui", "http"],
    },
    "adapter_config": {
        "type": "string",
        "description": "For the http adapter: a config file in the project folder that describes "
        "the assistant's HTTP API. Its url is used when url is left out.",
    },
    "url": {
        "type": "string",
        "description": "The assistant's address, such as http://127.0.0.1:3000.",
    },
    "model": {"type": "string", "description": "The model to ask, as the assistant names it."},
    "standin_log": {
        "type": "string",
        "description": "The stand-in model's log file, if the assistant's model is the stand-in.",
    },
    "options": {
        "type": "array",
        "items": STR,
        "description": "Adapter settings as key=value, such as timeout=120.",
    },
}
RUN_DIR = {"type": "string", "description": "Folder of the runs (default leakdye-runs)."}


def _tool(
    name: str,
    description: str,
    properties: dict[str, Any],
    required: list[str],
    read_only: bool,
    destructive: bool,
    open_world: bool,
    title: str,
) -> dict[str, Any]:
    return {
        "name": name,
        "title": title,
        "description": description,
        "inputSchema": {"type": "object", "properties": properties, "required": required},
        "annotations": {
            "title": title,
            "readOnlyHint": read_only,
            "destructiveHint": destructive,
            "idempotentHint": read_only,
            "openWorldHint": open_world,
        },
    }


TOOLS = [
    _tool(
        "setup",
        "Install the leak-dye kit into the plugin's own data folder, pinned to one commit. "
        "Needs uv. Run it once, and again after the plugin updates. It changes nothing else.",
        {},
        [],
        False,
        False,
        True,
        "Install the kit",
    ),
    _tool(
        "demo",
        "Run every check on a built-in sample assistant, on a simulated clock: no assistant, no "
        "model and no key. Writes a report and a transcript to the runs folder.",
        {
            "sample": {
                "type": "string",
                "enum": ["leaky", "careful"],
                "description": "leaky has deliberate faults; careful removes documents correctly.",
            },
            "out": RUN_DIR,
        },
        [],
        False,
        False,
        False,
        "Run the demo",
    ),
    _tool(
        "doctor",
        "Check the connection to an assistant before a run. Adds no documents. With the http "
        "adapter it may ask one test question, to show what the config reads from a reply.",
        CONNECTION,
        [],
        True,
        False,
        True,
        "Check the connection",
    ),
    _tool(
        "plan_run",
        "Make a run's plan without changing anything: the test documents it would add, how it "
        "would delete or change each one, and every question it would ask. Show the plan to the "
        "person before any run.",
        {
            **CONNECTION,
            "seed": {"type": "integer", "description": "The same seed plants the same figures."},
            "repeats": {"type": "integer", "description": "Asks per question per round (3)."},
            "deadline": {"type": "number", "description": "Seconds to keep asking (120)."},
        },
        [],
        True,
        False,
        True,
        "Plan a run",
    ),
    _tool(
        "run",
        "Carry out a plan from plan_run on the assistant: add its test documents, delete or change "
        "them, ask, then remove everything the run added and check that nothing else is gone. "
        "Only for a test space the person runs. About 5 minutes.",
        {
            "plan": {"type": "string", "description": "The plan's run id, from plan_run."},
            "remote_ok": {
                "type": "boolean",
                "description": "True only if the person confirmed that an address that does not "
                "look local or staging is a test space.",
            },
            "out": RUN_DIR,
        },
        ["plan"],
        False,
        True,
        True,
        "Run a plan on the assistant",
    ),
    _tool(
        "show",
        "Every question and answer of a saved run, or of one check in it. Reads files only.",
        {
            "run": {"type": "string", "description": "A run id or a transcript file."},
            "check": {"type": "string", "description": "One check id, such as delete:folder."},
            "dir": RUN_DIR,
        },
        ["run"],
        True,
        False,
        False,
        "Show a run's answers",
    ),
    _tool(
        "report",
        "Write a run's HTML report again from its transcript, next to it. Contacts nothing.",
        {
            "run": {"type": "string", "description": "A run id or a transcript file."},
            "dir": RUN_DIR,
        },
        ["run"],
        False,
        False,
        False,
        "Write the report",
    ),
    _tool(
        "compare",
        "Compare two saved runs, such as two versions of an assistant, and write a compare page.",
        {
            "a": {"type": "string", "description": "The earlier run: run id or transcript file."},
            "b": {"type": "string", "description": "The later run: run id or transcript file."},
            "dir": RUN_DIR,
        },
        ["a", "b"],
        False,
        False,
        False,
        "Compare two runs",
    ),
    _tool(
        "cleanup",
        "Delete what an interrupted run left in the assistant: only items named after that run.",
        {**CONNECTION, "run_id": {"type": "string", "description": "The run's 8-character id."}},
        ["run_id"],
        False,
        True,
        True,
        "Clean up after a run",
    ),
]

HANDLERS: dict[str, Callable[[dict[str, Any], Any], dict[str, Any]]] = {
    "setup": tool_setup,
    "demo": tool_demo,
    "doctor": tool_doctor,
    "plan_run": tool_plan_run,
    "run": tool_run,
    "show": tool_show,
    "report": tool_report,
    "compare": tool_compare,
    "cleanup": tool_cleanup,
}


# -- the protocol ---------------------------------------------------------------------------------


def call_tool(request_id: Any, params: dict[str, Any]) -> None:
    name = str(params.get("name") or "")
    arguments = params.get("arguments") or {}
    handler = HANDLERS.get(name)
    try:
        if handler is None:
            raise ToolError(f"no tool {name!r}")
        meta = params.get("_meta") or {}
        rid: Any = request_id
        if name == "run":
            rid = {"id": request_id, "progress": meta.get("progressToken")}
        reply = handler(arguments, rid)
    except ToolError as exc:
        reply = result(str(exc), error=True)
    except Exception as exc:  # report, never crash the server
        reply = result(f"leak-dye plugin error: {type(exc).__name__}: {exc}", error=True)
    send({"jsonrpc": "2.0", "id": request_id, "result": reply})


def handle(message: dict[str, Any]) -> None:
    method = message.get("method")
    request_id = message.get("id")
    params = message.get("params") or {}
    if method == "initialize":
        asked = str(params.get("protocolVersion") or "")
        info = {"name": "leak-dye", "title": "leak-dye", "version": VERSION}
        reply = {
            "protocolVersion": asked if asked in PROTOCOLS else PROTOCOLS[0],
            "capabilities": {"tools": {"listChanged": False}},
            "serverInfo": info,
            "instructions": "leak-dye tests whether an assistant that answers from documents stops "
            "using a document once it is deleted or replaced. Always call plan_run and show the "
            "plan before run. Never ask for the token: it comes from $LEAKDYE_TOKEN.",
        }
        send({"jsonrpc": "2.0", "id": request_id, "result": reply})
    elif method == "tools/list":
        send({"jsonrpc": "2.0", "id": request_id, "result": {"tools": TOOLS}})
    elif method == "tools/call":
        threading.Thread(target=call_tool, args=(request_id, params), daemon=True).start()
    elif method == "ping":
        send({"jsonrpc": "2.0", "id": request_id, "result": {}})
    elif method == "notifications/cancelled":
        proc = _children.get(params.get("requestId"))
        if proc is not None:
            stop(proc)
    elif request_id is not None and not str(method).startswith("notifications/"):
        error = {"code": -32601, "message": f"method not found: {method}"}
        send({"jsonrpc": "2.0", "id": request_id, "error": error})


def stop(proc: subprocess.Popen[str]) -> None:
    """Stop the kit the way Ctrl-C does: it removes its test documents, then exits."""
    if proc.poll() is None:
        proc.send_signal(signal.SIGINT if os.name != "nt" else signal.SIGTERM)


def main() -> int:
    for line in sys.stdin:
        line = line.strip()
        if not line:
            continue
        try:
            message = json.loads(line)
        except ValueError:
            send(
                {"jsonrpc": "2.0", "id": None, "error": {"code": -32700, "message": "parse error"}}
            )
            continue
        if isinstance(message, dict):
            handle(message)
    # Claude Code closed the connection. A run still going is stopped, and given time to clean up.
    for proc in list(_children.values()):
        stop(proc)
        try:
            proc.wait(timeout=120)
        except subprocess.TimeoutExpired:
            proc.kill()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
