"""The transcript: a JSON-lines record of everything a run did and everything it was told.

Results are computed from the transcript alone (see `score.py`), so a saved transcript can be
re-scored and re-reported at any time and always gives the same output. Keys are written sorted so
two identical runs give identical files. Tokens and passwords are never passed in.

Event types: `run` (settings), `confirm`, `plant` (a test document and its fact), `action` (add,
remove or replace, with its time and any error), `ask` (one question and what came back), `skip`
(a check that could not run, with the reason), `cleanup`, `end`.

A token never reaches the transcript: the command line passes it in only so that `write` can
replace any copy of it (a server may quote a request back in an error) with `[token]`.
"""

from __future__ import annotations

import json
import re
from pathlib import Path
from typing import Any, TextIO

FORMAT = "leakdye-transcript/1"
# Transcripts written before the kit was renamed (it was called tracer then) still read.
FORMATS = (FORMAT, "tracer-transcript/1")

Event = dict[str, Any]
HIDDEN = "[token]"


def scrub(value: Any, secrets: tuple[str, ...]) -> Any:
    """`value` with every copy of each secret replaced by `[token]`, through lists and dicts."""
    if not secrets:
        return value
    if isinstance(value, str):
        for s in secrets:
            if len(s) >= 8:
                value = value.replace(s, HIDDEN)
            else:  # too short to replace inside words without mangling them
                value = re.sub(rf"(?<![\w-]){re.escape(s)}(?![\w-])", HIDDEN, value)
        return value
    if isinstance(value, dict):
        return {k: scrub(v, secrets) for k, v in value.items()}
    if isinstance(value, (list, tuple)):
        return [scrub(v, secrets) for v in value]
    return value


class Transcript:
    """Keeps events in memory and, if given a path, writes each one to disk as it happens, so a
    crash loses nothing that was already done. An existing file is never appended to: it is an
    error unless `overwrite` is set (the demo, whose run ids repeat)."""

    def __init__(
        self, path: Path | None = None, overwrite: bool = False, secrets: tuple[str, ...] = ()
    ) -> None:
        self.events: list[Event] = []
        self.path = path
        self._secrets = tuple(s for s in secrets if s)
        self._fh: TextIO | None = None
        if path is not None:
            path.parent.mkdir(parents=True, exist_ok=True)
            self._fh = path.open("w" if overwrite else "x", encoding="utf-8")

    def write(self, kind: str, **fields: Any) -> Event:
        event: Event = scrub({"type": kind, **fields}, self._secrets)
        self.events.append(event)
        if self._fh is not None:
            self._fh.write(dumps(event) + "\n")
            self._fh.flush()
        return event

    def close(self) -> None:
        if self._fh is not None:
            self._fh.close()
            self._fh = None

    def __enter__(self) -> Transcript:
        return self

    def __exit__(self, *exc: object) -> None:
        self.close()


def dumps(event: Event) -> str:
    return json.dumps(event, sort_keys=True, ensure_ascii=False, separators=(",", ":"))


def read(path: Path) -> list[Event]:
    events: list[Event] = []
    with path.open(encoding="utf-8") as fh:
        for n, line in enumerate(fh, 1):
            if not line.strip():
                continue
            try:
                event = json.loads(line)
            except json.JSONDecodeError as exc:
                raise ValueError(f"{path}:{n}: not a JSON line ({exc.msg})") from exc
            if not isinstance(event, dict) or "type" not in event:
                raise ValueError(f"{path}:{n}: not a transcript event")
            events.append(event)
    if not events or events[0]["type"] != "run" or events[0].get("format") not in FORMATS:
        raise ValueError(f"{path}: not a {FORMAT} transcript (the first line must be the run)")
    return events


def kit_name(run: Event) -> str:
    """The kit that recorded a run, under its current name."""
    kit = str(run.get("kit", "leak-dye"))
    if kit.startswith("tracer "):
        return f"leak-dye {kit.removeprefix('tracer ')}, then called tracer"
    return kit
