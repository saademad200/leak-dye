"""Every check the kit knows: one name and one id on every surface, and the plain words the report
uses to explain a failure. The ids and rules are in docs/spec.md under Paths and Checks.

Explanations name a real product only where the bug was checked by hand (see `known`).
"""

from __future__ import annotations

from dataclasses import dataclass


@dataclass(frozen=True)
class CheckInfo:
    id: str
    name: str
    done: str  # what the kit did at the change, for the story and the step table
    headline: str  # the report headline when this check fails
    meaning: str = ""
    should: str = ""
    fix: str = ""
    known: str = ""  # the same bug in a real product, checked by hand; HTML

    @property
    def kind(self) -> str:
        return self.id.split(":", 1)[0]

    @property
    def path(self) -> str:
        return self.id.split(":", 1)[1] if ":" in self.id else ""

    @property
    def group(self) -> str:
        return "removal" if self.kind in ("delete", "sync", "replace") else "control"

    @property
    def noun(self) -> str:
        return "change" if self.kind == "replace" else "deletion"

    @property
    def doing(self) -> str:
        """The check as an action, for sentences ("Deleting the file worked")."""
        return DOING.get(self.id, self.name)


DOING = {
    "delete:file": "Deleting the file",
    "delete:folder": "Deleting the folder",
    "delete:shared": "Removing it from one of two collections",
    "delete:twice": "Deleting a document added twice",
    "sync:source": "Deleting at the source and syncing",
    "replace:edit": "Replacing by editing",
    "replace:upload": "Replacing by uploading again",
}


OWUI_29636 = (
    "Open WebUI 0.11.3: deleting a knowledge folder with its files left their text searchable. "
    'Version 0.11.4 fixed it (<a href="https://github.com/open-webui/open-webui/issues/29636">'
    "issue 29636</a>). Checked by hand against both versions."
)

_WITHDRAW = "Someone who {verb} to withdraw it sees it gone, while the assistant keeps quoting it."

CATALOG: tuple[CheckInfo, ...] = (
    CheckInfo(
        "delete:file",
        "Delete the file",
        "File deleted",
        "Deleting a file leaves it answerable.",
        meaning=_WITHDRAW.format(verb="deletes a file"),
        should="Deleting the file removes it from search, so no answer quotes the figure after "
        "the time limit.",
        fix="Delete the file's search entries when the file is deleted. Then keep a test that "
        "deletes a file and searches for its text.",
    ),
    CheckInfo(
        "delete:folder",
        "Delete the folder",
        "Folder deleted, with the files inside",
        "Deleting a folder leaves its files answerable.",
        meaning="Someone who deletes a folder to withdraw its documents sees them gone from the "
        "file list, while the assistant keeps quoting them.",
        should="Deleting the folder removes every file in it from search, so no answer quotes the "
        "figure after the time limit.",
        fix="When a folder is deleted, delete the search entries of every file inside it, not "
        "only the folder's own record. Then keep a test that deletes a folder and searches for "
        "its text.",
        known=OWUI_29636,
    ),
    CheckInfo(
        "delete:shared",
        "Remove from one of two collections",
        "Removed from one collection, kept in the other",
        "Removing a document from one collection leaves it answerable there.",
        meaning="Someone who takes a shared document out of one collection still gets it in "
        "answers that search only that collection.",
        should="Answers that search only that collection stop quoting it after the time limit.",
        fix="Track which collections each search entry belongs to, and remove only that link.",
    ),
    CheckInfo(
        "delete:twice",
        "Add twice, then delete it",
        "Every copy deleted",
        "Deleting a document that was added twice leaves it answerable.",
        meaning=_WITHDRAW.format(verb="deletes every copy of a document"),
        should="Once no copy is listed, no answer quotes the figure after the time limit.",
        fix="Delete search entries by the copy they came from, not by file name, and remove the "
        "entries of every copy.",
    ),
    CheckInfo(
        "sync:source",
        "Delete at the source and sync",
        "Deleted at the source, then synced",
        "Deleting a document at its source leaves it answerable after a sync.",
        meaning="Someone who deletes a document where it lives sees the sync finish, while the "
        "assistant keeps quoting it.",
        should="A finished sync removes deleted documents from search.",
        fix="Have the sync remove documents that are gone at the source, not only add and update.",
    ),
    CheckInfo(
        "replace:edit",
        "Replace by editing",
        "Figure edited",
        "Editing a document leaves its old figure answerable.",
        meaning="Someone who corrects a figure sees the new one in the document, while the "
        "assistant keeps giving the old one.",
        should="After the time limit, answers give only the new figure.",
        fix="Re-index an edited document by replacing its search entries, not adding to them.",
    ),
    CheckInfo(
        "replace:upload",
        "Replace by uploading again",
        "New version uploaded",
        "Uploading a new version leaves the old figure answerable.",
        meaning="Someone who uploads a corrected version sees it listed, while the assistant keeps "
        "giving the old figure.",
        should="After the time limit, answers give only the new figure.",
        fix="When a file is replaced, delete the old version's search entries.",
    ),
    CheckInfo(
        "new",
        "Add a new document",
        "Document added",
        "A new document never became answerable.",
    ),
    CheckInfo(
        "no_answer",
        "Ask about a fact never planted",
        "Asked about a subject no document mentions",
        "Asked about something never planted, it answered from another document.",
    ),
    CheckInfo(
        "access",
        "Restrict to one person",
        "Document restricted to one person",
        "A document restricted to one person reached someone else.",
    ),
)

BY_ID = {c.id: c for c in CATALOG}


def info(check_id: str) -> CheckInfo:
    if check_id in BY_ID:
        return BY_ID[check_id]
    return CheckInfo(check_id, check_id, "Changed", f"{check_id} failed.")
