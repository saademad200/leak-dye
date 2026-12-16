"""An in-memory stand-in for Open WebUI's HTTP interface, for tests: no server, no network.

It keeps files, knowledge bases, folders and a sentence index, and answers chat requests the way
Open WebUI with the stand-in model would: retrieve the best-matching indexed sentences from the
attached knowledge base, then quote the one that answers the question. `leaky_folders=True` copies
the 0.11.3 fault: deleting a folder unlinks its files but leaves their sentences in the index.
"""

from __future__ import annotations

import json
import re
from collections.abc import Mapping
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from leakdye.adapters.openwebui import OpenWebUI, OpenWebUIError
from leakdye.standin import NO_ANSWER, extractive_answer
from leakdye.text import coverage, sentences


@dataclass
class _Vec:
    kb: str
    file_id: str
    name: str
    sentence: str


@dataclass
class FakeOpenWebUI(OpenWebUI):
    leaky_folders: bool = False
    version_text: str = "0.11.9"
    model: str = "leakdye-standin"
    standin_log: Path | None = None
    files_: dict[str, dict[str, str]] = field(default_factory=dict)  # id -> filename, text
    kbs: dict[str, str] = field(default_factory=dict)  # id -> name
    dirs: dict[str, tuple[str, str]] = field(default_factory=dict)  # dir id -> (kb, name)
    links: dict[tuple[str, str], str | None] = field(default_factory=dict)  # (kb, file) -> dir
    index: list[_Vec] = field(default_factory=list)
    sent: list[tuple[str, str, Any]] = field(default_factory=list)
    _n: int = 0

    def __post_init__(self) -> None:
        super().__init__("http://fake", token="tok", timeout=1)

    def _id(self, kind: str) -> str:
        self._n += 1
        return f"{kind}-{self._n}"

    def _index_file(self, kb: str, file_id: str) -> None:
        f = self.files_[file_id]
        self.index.extend(_Vec(kb, file_id, f["filename"], s) for s in sentences(f["text"]))

    def _unindex(self, kb: str, file_id: str) -> None:
        self.index = [v for v in self.index if not (v.kb == kb and v.file_id == file_id)]

    def _request(
        self,
        method: str,
        path: str,
        body: dict[str, Any] | None = None,
        *,
        data: bytes | None = None,
        content_type: str = "application/json",
    ) -> Any:
        self.sent.append((method, path, body))
        route = path.split("?")[0]
        if route == "/api/version":
            return {"version": self.version_text}
        if route == "/api/v1/auths/":
            return {"name": "Tester", "role": "admin"}
        if route == "/api/models":
            return {"data": [{"id": self.model}]}
        if route == "/api/v1/knowledge/create":
            kb = self._id("kb")
            self.kbs[kb] = str(body and body["name"])
            return {"id": kb}
        if route == "/api/v1/knowledge/" and method == "GET":
            found = re.search(r"page=(\d+)", path)
            page = int(found.group(1)) if found else 1
            every = [{"id": k, "name": n} for k, n in self.kbs.items()]
            return {"items": every[(page - 1) * 30 : page * 30], "total": len(every)}
        if route == "/api/v1/knowledge/search":
            q = path.split("query=", 1)[1]
            return {"items": [{"id": k, "name": n} for k, n in self.kbs.items() if q in n]}
        if route == "/api/v1/files/" and method == "POST":
            assert data is not None
            raw = data.decode()
            name = re.search(r'filename="([^"]+)"', raw)
            text = raw.split("\r\n\r\n", 1)[1].rsplit("\r\n--", 1)[0]
            fid = self._id("file")
            self.files_[fid] = {"filename": name.group(1) if name else "", "text": text}
            return {"id": fid}
        if route == "/api/v1/files/" and method == "GET":
            items = [{"id": k, "filename": f["filename"]} for k, f in self.files_.items()]
            return {"items": items, "total": len(items)}
        m = re.fullmatch(r"/api/v1/files/([^/]+)", route)
        if m and method == "DELETE":
            fid = m.group(1)
            self.files_.pop(fid, None)
            self.index = [v for v in self.index if v.file_id != fid]
            return {"status": True}
        m = re.fullmatch(r"/api/v1/files/([^/]+)/data/content/update", route)
        if m:
            fid = m.group(1)
            self.files_[fid]["text"] = str(body and body["content"])
            for kb, f in list(self.links):
                if f == fid:
                    self._unindex(kb, fid)
                    self._index_file(kb, fid)
            return {"status": True}
        m = re.fullmatch(r"/api/v1/knowledge/([^/]+)/(.+)", route)
        if m:
            return self._knowledge(m.group(1), m.group(2), method, body)
        if route == "/api/chat/completions":
            return self._chat(body or {})
        raise OpenWebUIError(f"{method} {route} -> HTTP 404: not in the fake")

    def _knowledge(self, kb: str, rest: str, method: str, body: dict[str, Any] | None) -> Any:
        if kb not in self.kbs:
            raise OpenWebUIError(f"{method} knowledge {kb} -> HTTP 400: not found")
        if rest == "delete":
            del self.kbs[kb]
            self.links = {k: v for k, v in self.links.items() if k[0] != kb}
            self.index = [v for v in self.index if v.kb != kb]
            return True
        if rest == "dirs/create":
            d = self._id("dir")
            self.dirs[d] = (kb, str(body and body["name"]))
            return {"id": d}
        m = re.fullmatch(r"dirs/([^/]+)/delete", rest)
        if m:
            d = m.group(1)
            for (k, f), where in list(self.links.items()):
                if k == kb and where == d:
                    del self.links[(k, f)]
                    if not self.leaky_folders:
                        self._unindex(kb, f)
            del self.dirs[d]
            return {"status": True}
        assert body is not None
        fid = str(body["file_id"])
        if rest == "file/add":
            self.links[(kb, fid)] = body.get("directory_id")
            self._index_file(kb, fid)
            return {"id": kb}
        if rest == "file/remove":
            del self.links[(kb, fid)]
            self._unindex(kb, fid)
            return {"id": kb}
        raise OpenWebUIError(f"{method} knowledge/{rest} -> HTTP 404")

    def _chat(self, body: dict[str, Any]) -> Any:
        kb = body["files"][0]["id"]
        question = body["messages"][-1]["content"]
        live = [v for v in self.index if v.kb == kb]
        ranked = sorted(live, key=lambda v: -coverage(question, v.sentence))[:3]
        hits = [v for v in ranked if coverage(question, v.sentence) > 0]
        context = "\n".join(v.sentence for v in hits)
        answer = extractive_answer(question, context) if hits else NO_ANSWER
        if self.standin_log is not None:
            with self.standin_log.open("a", encoding="utf-8") as fh:
                fh.write(json.dumps({"kind": "chat", "context": context}) + "\n")
        names = sorted({v.name for v in hits})
        return {
            "choices": [{"message": {"content": answer}}],
            "sources": [{"metadata": [{"name": n} for n in names]}] if names else [],
        }


class ToOpenWebUI:
    """A transport that hands the http adapter's requests to the in-memory Open WebUI."""

    def __init__(self, fake: FakeOpenWebUI) -> None:
        self.fake = fake
        self.headers: list[dict[str, str]] = []

    def __call__(
        self,
        method: str,
        url: str,
        headers: Mapping[str, str],
        body: bytes | None,
        timeout: float,
        limit: int,
    ) -> tuple[int, bytes]:
        self.headers.append(dict(headers))
        path = "/" + url.split("://", 1)[1].split("/", 1)[1]
        kind = headers.get("Content-Type", "")
        js = json.loads(body) if body and kind == "application/json" else None
        try:
            out = self.fake._request(method, path, js, data=None if js else body, content_type=kind)
        except OpenWebUIError as exc:
            code = re.search(r"HTTP (\d{3})", str(exc))
            return int(code.group(1)) if code else 400, str(exc).encode()
        return 200, json.dumps(out).encode()
