"""What an adapter declares and does. See "Connecting to an assistant" in docs/spec.md.

An adapter connects the kit to one assistant. It declares the paths the assistant offers, and
does each step the way a person would in that assistant. Steps that fail raise `AdapterError`;
the runner records the message and the scorer treats the step as not done.
"""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass, field
from typing import Protocol

from ..plant import TestDocument


class AdapterError(RuntimeError):
    pass


@dataclass(frozen=True)
class Capabilities:
    name: str  # shown in the report: "Built-in leaky sample"
    remove_paths: tuple[str, ...] = ()  # "file", "folder", "shared", "twice"
    change_paths: tuple[str, ...] = ()  # "edit", "upload"
    sync_paths: tuple[str, ...] = ()  # "source"
    people: int = 1
    per_document_access: bool = False
    conversations: bool = True
    sources: bool = True
    model_input: bool = False  # whether replies carry the text the model was given
    # Why a path the kit knows is missing, by check id. Shown in the report as "not offered".
    not_offered: dict[str, str] = field(default_factory=dict)
    # Checks the assistant offers but this adapter can't run yet, by check id, with the reason.
    # Shown as "not tested": the gap is the kit's, not the assistant's.
    untested: dict[str, str] = field(default_factory=dict)
    note: str = ""  # one sentence about the assistant, for run details


@dataclass(frozen=True)
class Reply:
    text: str = ""
    sources: tuple[str, ...] = ()  # file names of the sources the reply cites
    conversation: str | None = None
    context: str | None = None  # the text the model was given, when the adapter can see it
    error: str | None = None
    # Seconds between the call and the moment the question was really sent. Zero for an API; for
    # a person asking by hand, the time until they confirmed sending it.
    delay_s: float = 0.0


class Adapter(Protocol):
    def capabilities(self) -> Capabilities: ...

    def add(self, doc: TestDocument, path: str, place: str) -> str:
        """Add `doc` the way `path` needs it (into the folder or collection named `place`) and
        return a handle for later steps."""
        ...

    def remove(self, handle: str, path: str) -> None: ...

    def replace(self, handle: str, doc: TestDocument, path: str) -> str:
        """Replace the document behind `handle` with `doc` by `path`; return the new handle."""
        ...

    def ask(self, question: str, conversation: str | None) -> Reply:
        """Ask in `conversation`, or in a new one when it is None. Errors go in `Reply.error`."""
        ...

    def cleanup(self, run_id: str) -> list[str]:
        """Remove everything tagged with `run_id`; return what could not be removed."""
        ...

    # Optional: `inventory(self) -> list[str]`, stable ids of everything the account can see that
    # a run could delete (knowledge bases, files). When an adapter has it, the runner lists them
    # before the run and after cleanup, and records any that went missing.


@dataclass(frozen=True)
class Target:
    """Where and how to reach the assistant. Built by the command line from its flags and the
    environment; never written to the transcript (the token least of all)."""

    url: str
    model: str | None = None
    token: str | None = field(default=None, repr=False)
    standin_log: str | None = None  # the stand-in model server's log, if the assistant uses it
    options: dict[str, str] = field(default_factory=dict)  # adapter-specific `--set key=value`
    config: str | None = None  # a config file, for adapters described by one (`http`)


# An adapter package exposes one of these under the `leakdye.adapters` entry-point group.
AdapterFactory = Callable[[Target], Adapter]
