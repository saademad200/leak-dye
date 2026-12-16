"""The GitHub Action's one step. It turns the inputs into leakdye commands, runs them from this
checkout of the kit (no install, no download), and sets the outputs.

Inputs arrive as environment variables, never pasted into a script, so an input cannot inject
shell code. An error never looks like a pass: if the kit stops before writing its result, the
verdict output is "error" and the step fails.

For a real assistant it first writes the plan (what will be added, changed and asked) into the log,
then carries out that plan. An address that does not look like a test space stops the step before
anything changes, unless `allow-remote` is true.
"""

from __future__ import annotations

import json
import os
import sys
from collections.abc import Mapping
from pathlib import Path

KIT = Path(__file__).resolve().parent.parent
ERROR = 4


def _get(env: Mapping[str, str], name: str) -> str:
    return env.get(f"INPUT_{name.upper().replace('-', '_')}", "").strip()


def _settings(env: Mapping[str, str]) -> list[str]:
    args: list[str] = []
    for name in ("seed", "repeats", "deadline"):
        value = _get(env, name)
        if value:
            args += [f"--{name}", value]
    return args


def _adapter(env: Mapping[str, str]) -> str:
    """The adapter: as given, or http when only a config file is given."""
    return _get(env, "adapter") or ("http" if _get(env, "adapter-config") else "")


def _connection(env: Mapping[str, str]) -> list[str]:
    args = [_adapter(env)]
    if _get(env, "url"):
        args += ["--url", _get(env, "url")]
    if _get(env, "adapter-config"):
        args += ["--config", _get(env, "adapter-config")]
    if _get(env, "model"):
        args += ["--model", _get(env, "model")]
    if _get(env, "standin-log"):
        args += ["--standin-log", _get(env, "standin-log")]
    for line in _get(env, "options").splitlines():
        if line.strip():
            args += ["--set", line.strip()]
    return args


class InputError(ValueError):
    pass


def commands(env: Mapping[str, str], out: Path) -> list[list[str]]:
    """The leakdye commands to run, in order. The last one gives the verdict."""
    demo = _get(env, "demo")
    outputs = [
        "--json",
        str(out / "leakdye-result.json"),
        "--junit",
        str(out / "leakdye-junit.xml"),
    ]
    outputs += ["--fail-on", _get(env, "fail-on") or "review", "--out", str(out)]
    if demo:
        if demo not in ("leaky", "careful"):
            raise InputError(f"demo must be leaky or careful, not {demo!r}")
        args = ["demo"] + (["--careful"] if demo == "careful" else [])
        seed = _get(env, "seed")
        return [args + (["--seed", seed] if seed else []) + outputs]
    adapter, config = _adapter(env), _get(env, "adapter-config")
    if not adapter:
        raise InputError(
            "set adapter (such as openwebui), adapter-config for any HTTP API, or demo to try "
            "the built-in sample"
        )
    if config and adapter != "http":
        raise InputError("adapter-config is for the http adapter; leave adapter empty")
    if not _get(env, "url") and not config:
        raise InputError("set url, the assistant's address")
    plan = ["plan", *_connection(env), *_settings(env), "--out", str(out)]
    return [plan, ["run", "--plan", "{plan}", "--yes", *outputs]]


def _output(env: Mapping[str, str], **values: str) -> None:
    path = env.get("GITHUB_OUTPUT")
    if not path:
        return
    with open(path, "a", encoding="utf-8") as fh:
        for key, value in values.items():
            fh.write(f"{key}={value}\n")


def main(env: Mapping[str, str] | None = None) -> int:
    env = os.environ if env is None else env
    if sys.version_info < (3, 11):  # noqa: UP036 (the runner's python3 may be older)
        print("::error::leak-dye needs Python 3.11 or later; add actions/setup-python first.")
        _output(env, verdict="error", **{"exit-code": str(ERROR)})
        return ERROR
    sys.path.insert(0, str(KIT))
    from leakdye import cli
    from leakdye.adapters.base import AdapterError
    from leakdye.adapters.httpconfig import load, secret_values
    from leakdye.where import warning

    config = _get(env, "adapter-config")
    hidden = [env.get("LEAKDYE_TOKEN", "")]
    hidden += list(secret_values(config)) if config and not _get(env, "demo") else []
    if env.get("GITHUB_ACTIONS") == "true":
        for value in dict.fromkeys(hidden):  # each once, in order
            if value:  # a runner command: the runner hides the value, it is not shown
                print(f"::add-mask::{value}")
    out = Path(_get(env, "out") or "leakdye-results")
    out.mkdir(parents=True, exist_ok=True)
    try:
        steps = commands(env, out)
    except InputError as exc:
        print(f"::error::{exc}")
        _output(env, verdict="error", **{"exit-code": str(ERROR)})
        return ERROR
    url = _get(env, "url")
    if config and not url and not _get(env, "demo"):
        try:
            url = load(config).url or ""
        except AdapterError as exc:
            print(f"::error::{exc}")
            _output(env, verdict="error", **{"exit-code": str(ERROR)})
            return ERROR
    if url and not _get(env, "demo") and _get(env, "allow-remote").lower() != "true":
        w = warning(url)
        if w:
            print(f"::error::{w} Set allow-remote: true if this is a test space.")
            _output(env, verdict="error", **{"exit-code": str(ERROR)})
            return ERROR
    result = out / "leakdye-result.json"
    result.unlink(missing_ok=True)  # a result from an earlier step must not count for this one
    earlier = set(out.glob("leakdye-plan-*.json"))
    code = ERROR
    for args in steps:
        if "{plan}" in args:
            made = sorted(set(out.glob("leakdye-plan-*.json")) - earlier)
            if len(made) != 1:
                break
            args = [str(made[0]) if a == "{plan}" else a for a in args]
        print(f"$ leakdye {' '.join(args)}", flush=True)
        code = cli.main(args)
        sys.stdout.flush()
        if code != 0 and args[0] == "plan":
            break
    verdict, run_id = "error", ""
    if result.is_file():
        data = json.loads(result.read_text(encoding="utf-8"))
        verdict, run_id = str(data.get("verdict", "error")), str(data.get("run", ""))
    if verdict == "error" and code == 0:
        code = ERROR  # no result means no pass
    values = {"verdict": verdict, "exit-code": str(code), "run-id": run_id}
    if run_id:
        values["transcript"] = str(out / f"leakdye-{run_id}.jsonl")
        values["report"] = str(out / f"leakdye-report-{run_id}.html")
        values["json"] = str(result)
        values["junit"] = str(out / "leakdye-junit.xml")
    _output(env, **values)
    return code


if __name__ == "__main__":
    raise SystemExit(main())
