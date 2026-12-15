"""Run `tracer run byhand` against a local Open WebUI, with a script in the tester's seat.

The kit prints its by-hand instructions; this script reads them, carries each one out through Open
WebUI's own HTTP interface (the same calls its web pages make), and presses Enter, using the
scripted tester from app/tests/hand_tester.py. Questions go over Open WebUI's chat address, so
nothing is pasted. Everything the kit printed, plus the tester's Enter presses, is saved as
`terminal-<label>.txt`.

usage: TRACER_TOKEN=... uv run --project app python -I drive.py <base url> <label> <stand-in log>
       [paste]

With `paste`, the kit prints each question instead; the scripted tester sends it through Open
WebUI's chat interface and pastes the reply back, and the run tests the folder path only, with one
repeat, as the docs suggest for pasting.

The token is read from the environment and is never printed or saved. The script creates one
knowledge base to work in ("by-hand test space <label>") and deletes it after the run.
"""

from __future__ import annotations

import io
import json
import os
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
APP = HERE.parents[2] / "app"
sys.path.insert(0, str(APP / "tests"))

import tracer.cli as cli  # noqa: E402
from hand_tester import HandTester  # noqa: E402
from tracer.adapters.openwebui import OpenWebUI  # noqa: E402


class Recorder(HandTester):
    """The scripted tester, also keeping what the terminal would show."""

    screen: io.StringIO

    def write(self, text: str) -> int:
        self.screen.write(text)
        return super().write(text)

    def readline(self) -> str:
        line = super().readline()
        self.screen.write("⏎\n" if line == "\n" else line)
        return line


def main() -> int:
    base, label, standin_log = sys.argv[1], sys.argv[2], sys.argv[3]
    paste = sys.argv[4:] == ["paste"]
    token = os.environ["TRACER_TOKEN"]
    client = OpenWebUI(base, token)
    kb = client.create_knowledge(f"by-hand test space {label}", "Used by one tracer test run.")
    tester = Recorder(client, kb)
    tester.screen = io.StringIO()
    docs = HERE / "documents"
    docs.mkdir(exist_ok=True)
    argv = [
        "run", "byhand", "--standin-log", standin_log, "--seed", "43", "--out", str(HERE),
        "--yes", "--set", f"name=Open WebUI {label}, by hand", "--set", f"docs={docs}",
    ]  # fmt: skip
    if paste:
        argv += ["--set", "ask=paste", "--set", "remove=folder", "--repeats", "1"]
    else:
        argv += [
            "--url", f"{base}/api", "--model", "tracer-standin", "--set", "ask=http",
            "--set", "remove=file,folder", "--set", "change=edit",
            "--set", "extra=" + json.dumps({"files": [{"type": "collection", "id": kb}]}),
        ]  # fmt: skip
    sys.stdin, sys.stdout = tester, tester  # type: ignore[assignment]
    try:
        code = cli.main(argv, out=tester)  # type: ignore[arg-type]
    finally:
        sys.stdin, sys.stdout = sys.__stdin__, sys.__stdout__
        client.delete_knowledge(kb)
    text = tester.screen.getvalue().replace(str(HERE) + "/", "").replace(str(HERE), ".")
    name = f"terminal-{label}{'-paste' if paste else ''}.txt"
    (HERE / name).write_text(f"exit code {code}\n{text}", encoding="utf-8")
    print(f"{label}: exit code {code}; steps {tester.steps}")
    return code


if __name__ == "__main__":
    sys.exit(main())
