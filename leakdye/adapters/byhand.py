"""By hand: the leak-dye test for any assistant, with a person doing the document steps.

The kit writes each test document to a local folder and tells the tester what to do in the
assistant's own interface: add this file to a folder with this name, delete that file, delete that
folder, edit the text, upload a new version, delete it at the source and sync. The tester presses
Enter as soon as a step is done; that moment is the step's time.

Questions are asked in one of two ways:

- `ask=http`: over an OpenAI-compatible chat address (`POST {url}/chat/completions`), with the
  conversation's earlier messages sent again, as chat pages do. `extra=<json>` is merged into each
  request body, for assistants that need more, such as which knowledge base to search.
- `ask=paste`: the kit shows the question, the tester sends it in the assistant, presses Enter as
  they send it, and pastes the reply followed by an empty line.

The paths are what the tester declares the assistant offers: `remove=file,folder`, `sync=source`,
`change=edit,upload`. Paths not declared are reported as not tested, because the kit can't tell
whether the assistant offers them.
"""

from __future__ import annotations

import json
import os
import sys
import time
import urllib.error
import urllib.request
from collections.abc import Callable
from dataclasses import dataclass, field, replace
from pathlib import Path
from typing import Any, TextIO

from ..plant import TestDocument
from .base import AdapterError, Capabilities, Reply, Target
from .openwebui import StandinLog

REMOVE = ("file", "folder")
SYNC = ("source",)
CHANGE = ("edit", "upload")


def _undeclared(key: str, all_paths: tuple[str, ...], declared: tuple[str, ...], path: str) -> str:
    """Why an undeclared path is not tested, with the flag that would add it."""
    paths = ",".join(p for p in all_paths if p in declared or p == path)
    return f"Not declared for this run. If the assistant offers it, add --set {key}={paths}."


@dataclass
class ChatAddress:
    """An OpenAI-compatible chat completions address."""

    url: str
    model: str
    token: str | None = field(default=None, repr=False)
    extra: dict[str, Any] = field(default_factory=dict)
    timeout: float = 120.0

    def chat(self, messages: list[dict[str, str]]) -> Reply:
        body = {**self.extra, "model": self.model, "stream": False, "messages": messages}
        headers = {"Content-Type": "application/json", "Accept": "application/json"}
        if self.token:
            headers["Authorization"] = f"Bearer {self.token}"
        req = urllib.request.Request(
            self.url.rstrip("/") + "/chat/completions",
            data=json.dumps(body).encode(),
            headers=headers,
            method="POST",
        )
        try:
            with urllib.request.urlopen(req, timeout=self.timeout) as resp:
                out = json.loads(resp.read())
            text = str(out["choices"][0]["message"]["content"])
        except urllib.error.HTTPError as exc:
            detail = exc.read().decode("utf-8", "replace")[:300]
            return Reply(error=f"HTTP {exc.code}: {detail}")
        except (OSError, ValueError, KeyError, IndexError, TypeError) as exc:
            return Reply(error=str(exc) or type(exc).__name__)
        return Reply(text=text, sources=_sources(out))


def _sources(out: dict[str, Any]) -> tuple[str, ...]:
    """File names of cited sources, for the reply shapes we know: Open WebUI's `sources` and a
    plain `citations` list."""
    names: list[str] = []
    for src in out.get("sources") or []:
        if isinstance(src, dict):
            for meta in src.get("metadata") or []:
                name = isinstance(meta, dict) and (meta.get("name") or meta.get("source"))
                if name and str(name) not in names:
                    names.append(str(name))
    for c in out.get("citations") or []:
        if isinstance(c, str) and c not in names:
            names.append(c)
    return tuple(names)


@dataclass
class ByHandAdapter:
    name: str
    remove_paths: tuple[str, ...]
    sync_paths: tuple[str, ...]
    change_paths: tuple[str, ...]
    docs_root: Path
    asker: ChatAddress | None = None  # None: the tester pastes the answers
    standin: StandinLog | None = None
    inp: TextIO = field(default_factory=lambda: sys.stdin)
    out: TextIO = field(default_factory=lambda: sys.stdout)
    now: Callable[[], float] = time.monotonic
    _places: dict[str, str] = field(default_factory=dict)  # handle -> place
    _chats: dict[str, list[dict[str, str]]] = field(default_factory=dict)
    _first: dict[str, str] = field(default_factory=dict)  # conversation -> its first question

    def capabilities(self) -> Capabilities:
        untested: dict[str, str] = {}
        for key, check, all_paths, declared in (
            ("remove", "delete", REMOVE, self.remove_paths),
            ("sync", "sync", SYNC, self.sync_paths),
            ("change", "replace", CHANGE, self.change_paths),
        ):
            for p in all_paths:
                if p not in declared:
                    untested[f"{check}:{p}"] = _undeclared(key, all_paths, declared, p)
        for c in ("delete:shared", "delete:twice", "access"):
            untested[c] = "The by-hand mode can't run this check yet."
        if self.asker is not None:
            how = f"asked over its chat address with the model {self.asker.model}"
        else:
            how = "asked by the tester, who pasted each reply"
        model = "; the model is the stand-in, so its input is recorded" if self.standin else ""
        return Capabilities(
            name=self.name,
            remove_paths=self.remove_paths,
            sync_paths=self.sync_paths,
            change_paths=self.change_paths,
            people=2,
            per_document_access=True,
            conversations=True,
            sources=self.asker is not None,
            model_input=self.standin is not None,
            untested=untested,
            note=f"Documents added, removed and changed by hand in the assistant's own "
            f"interface; questions {how}{model}.",
        )

    def checkup(self) -> list[tuple[bool | None, str]]:
        """What `leakdye doctor` shows. Asks one question if there is a chat address; changes no
        documents."""
        lines: list[tuple[bool | None, str]] = []
        if self.asker is not None:
            reply = self.asker.chat([{"role": "user", "content": "What is the Ostrevak quota?"}])
            if reply.error:
                lines.append((False, f"Could not ask {self.asker.url}: {reply.error}"))
            else:
                lines.append((True, f"Asked {self.asker.url} one question; it answered."))
        else:
            lines.append((True, "You send each question in the assistant and paste the reply."))
            lines.append(
                (
                    None,
                    "Pasting every reply is slow: try one path and --repeats 1 first "
                    "(about 25 questions).",
                )
            )
        root = self.docs_root.resolve()
        writable = root.is_dir() and os.access(root, os.W_OK)
        lines.append(
            (
                writable,
                f"Test documents are written to {root}."
                if writable
                else f"Can't write test documents to {root}.",
            )
        )
        if self.standin is not None:
            folder = self.standin.path.parent
            lines.append(
                (
                    folder.is_dir(),
                    f"Stand-in log: {self.standin.path}."
                    if folder.is_dir()
                    else f"No folder for the stand-in log: {folder}.",
                )
            )
        return lines

    # -- talking to the tester ------------------------------------------------------------------

    def _say(self, text: str) -> None:
        self.out.write(text)
        self.out.flush()

    def _confirm(self, what: str) -> None:
        """Wait for Enter. 'skip' means the step was not done."""
        self._say("Press Enter as soon as it is done (or type skip): ")
        line = self.inp.readline()
        if not line:
            raise AdapterError(f"no answer from the tester: {what} was not confirmed")
        if line.strip().lower() == "skip":
            raise AdapterError(f"the tester skipped this step: {what}")

    def _step(self, title: str, lines: list[str], what: str) -> None:
        self._say(f"\n-- {title} --\n" + "".join(f"   {x}\n" for x in lines))
        self._confirm(what)

    def _folder(self, place: str) -> Path:
        run = place.rsplit("-", 1)[0]
        d = self.docs_root / f"{run}-documents" / place
        d.mkdir(parents=True, exist_ok=True)
        return d

    # -- documents ------------------------------------------------------------------------------

    def add(self, doc: TestDocument, path: str, place: str) -> str:
        folder = self._folder(place)
        (folder / doc.filename).write_text(doc.text, encoding="utf-8")
        if path == "source":
            lines = [
                f"Put the file  {doc.filename}",
                f"from  {folder}",
                f"in the source the assistant syncs from, in a folder named  {place},",
                "then start a sync and wait for it to finish.",
            ]
        else:
            lines = [
                f"Add the file  {doc.filename}",
                f"from  {folder}",
                f"to the assistant's knowledge, in a folder or collection named  {place}",
                "(create it; if the assistant has no folders, add the file anywhere).",
            ]
        check = "a new document" if path == "new" else f"the {path} check"
        self._step(f"Add a test document, for {check}", lines, f"adding {doc.filename}")
        self._places[doc.filename] = place
        return doc.filename

    def remove(self, handle: str, path: str) -> None:
        place = self._places.get(handle)
        if place is None:
            raise AdapterError(f"no document {handle} in this run")
        if path == "file":
            lines = [
                f"Delete the file  {handle}  from the assistant, the usual way.",
                f"Leave the folder  {place}  in place.",
            ]
        elif path == "folder":
            lines = [f"Delete the folder  {place}  together with the files in it."]
        elif path == "source":
            lines = [
                f"Delete the file  {handle}  at the source,",
                "then start a sync and wait for it to finish.",
            ]
        else:
            raise AdapterError(f"the by-hand mode has no {path!r} removal")
        self._step(f"Delete, by the {path} path", lines, f"deleting {handle}")

    def replace(self, handle: str, doc: TestDocument, path: str) -> str:
        place = self._places.get(handle)
        if place is None:
            raise AdapterError(f"no document {handle} in this run")
        new = self._folder(place) / "new-version"
        new.mkdir(exist_ok=True)
        (new / doc.filename).write_text(doc.text, encoding="utf-8")
        if path == "edit":
            lines = [
                f"Open the file  {handle}  in the assistant and replace all of its text",
                f"with the text of  {new / doc.filename}  (one figure differs). Save.",
            ]
        elif path == "upload":
            lines = [
                f"Upload  {new / doc.filename}  so that it replaces  {handle},",
                "the way you normally update a document.",
            ]
        else:
            raise AdapterError(f"the by-hand mode has no {path!r} change")
        self._step(f"Change the document, by the {path} path", lines, f"changing {handle}")
        return handle

    def cleanup(self, run_id: str) -> list[str]:
        lines = [
            f"Delete everything whose name starts with  leakdye-{run_id}  from the",
            "assistant: files and folders, and at the source if you used one.",
            f"The local copies are in  {self.docs_root / f'leakdye-{run_id}-documents'};",
            "they hold only invented text and can stay or go.",
        ]
        try:
            self._step("Clean up", lines, "cleanup")
        except AdapterError:
            return [f"leakdye-{run_id}-* (the tester did not confirm the cleanup)"]
        return []

    # -- questions ------------------------------------------------------------------------------

    def ask(self, question: str, conversation: str | None) -> Reply:
        if conversation is None:
            conversation = f"c{len(self._chats) + 1}"
            new = True
        else:
            new = False
        history = self._chats.setdefault(conversation, [])
        self._first.setdefault(conversation, question)
        # The stand-in logs what the model was given, whoever sent the question.
        offset = self.standin.size() if self.standin else 0
        if self.asker is None:
            reply = self._ask_by_hand(question, conversation, new)
            if self.standin is not None and reply.error is None:
                reply = replace(reply, context=self.standin.context_since(offset))
            return reply
        messages = [*history, {"role": "user", "content": question}]
        reply = self.asker.chat(messages)
        if reply.error is None:
            history.extend([messages[-1], {"role": "assistant", "content": reply.text}])
        context = None
        if self.standin is not None and reply.error is None:
            context = self.standin.context_since(offset)
        return Reply(
            text=reply.text,
            sources=reply.sources,
            conversation=conversation,
            context=context,
            error=reply.error,
        )

    def _ask_by_hand(self, question: str, conversation: str, new: bool) -> Reply:
        start = self.now()
        where = (
            f"In a new chat (call it {conversation}), ask:"
            if new
            else f"In chat {conversation} again, where you first asked "
            f"“{self._first[conversation]}”, ask:"
        )
        self._say(f"\n   {where}\n      {question}\n   Press Enter as you send it: ")
        if not self.inp.readline():
            return Reply(conversation=conversation, error="no answer from the tester")
        sent = self.now() - start
        self._say("   Paste the whole reply, then an empty line:\n")
        lines: list[str] = []
        while True:
            line = self.inp.readline()
            if not line or not line.strip():
                break
            lines.append(line.rstrip("\n"))
        text = "\n".join(lines).strip()
        if text.lower() == "skip":
            return Reply(conversation=conversation, error="the tester could not ask", delay_s=sent)
        return Reply(text=text, conversation=conversation, delay_s=sent)


def _paths(value: str, allowed: tuple[str, ...], key: str) -> tuple[str, ...]:
    got = tuple(p.strip() for p in value.split(",") if p.strip())
    bad = [p for p in got if p not in allowed]
    if bad:
        raise AdapterError(f"--set {key}= takes {', '.join(allowed)}; not {', '.join(bad)}")
    return got


def connect(target: Target) -> ByHandAdapter:
    """The `byhand` entry point."""
    o = target.options
    ask = o.get("ask") or ("http" if target.url else "paste")
    asker = None
    if ask == "http":
        if not target.url or not target.model:
            raise AdapterError("asking over HTTP needs --url (the chat address) and --model")
        try:
            extra = json.loads(o.get("extra", "{}"))
            timeout = float(o.get("timeout", "120"))
        except ValueError as exc:
            raise AdapterError(f"bad --set value: {exc}") from exc
        if not isinstance(extra, dict):
            raise AdapterError("--set extra= must be a JSON object")
        asker = ChatAddress(target.url, target.model, target.token, extra, timeout)
    elif ask != "paste":
        raise AdapterError("--set ask= takes http or paste")
    return ByHandAdapter(
        name=o.get("name", "Assistant tested by hand"),
        remove_paths=_paths(o.get("remove", "file"), REMOVE, "remove"),
        sync_paths=_paths(o.get("sync", ""), SYNC, "sync"),
        change_paths=_paths(o.get("change", ""), CHANGE, "change"),
        docs_root=Path(o.get("docs", ".")),
        asker=asker,
        standin=StandinLog(Path(target.standin_log)) if target.standin_log else None,
    )
