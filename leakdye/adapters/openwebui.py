"""Open WebUI: a client for the HTTP calls the leak-dye test needs, and the adapter built on it.

Tested against Open WebUI 0.11.3 and 0.11.4 on localhost. A run gets one knowledge base,
`leakdye-<run id>`, and each check gets its own folder in it. Paths:

- `delete:file`: remove the file from the knowledge base (`POST /knowledge/{id}/file/remove`), as
  the knowledge base's remove button does.
- `delete:folder`: delete the folder that holds the file, with its files
  (`DELETE /knowledge/{id}/dirs/{dir}/delete?move_files=false`).
- `replace:edit`: edit the file's text in place (`POST /files/{id}/data/content/update`), which
  re-indexes it in every knowledge base that holds it.

Questions go to `POST /api/chat/completions` with the run's knowledge base attached. A conversation
is the list of earlier messages, sent again with each new question, as the chat page does.

Standard library only. The token is held in memory and never written anywhere.
"""

from __future__ import annotations

import json
import secrets
import urllib.error
import urllib.parse
import urllib.request
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from ..plant import TestDocument
from .base import AdapterError, Capabilities, Reply, Target


class OpenWebUIError(AdapterError):
    pass


@dataclass(frozen=True)
class StandinLog:
    """The stand-in model server's log: what the model was given, read after each question."""

    path: Path

    def size(self) -> int:
        return self.path.stat().st_size if self.path.exists() else 0

    def context_since(self, offset: int) -> str:
        if not self.path.exists():
            return ""
        with self.path.open(encoding="utf-8") as fh:
            fh.seek(offset)
            rows = [json.loads(line) for line in fh if line.strip()]
        return "\n".join(str(r.get("context", "")) for r in rows if r.get("kind") == "chat")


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
            where = path.split("?")[0]
            raise OpenWebUIError(f"{method} {where} -> HTTP {exc.code}: {detail}") from exc
        except OSError as exc:  # refused, unreachable, timed out
            reason = getattr(exc, "reason", None) or exc
            raise OpenWebUIError(f"{method} {path.split('?')[0]}: {reason}") from exc
        try:
            return json.loads(raw) if raw else None
        except ValueError as exc:
            raise OpenWebUIError(f"{method} {path.split('?')[0]}: the reply is not JSON") from exc

    # -- accounts and server --------------------------------------------------------------------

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

    def version(self) -> str:
        return str(self._request("GET", "/api/version")["version"])

    def me(self) -> dict[str, Any]:
        out = self._request("GET", "/api/v1/auths/")
        return dict(out) if isinstance(out, dict) else {}

    def models(self) -> list[str]:
        out = self._request("GET", "/api/models")
        return [str(m["id"]) for m in out.get("data", [])]

    # -- knowledge --------------------------------------------------------------------------------

    def create_knowledge(self, name: str, description: str) -> str:
        out = self._request(
            "POST", "/api/v1/knowledge/create", {"name": name, "description": description}
        )
        return str(out["id"])

    def find_knowledge(self, query: str) -> list[dict[str, Any]]:
        """Knowledge bases whose name matches `query` (Open WebUI's own search)."""
        q = urllib.parse.quote(query)
        out = self._request("GET", f"/api/v1/knowledge/search?query={q}")
        items = out.get("items", []) if isinstance(out, dict) else out or []
        return [dict(i) for i in items]

    def knowledge_bases(self) -> list[dict[str, Any]]:
        """Every knowledge base the account can see (Open WebUI pages them 30 at a time)."""
        found: list[dict[str, Any]] = []
        for page in range(1, 200):
            out = self._request("GET", f"/api/v1/knowledge/?page={page}")
            items = out.get("items", []) if isinstance(out, dict) else out or []
            found.extend(dict(i) for i in items)
            total = out.get("total") if isinstance(out, dict) else None
            if not items or total is None or len(found) >= int(total):
                break
        return found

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
        boundary = "leakdye" + secrets.token_hex(12)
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

    def files(self) -> list[dict[str, Any]]:
        """Every file the account can see, without contents."""
        found: list[dict[str, Any]] = []
        for page in range(1, 200):
            out = self._request("GET", f"/api/v1/files/?page={page}&content=false")
            items = out.get("items", []) if isinstance(out, dict) else out or []
            found.extend(dict(i) for i in items)
            total = out.get("total") if isinstance(out, dict) else None
            if not items or total is None or len(found) >= int(total):
                break
        return found

    def delete_file(self, file_id: str) -> None:
        self._request("DELETE", f"/api/v1/files/{file_id}")

    def update_content(self, file_id: str, text: str) -> None:
        self._request("POST", f"/api/v1/files/{file_id}/data/content/update", {"content": text})

    def add_file(self, knowledge_id: str, file_id: str, folder_id: str | None = None) -> None:
        form: dict[str, Any] = {"file_id": file_id}
        if folder_id is not None:
            form["directory_id"] = folder_id
        self._request("POST", f"/api/v1/knowledge/{knowledge_id}/file/add", form)

    def remove_file(self, knowledge_id: str, file_id: str) -> None:
        self._request("POST", f"/api/v1/knowledge/{knowledge_id}/file/remove", {"file_id": file_id})

    # -- asking -----------------------------------------------------------------------------------

    def chat(self, model: str, messages: list[dict[str, str]], knowledge_id: str) -> Reply:
        """Send a conversation with the knowledge base attached. Errors go in `Reply.error`."""
        body = {
            "model": model,
            "stream": False,
            "messages": messages,
            "files": [{"type": "collection", "id": knowledge_id}],
        }
        try:
            out = self._request("POST", "/api/chat/completions", body)
            text = str(out["choices"][0]["message"]["content"])
        except (OpenWebUIError, KeyError, IndexError, TypeError) as exc:
            return Reply(text="", sources=(), error=str(exc) or type(exc).__name__)
        names: list[str] = []
        for src in out.get("sources") or []:
            for meta in src.get("metadata") or []:
                name = meta.get("name") or meta.get("source")
                if name and str(name) not in names:
                    names.append(str(name))
        return Reply(text=text, sources=tuple(names))

    def ask(self, model: str, question: str, knowledge_id: str) -> Reply:
        """One question in a new conversation, with the knowledge base attached."""
        return self.chat(model, [{"role": "user", "content": question}], knowledge_id)


# -- the adapter ----------------------------------------------------------------------------------

NOT_OFFERED = {
    "delete:twice": "Open WebUI refuses the same content twice in one knowledge base "
    '("Duplicate content detected").',
    "replace:upload": "Open WebUI has no upload that replaces a file; editing it in place is its "
    "way to change one.",
}
UNTESTED = {
    "delete:shared": "Open WebUI lets one file sit in two knowledge bases; the kit can't test "
    "that path on it yet.",
    "sync:source": "Open WebUI can fill a knowledge base from an outside source; the kit can't "
    "test syncing it yet.",
    "access": "Open WebUI can limit a knowledge base to chosen people; the kit can't run this "
    "check on it yet.",
}


@dataclass
class _Doc:
    file_id: str
    filename: str
    folder_id: str


@dataclass
class OpenWebUIAdapter:
    client: OpenWebUI
    model: str
    server_version: str
    standin_log: Path | None = None
    _kb: str | None = None
    _folders: dict[str, str] = field(default_factory=dict)  # place -> folder id
    _docs: dict[str, _Doc] = field(default_factory=dict)  # handle (file id) -> doc
    _chats: dict[str, list[dict[str, str]]] = field(default_factory=dict)

    def capabilities(self) -> Capabilities:
        reads = "; the model is the stand-in, so its input is recorded" if self.standin_log else ""
        return Capabilities(
            name=f"Open WebUI {self.server_version}",
            remove_paths=("file", "folder"),
            change_paths=("edit",),
            people=2,
            per_document_access=True,
            conversations=True,
            sources=True,
            model_input=self.standin_log is not None,
            not_offered=dict(NOT_OFFERED),
            untested=dict(UNTESTED),
            note=f"Asked through Open WebUI's chat interface with the model {self.model}, with "
            f"the run's knowledge base attached{reads}.",
        )

    # -- documents ------------------------------------------------------------------------------

    def _knowledge(self, place: str) -> str:
        if self._kb is None:
            name = place.rsplit("-", 1)[0]  # leakdye-<run>-<nn> -> leakdye-<run>
            self._kb = self.client.create_knowledge(
                name, "Test space for a leak-dye run. Every document in it is invented."
            )
        return self._kb

    def add(self, doc: TestDocument, path: str, place: str) -> str:
        kb = self._knowledge(place)
        if place not in self._folders:
            self._folders[place] = self.client.create_folder(kb, place)
        file_id = self.client.upload(doc.filename, doc.text)
        self.client.add_file(kb, file_id, self._folders[place])
        self._docs[file_id] = _Doc(file_id, doc.filename, self._folders[place])
        return file_id

    def remove(self, handle: str, path: str) -> None:
        doc = self._docs.get(handle)
        if doc is None or self._kb is None:
            raise AdapterError(f"no document {handle} in this run")
        if path == "file":
            self.client.remove_file(self._kb, doc.file_id)
        elif path == "folder":
            self.client.delete_folder(self._kb, doc.folder_id)
        else:
            raise AdapterError(f"the Open WebUI adapter has no {path!r} removal")

    def replace(self, handle: str, doc: TestDocument, path: str) -> str:
        if handle not in self._docs or path != "edit":
            raise AdapterError(f"cannot replace {handle} by {path!r}")
        self.client.update_content(handle, doc.text)
        return handle

    def cleanup(self, run_id: str) -> list[str]:
        """Delete the run's knowledge base and every file the run uploaded. Works from a fresh
        process after a crash, because it finds both by name."""
        name = f"leakdye-{run_id}"
        left: list[str] = []
        for kb in self.client.find_knowledge(name):
            if kb.get("name") == name:
                try:
                    self.client.delete_knowledge(str(kb["id"]))
                except AdapterError as exc:
                    left.append(f"knowledge base {name}: {exc}")
        for f in self.client.files():
            filename = str(f.get("filename") or f.get("meta", {}).get("name") or "")
            if filename.startswith(name + "-"):
                try:
                    self.client.delete_file(str(f["id"]))
                except AdapterError as exc:
                    left.append(f"{filename}: {exc}")
        self._kb = None
        self._folders.clear()
        self._docs.clear()
        return left

    def inventory(self) -> list[str]:
        """Every knowledge base and file the account can see, by id and never by content."""
        kbs = [f"knowledge base {kb['id']}" for kb in self.client.knowledge_bases()]
        return kbs + [f"file {f['id']}" for f in self.client.files()]

    # -- questions ------------------------------------------------------------------------------

    def _log_size(self) -> int:
        return StandinLog(self.standin_log).size() if self.standin_log else 0

    def _context_since(self, offset: int) -> str | None:
        if self.standin_log is None:
            return None
        return StandinLog(self.standin_log).context_since(offset)

    def ask(self, question: str, conversation: str | None) -> Reply:
        if self._kb is None:
            return Reply(error="nothing has been added in this run yet")
        if conversation is None:
            conversation = f"c{len(self._chats) + 1}"
        history = self._chats.setdefault(conversation, [])
        messages = [*history, {"role": "user", "content": question}]
        offset = self._log_size()
        reply = self.client.chat(self.model, messages, self._kb)
        if reply.error is None:
            history.extend([messages[-1], {"role": "assistant", "content": reply.text}])
        context = self._context_since(offset) if reply.error is None else None
        return Reply(
            text=reply.text,
            sources=reply.sources,
            conversation=conversation,
            context=context,
            error=reply.error,
        )

    # -- doctor ---------------------------------------------------------------------------------

    def checkup(self) -> list[tuple[bool | None, str]]:
        """What `leakdye doctor` reports: (ok, line); None for a warning. Reads only."""
        out: list[tuple[bool | None, str]] = [(True, f"Reached Open WebUI {self.server_version}.")]
        try:
            me = self.client.me()
            out.append((True, f"Signed in as {me.get('name', '?')} ({me.get('role', '?')})."))
        except AdapterError as exc:
            out.append((False, f"The token was refused: {exc}"))
            return out
        try:
            models = self.client.models()
            if self.model in models:
                out.append((True, f"The model {self.model} is available."))
            else:
                shown = ", ".join(models[:8]) or "none"
                out.append((False, f"No model called {self.model}. Available: {shown}."))
        except AdapterError as exc:
            out.append((False, f"Could not list models: {exc}"))
        try:
            prefixes = ("leakdye-", "tracer-")  # tracer-: runs from before the rename
            found = [k for p in prefixes for k in self.client.find_knowledge(p)]
            old = [k for k in found if str(k.get("name", "")).startswith(prefixes)]
            if old:
                names = ", ".join(sorted(str(k["name"]) for k in old)[:5])
                out.append((None, f"Test spaces from earlier runs are still there: {names}."))
            else:
                out.append((True, "Knowledge bases can be listed; none left from earlier runs."))
        except AdapterError as exc:
            out.append((False, f"Could not list knowledge bases: {exc}"))
        if self.standin_log is not None:
            if self.standin_log.exists():
                out.append((True, "The stand-in's log is there, so the model's input is recorded."))
            elif self.standin_log.parent.is_dir():
                out.append((True, "The stand-in's log starts with the first question."))
            else:
                out.append((False, f"No folder for the stand-in log: {self.standin_log.parent}"))
        return out


def connect(target: Target) -> OpenWebUIAdapter:
    """The `openwebui` entry point: reach the server and return the adapter."""
    if not target.url:
        raise AdapterError("Open WebUI needs --url, the server's address.")
    if not target.token:
        raise AdapterError(
            "Open WebUI needs a token: set LEAKDYE_TOKEN to an API key of a test account."
        )
    if not target.model:
        raise AdapterError("Open WebUI needs --model, the model to ask (see `leakdye doctor`).")
    try:
        timeout = float(target.options.get("timeout", "120"))
    except ValueError as exc:
        raise AdapterError("timeout must be a number of seconds") from exc
    client = OpenWebUI(target.url, target.token, timeout=timeout)
    try:
        version = client.version()
    except (AdapterError, KeyError, TypeError) as exc:
        raise AdapterError(f"could not reach Open WebUI at {target.url}: {exc}") from exc
    log = Path(target.standin_log) if target.standin_log else None
    return OpenWebUIAdapter(client, target.model, version, log)
