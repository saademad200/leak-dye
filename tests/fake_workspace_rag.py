"""An in-memory assistant built around stored files and workspaces, driven through the http adapter
by tests/configs/workspace.toml. A file is stored once, in a folder, and attached to a workspace;
each attachment is its own record with its own search entries, and nothing stops the same file
being attached twice. Its deletes of folders and stored files are DELETE requests with a JSON body.

It is called as the adapter's transport, so no socket is opened. `remove_one_record=True` copies
a known bug: removing a file from a workspace looks up one record for that file and removes only
that one, so a file attached twice stays answerable through the other record.
"""

from __future__ import annotations

import json
import re
from collections.abc import Mapping
from dataclasses import dataclass, field
from typing import Any

from leakdye.standin import NO_ANSWER, extractive_answer
from leakdye.text import coverage, sentences


@dataclass
class Record:
    space: str
    path: str
    entries: list[str]


@dataclass
class WorkspaceRag:
    token: str
    remove_one_record: bool = False
    folders: set[str] = field(default_factory=set)
    files: dict[str, dict[str, str]] = field(default_factory=dict)  # path -> name, text
    spaces: dict[str, str] = field(default_factory=dict)  # slug -> name
    records: list[Record] = field(default_factory=list)
    seen: list[tuple[str, str, Any]] = field(default_factory=list)  # method, path, body
    _n: int = 0

    def __call__(
        self,
        method: str,
        url: str,
        headers: Mapping[str, str],
        body: bytes | None,
        timeout: float,
        limit: int,
    ) -> tuple[int, bytes]:
        path = "/" + url.split("://", 1)[1].split("/", 1)[1]
        data = json.loads(body) if body else {}
        self.seen.append((method, path, data))
        if headers.get("Authorization") != f"Bearer {self.token}":
            return 401, b'{"error": "unknown token"}'
        route = path.split("?")[0]
        reply = self._route(method, route, data)
        if reply is None:
            return 404, b'{"error": "not found"}'
        status, out = reply
        return status, json.dumps(out).encode()

    def _route(self, method: str, route: str, data: dict[str, Any]) -> tuple[int, Any] | None:
        if route == "/version" and method == "GET":
            return 200, {"version": "1.0"}
        if route == "/spaces" and method == "POST":
            slug = f"s{len(self.spaces) + 1}"
            self.spaces[slug] = data["name"]
            return 200, {"space": {"slug": slug}}
        if route == "/spaces" and method == "GET":
            return 200, {"spaces": [{"slug": k, "name": v} for k, v in self.spaces.items()]}
        if route == "/folders" and method == "POST":
            self.folders.add(data["name"])
            return 200, {"ok": True}
        if route == "/folders" and method == "GET":
            return 200, {"folders": [{"name": f} for f in sorted(self.folders)]}
        if route == "/folders" and method == "DELETE":
            name = data["name"]
            if name not in self.folders:
                return 404, {"error": "no such folder"}
            self.folders.discard(name)
            gone = [p for p in self.files if p.startswith(f"{name}/")]
            for p in gone:
                self._purge(p)
            return 200, {"ok": True}
        if route == "/files" and method == "POST":
            folder = data.get("folder") or "custom"
            if folder != "custom" and folder not in self.folders:
                return 404, {"error": "no such folder"}
            self._n += 1
            path = f"{folder}/{data['name']}-{self._n}.json"
            self.files[path] = {"name": data["name"], "text": data["text"]}
            return 200, {"file": {"path": path}}
        if route == "/files" and method == "GET":
            every = [{"path": p, "name": f["name"]} for p, f in sorted(self.files.items())]
            return 200, {"files": every}
        if route == "/files" and method == "DELETE":
            for p in data["paths"]:
                self._purge(p)
            return 200, {"ok": True}
        m = re.fullmatch(r"/spaces/([^/]+)(/attach|/detach|/ask)?", route)
        if not m or m.group(1) not in self.spaces:
            return None
        slug, action = m.group(1), m.group(2)
        if action is None and method == "DELETE":
            del self.spaces[slug]
            self.records = [r for r in self.records if r.space != slug]
            return 200, {"ok": True}
        if action == "/attach" and method == "POST":
            f = self.files.get(data["path"])
            if f is None:
                return 404, {"error": "no such file"}
            self.records.append(Record(slug, data["path"], sentences(f["text"])))
            return 200, {"ok": True}
        if action == "/detach" and method == "POST":
            self._detach(slug, data["path"])
            return 200, {"ok": True}
        if action == "/ask" and method == "POST":
            return 200, self._ask(slug, str(data["question"]))
        return None

    def _detach(self, slug: str, path: str) -> None:
        mine = [r for r in self.records if r.space == slug and r.path == path]
        drop = mine[:1] if self.remove_one_record else mine
        self.records = [r for r in self.records if not any(r is d for d in drop)]

    def _purge(self, path: str) -> None:
        """Delete a stored file and detach it from every workspace."""
        self.files.pop(path, None)
        for slug in {r.space for r in self.records if r.path == path}:
            self._detach(slug, path)

    def _ask(self, slug: str, question: str) -> dict[str, Any]:
        entries = [
            (self.files.get(r.path, {}).get("name", r.path), s)
            for r in self.records
            if r.space == slug
            for s in r.entries
        ]
        ranked = sorted(entries, key=lambda e: -coverage(question, e[1]))[:3]
        hits = [e for e in ranked if coverage(question, e[1]) > 0]
        context = "\n".join(e[1] for e in hits)
        text = extractive_answer(question, context) if hits else NO_ANSWER
        return {"text": text, "sources": [{"title": n} for n in sorted({e[0] for e in hits})]}
