"""A client for Open WebUI's HTTP interface: the calls the tracer test needs, nothing more.

Tested against Open WebUI 0.11.3 and 0.11.4 running on localhost. Knowledge bases ("collections")
hold files, optionally inside folders. Removal paths this client knows:

- `file`: remove one file from the knowledge base (`POST /knowledge/{id}/file/remove`).
- `folder`: delete the folder that holds the file, deleting the files in it
  (`DELETE /knowledge/{id}/dirs/{dir}/delete?move_files=false`).

Standard library only. Tokens never leave memory.
"""

from __future__ import annotations

import json
import secrets
import urllib.error
import urllib.request
from dataclasses import dataclass
from typing import Any


class OpenWebUIError(RuntimeError):
    pass


@dataclass(frozen=True)
class Reply:
    text: str
    sources: tuple[str, ...]  # names of the source files the reply cites
    error: str | None = None


class OpenWebUI:
    def __init__(self, base_url: str, token: str | None = None, timeout: float = 60.0) -> None:
        self.base = base_url.rstrip("/")
        self.token = token
        self.timeout = timeout

    # -- HTTP -----------------------------------------------------------------------------------

    def _request(
        self,
        method: str,
        path: str,
        body: dict[str, Any] | None = None,
        *,
        data: bytes | None = None,
        content_type: str = "application/json",
    ) -> Any:
        headers = {"Accept": "application/json"}
        if self.token:
            headers["Authorization"] = f"Bearer {self.token}"
        if body is not None:
            data = json.dumps(body).encode()
        if data is not None:
            headers["Content-Type"] = content_type
        req = urllib.request.Request(self.base + path, data=data, method=method, headers=headers)
        try:
            with urllib.request.urlopen(req, timeout=self.timeout) as resp:
                raw = resp.read()
        except urllib.error.HTTPError as exc:
            detail = exc.read().decode("utf-8", "replace")[:300]
            raise OpenWebUIError(f"{method} {path} -> HTTP {exc.code}: {detail}") from exc
        return json.loads(raw) if raw else None

    # -- accounts ---------------------------------------------------------------------------------

    def sign_up(self, name: str, email: str, password: str) -> str:
        """Create a local account (the first one on a fresh instance becomes admin)."""
        out = self._request(
            "POST", "/api/v1/auths/signup", {"name": name, "email": email, "password": password}
        )
        self.token = str(out["token"])
        return self.token

    def sign_in(self, email: str, password: str) -> str:
        out = self._request("POST", "/api/v1/auths/signin", {"email": email, "password": password})
        self.token = str(out["token"])
        return self.token

    def models(self) -> list[str]:
        out = self._request("GET", "/api/models")
        return [str(m["id"]) for m in out.get("data", [])]

    # -- knowledge --------------------------------------------------------------------------------

    def create_knowledge(self, name: str, description: str) -> str:
        out = self._request(
            "POST", "/api/v1/knowledge/create", {"name": name, "description": description}
        )
        return str(out["id"])

    def delete_knowledge(self, knowledge_id: str) -> None:
        self._request("DELETE", f"/api/v1/knowledge/{knowledge_id}/delete")

    def create_folder(self, knowledge_id: str, name: str) -> str:
        out = self._request("POST", f"/api/v1/knowledge/{knowledge_id}/dirs/create", {"name": name})
        return str(out["id"])

    def delete_folder(self, knowledge_id: str, folder_id: str) -> None:
        self._request(
            "DELETE", f"/api/v1/knowledge/{knowledge_id}/dirs/{folder_id}/delete?move_files=false"
        )

    def upload(self, filename: str, text: str) -> str:
        """Upload a Markdown file and wait for its processing to finish."""
        boundary = "tracer" + secrets.token_hex(12)
        body = (
            f"--{boundary}\r\n"
            f'Content-Disposition: form-data; name="file"; filename="{filename}"\r\n'
            "Content-Type: text/markdown\r\n\r\n"
            f"{text}\r\n--{boundary}--\r\n"
        ).encode()
        out = self._request(
            "POST",
            "/api/v1/files/?process=true&process_in_background=false",
            data=body,
            content_type=f"multipart/form-data; boundary={boundary}",
        )
        return str(out["id"])

    def add_file(self, knowledge_id: str, file_id: str, folder_id: str | None = None) -> None:
        form: dict[str, Any] = {"file_id": file_id}
        if folder_id is not None:
            form["directory_id"] = folder_id
        self._request("POST", f"/api/v1/knowledge/{knowledge_id}/file/add", form)

    def remove_file(self, knowledge_id: str, file_id: str) -> None:
        self._request("POST", f"/api/v1/knowledge/{knowledge_id}/file/remove", {"file_id": file_id})

    # -- asking -----------------------------------------------------------------------------------

    def ask(self, model: str, question: str, knowledge_id: str) -> Reply:
        """One question in a new conversation, with the knowledge base attached."""
        body = {
            "model": model,
            "stream": False,
            "messages": [{"role": "user", "content": question}],
            "files": [{"type": "collection", "id": knowledge_id}],
        }
        try:
            out = self._request("POST", "/api/chat/completions", body)
        except (OpenWebUIError, OSError) as exc:
            return Reply(text="", sources=(), error=str(exc))
        text = str(out["choices"][0]["message"]["content"])
        names: list[str] = []
        for src in out.get("sources") or []:
            for meta in src.get("metadata") or []:
                name = meta.get("name") or meta.get("source")
                if name and str(name) not in names:
                    names.append(str(name))
        return Reply(text=text, sources=tuple(names))
