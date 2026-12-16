"""An in-memory assistant with an API shaped nothing like Open WebUI's, driven through the http
adapter by tests/configs/simple.toml. It proves the config format is not Open WebUI in disguise.

It is called as the adapter's transport, so no socket is opened. `leaky_delete=True` keeps a
deleted document's search entries, so its text stays answerable.
"""

from __future__ import annotations

import json
import re
from collections.abc import Mapping
from dataclasses import dataclass, field
from typing import Any

from leakdye.standin import NO_ANSWER, extractive_answer
from leakdye.text import coverage, sentences

PAGE = 2  # small, so lists take several pages


@dataclass
class SimpleRag:
    key: str
    token: str
    leaky_delete: bool = False
    docs: dict[int, dict[str, str]] = field(default_factory=dict)
    index: list[tuple[int, str, str]] = field(default_factory=list)  # doc id, name, sentence
    conversations: dict[str, list[str]] = field(default_factory=dict)
    seen: list[tuple[str, str]] = field(default_factory=list)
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
        self.seen.append((method, path))
        if headers.get("Authorization") != f"Bearer {self.token}":
            return 401, b'{"error": "unknown token"}'
        if headers.get("X-Api-Key") != self.key:
            # A careless server that quotes the credential back.
            return 403, f"key {headers.get('X-Api-Key')} is not valid".encode()
        data = json.loads(body) if body else {}
        route = path.split("?")[0]
        if route == "/v2/info":
            return 200, b'{"build": {"version": "2.4"}}'
        if route == "/v2/whoami":
            return 200, json.dumps({"key": headers.get("X-Api-Key"), "user": "tester"}).encode()
        if route == "/v2/fail":
            told = f"Authorization was {headers.get('Authorization')} " + "x" * 300
            return 500, told.encode()
        if route == "/v2/documents" and method == "POST":
            self._n += 1
            self.docs[self._n] = {"name": data["name"], "content": data["content"]}
            self.index += [(self._n, data["name"], s) for s in sentences(data["content"])]
            return 201, json.dumps({"document": {"id": self._n}}).encode()
        if route == "/v2/documents" and method == "GET":
            found = re.search(r"page=(\d+)", path)
            page = int(found.group(1)) if found else 1
            every = [{"id": k, "name": d["name"]} for k, d in sorted(self.docs.items())]
            return 200, json.dumps({"data": every[(page - 1) * PAGE : page * PAGE]}).encode()
        m = re.fullmatch(r"/v2/documents/(\d+)", route)
        if m and method == "DELETE":
            doc = int(m.group(1))
            if doc not in self.docs:
                return 404, b'{"error": "no such document"}'
            del self.docs[doc]
            if not self.leaky_delete:
                self.index = [e for e in self.index if e[0] != doc]
            return 204, b""
        if route == "/v2/ask" and method == "POST":
            return 200, json.dumps(self._ask(data)).encode()
        return 404, b'{"error": "not found"}'

    def _ask(self, data: dict[str, Any]) -> dict[str, Any]:
        cid = data.get("conversation_id") or f"conv-{len(self.conversations) + 1}"
        question = str(data["query"])
        self.conversations.setdefault(cid, []).append(question)
        ranked = sorted(self.index, key=lambda e: -coverage(question, e[2]))[:3]
        hits = [e for e in ranked if coverage(question, e[2]) > 0]
        context = "\n".join(e[2] for e in hits)
        text = extractive_answer(question, context) if hits else NO_ANSWER
        names = sorted({e[1] for e in hits})
        return {
            "conversation_id": cid,
            "reply": {"text": text},
            "citations": [{"document_name": n} for n in names],
        }
