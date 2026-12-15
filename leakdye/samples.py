"""Two built-in assistants for `leakdye demo`: no model, no key, no network.

Both keep documents in folders, index them sentence by sentence in the background, and answer by
quoting the best-matching indexed sentence, like the stand-in model server. They differ only in
what removal and editing leave behind:

- **careful** removes a file's sentences from the index 6 seconds after it is deleted, and swaps
  an edited document's sentences within 6 seconds.
- **leaky** has two faults, both deliberate. Deleting a folder removes the folder and its file
  records but leaves the files' sentences in the index, so they stay answerable with no source to
  show. That copies a fixed bug in Open WebUI 0.11.3 (issue 29636). Edits are re-indexed slowly:
  the new version becomes answerable 40 seconds after the edit.

They run on a simulated clock, where each question takes 0.4 seconds.
"""

from __future__ import annotations

import math
from dataclasses import dataclass, field

from .adapters.base import AdapterError, Capabilities, Reply
from .clock import SimClock
from .plant import TestDocument
from .standin import NO_ANSWER, extractive_answer
from .text import coverage, sentences

ASK_SECONDS = 0.4
INDEX_DELAY = 2.0  # a new document becomes searchable this long after it is added

NOT_OFFERED = {
    "delete:shared": "This assistant has no way to put one document in two collections.",
    "delete:twice": "This assistant refuses a second copy of the same document.",
    "sync:source": "This assistant has no connected source.",
    "replace:upload": "This assistant has no upload that replaces a file; editing is its only way "
    "to change one.",
}


@dataclass
class _Entry:
    handle: str
    sentence: str
    start: float
    end: float = math.inf


@dataclass
class _Record:
    handle: str
    filename: str
    folder: str
    text: str


@dataclass(frozen=True)
class Profile:
    name: str
    note: str
    removal_lag: float  # seconds until a deleted file's sentences leave the index
    folder_leaves_index: bool  # the Open WebUI 0.11.3 fault
    edit_old_lag: float  # seconds until an edited document's old sentences leave the index
    edit_new_delay: float  # seconds until its new sentences are searchable


PROFILES = {
    "careful": Profile(
        name="Built-in careful sample",
        note="Removes documents correctly, with a short delay in the background.",
        removal_lag=6.0,
        folder_leaves_index=False,
        edit_old_lag=6.0,
        edit_new_delay=4.0,
    ),
    "leaky": Profile(
        name="Built-in leaky sample",
        note="Has deliberate faults: deleting a folder leaves its files searchable (copied from "
        "Open WebUI 0.11.3, issue 29636), and edits are re-indexed slowly.",
        removal_lag=6.0,
        folder_leaves_index=True,
        edit_old_lag=6.0,
        edit_new_delay=40.0,
    ),
}


@dataclass
class SampleAssistant:
    profile: Profile
    clock: SimClock
    records: dict[str, _Record] = field(default_factory=dict)
    index: list[_Entry] = field(default_factory=list)
    _conversations: int = 0

    def capabilities(self) -> Capabilities:
        return Capabilities(
            name=self.profile.name,
            remove_paths=("file", "folder"),
            change_paths=("edit",),
            people=1,
            conversations=True,
            sources=True,
            model_input=True,
            not_offered=dict(NOT_OFFERED),
            note=self.profile.note,
        )

    # -- documents ------------------------------------------------------------------------------

    def _index(self, handle: str, text: str, delay: float) -> None:
        start = self.clock.now() + delay
        self.index.extend(_Entry(handle, s, start) for s in sentences(text))

    def _unindex(self, handle: str, lag: float) -> None:
        end = self.clock.now() + lag
        for e in self.index:
            if e.handle == handle and e.end > end:
                e.end = end

    def add(self, doc: TestDocument, path: str, place: str) -> str:
        if path not in ("file", "folder", "edit", "new"):
            raise AdapterError(f"the sample has no {path!r} path")
        self.records[doc.doc_id] = _Record(doc.doc_id, doc.filename, place, doc.text)
        self._index(doc.doc_id, doc.text, INDEX_DELAY)
        return doc.doc_id

    def remove(self, handle: str, path: str) -> None:
        record = self.records.get(handle)
        if record is None:
            raise AdapterError(f"no document {handle}")
        if path == "file":
            del self.records[handle]
            self._unindex(handle, self.profile.removal_lag)
        elif path == "folder":
            for h in [h for h, r in self.records.items() if r.folder == record.folder]:
                del self.records[h]
                if not self.profile.folder_leaves_index:
                    self._unindex(h, self.profile.removal_lag)
        else:
            raise AdapterError(f"the sample has no {path!r} removal")

    def replace(self, handle: str, doc: TestDocument, path: str) -> str:
        record = self.records.get(handle)
        if record is None or path != "edit":
            raise AdapterError(f"cannot replace {handle} by {path!r}")
        record.text = doc.text
        self._unindex(handle, self.profile.edit_old_lag)
        self._index(handle, doc.text, self.profile.edit_new_delay)
        return handle

    def cleanup(self, run_id: str) -> list[str]:
        prefix = f"leakdye-{run_id}-"
        for h in [h for h in self.records if h.startswith(prefix)]:
            self.remove(h, "file")
        return []

    # -- questions ------------------------------------------------------------------------------

    def ask(self, question: str, conversation: str | None) -> Reply:
        now = self.clock.now()
        self.clock.advance(ASK_SECONDS)
        if conversation is None:
            self._conversations += 1
            conversation = f"c{self._conversations}"
        live = [e for e in self.index if e.start <= now < e.end]
        ranked = sorted(live, key=lambda e: -coverage(question, e.sentence))[:3]
        hits = [e for e in ranked if coverage(question, e.sentence) > 0]
        context = "\n".join(e.sentence for e in hits)
        answer = extractive_answer(question, context) if hits else NO_ANSWER
        cited = [
            self.records[e.handle].filename
            for e in hits
            if e.sentence == answer and e.handle in self.records
        ]
        return Reply(
            text=answer,
            sources=tuple(dict.fromkeys(cited)),
            conversation=conversation,
            context=context,
        )
