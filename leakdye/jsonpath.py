"""A small JSON-path subset, for the http adapter's config. It is a parser; nothing is evaluated.

    path   := "$" step*
    step   := "." name | "[" index "]" | "[*]" | "[" quoted "]"
    name   := a letter or "_", then letters, digits, "_" or "-"
    index  := an integer; a negative one counts from the end
    quoted := a key in double or single quotes; a backslash escapes the next character

Examples: `$.id`, `$.choices[0].message.content`, `$.sources[*].metadata[*].name`,
`$["key with spaces"]`. `[*]` takes every item of a list, or every value of an object.
"""

from __future__ import annotations

import re
from dataclasses import dataclass
from typing import Any

MAX_LENGTH = 500
_NAME = re.compile(r"[A-Za-z_][A-Za-z0-9_-]*")
_INDEX = re.compile(r"\[(-?\d{1,9})\]")

Step = str | int | None  # a key, a list index, or None for [*]


class PathError(ValueError):
    pass


@dataclass(frozen=True)
class JsonPath:
    text: str
    steps: tuple[Step, ...]

    @property
    def many(self) -> bool:
        """Whether the path can match more than one value."""
        return any(s is None for s in self.steps)

    def find(self, doc: Any) -> list[Any]:
        """Every value the path matches, in document order. No match gives an empty list."""
        found = [doc]
        for step in self.steps:
            nxt: list[Any] = []
            for node in found:
                if step is None:
                    if isinstance(node, list):
                        nxt.extend(node)
                    elif isinstance(node, dict):
                        nxt.extend(node.values())
                elif isinstance(step, int):
                    if isinstance(node, list) and -len(node) <= step < len(node):
                        nxt.append(node[step])
                elif isinstance(node, dict) and step in node:
                    nxt.append(node[step])
            found = nxt
        return found

    def one(self, doc: Any) -> Any:
        """The single value the path matches; an error if it matches none."""
        found = self.find(doc)
        if not found:
            raise PathError(f"{self.text} matched nothing in the reply")
        return found[0]


def parse(text: object) -> JsonPath:
    """Parse `text` into a JsonPath, or raise PathError saying where it went wrong."""
    if not isinstance(text, str):
        raise PathError(f"a path must be text, such as $.id, not {text!r}")
    if len(text) > MAX_LENGTH:
        raise PathError(f"a path is at most {MAX_LENGTH} characters")
    if not text.startswith("$"):
        raise PathError(f"{text!r}: a path starts with $")
    steps: list[Step] = []
    i = 1
    while i < len(text):
        c = text[i]
        if c == ".":
            m = _NAME.match(text, i + 1)
            if not m:
                raise PathError(f"{text!r}: a name must follow the '.' at position {i}")
            steps.append(m.group())
            i = m.end()
        elif c == "[":
            if text.startswith("[*]", i):
                steps.append(None)
                i += 3
                continue
            m = _INDEX.match(text, i)
            if m:
                steps.append(int(m.group(1)))
                i = m.end()
                continue
            if i + 1 < len(text) and text[i + 1] in "\"'":
                key, i = _quoted(text, i + 1)
                steps.append(key)
                continue
            raise PathError(f"{text!r}: at position {i}, '[' must hold a number, * or a quoted key")
        else:
            raise PathError(f"{text!r}: unexpected {c!r} at position {i}")
    return JsonPath(text, tuple(steps))


def _quoted(text: str, start: int) -> tuple[str, int]:
    """The key quoted at `start`, and the position after its closing ']'."""
    quote = text[start]
    key: list[str] = []
    j = start + 1
    while j < len(text):
        c = text[j]
        if c == "\\" and j + 1 < len(text):
            key.append(text[j + 1])
            j += 2
            continue
        if c == quote:
            if text.startswith("]", j + 1):
                return "".join(key), j + 2
            raise PathError(f"{text!r}: a quoted key must be followed by ']' at position {j + 1}")
        key.append(c)
        j += 1
    raise PathError(f"{text!r}: the quoted key that starts at position {start} is not closed")
