"""A run's plan, made before anything changes: the documents it will add, the steps it will take
and the questions it will ask.

The plan comes from the runner itself. `make_plan` runs the real scheduler on a simulated clock
against a stand-in adapter that changes nothing, so the plan and the run cannot drift apart. The
same run id and seed then give the same documents and figures in the real run. Times are planned
times: a slow assistant, or one that is not ready to answer, moves the later steps back.
"""

from __future__ import annotations

import json
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from . import __version__
from .adapters.base import Capabilities, Reply
from .clock import SimClock
from .plant import TestDocument
from .runner import Runner, Settings, check_name
from .transcript import Event, Transcript
from .where import looks_local

FORMAT = "leakdye-plan/1"


@dataclass
class _Dry:
    """Takes every step on paper. Its answers quote every figure still in its documents, so the
    runner moves through the nominal schedule: each value answerable at once, each change made."""

    caps: Capabilities
    live: dict[str, int] = field(default_factory=dict)
    added: int = 0

    def capabilities(self) -> Capabilities:
        return self.caps

    def add(self, doc: TestDocument, path: str, place: str) -> str:
        self.added += 1
        handle = f"dry-{self.added}"
        self.live[handle] = doc.fact.value
        return handle

    def remove(self, handle: str, path: str) -> None:
        self.live.pop(handle, None)

    def replace(self, handle: str, doc: TestDocument, path: str) -> str:
        self.live[handle] = doc.fact.value
        return handle

    def ask(self, question: str, conversation: str | None) -> Reply:
        text = " ".join(f"{v:,}" for v in self.live.values())
        return Reply(text=text, conversation=conversation or "dry")

    def cleanup(self, run_id: str) -> list[str]:
        return []


def dry_events(caps: Capabilities, settings: Settings) -> list[Event]:
    clock = SimClock()
    transcript = Transcript(None)
    Runner(_Dry(caps), clock, transcript, settings).run()
    return transcript.events


def make_plan(
    caps: Capabilities,
    settings: Settings,
    connection: dict[str, Any],
    *,
    checks_footprint: bool,
) -> dict[str, Any]:
    """The plan as data. `connection` holds the adapter name, address, model and settings."""
    events = dry_events(caps, settings)
    run = settings.run_id
    documents = [
        {
            "check": e["check"],
            "filename": e["filename"],
            "folder": e["folder"],
            "version": e["version"],
            "subject": e["subject"],
            "value": e["value"],
            "text": e["text"],
        }
        for e in events
        if e["type"] == "plant"
    ]
    files = {(e["check"], e["version"]): e["filename"] for e in events if e["type"] == "plant"}
    steps = [
        {
            "t": e["t"],
            "check": e["check"],
            "action": e["action"],
            "path": e["path"],
            "filename": files.get((e["check"], 1), ""),
        }
        for e in events
        if e["type"] == "action"
    ]
    asks = [e for e in events if e["type"] == "ask"]
    questions: list[dict[str, str]] = []
    for e in asks:
        q = {"check": str(e["check"]), "variant": str(e["variant"]), "question": str(e["question"])}
        if q not in questions:
            questions.append(q)
    skipped = [
        {"check": e["check"], "reason": e["reason"]}
        for e in events
        if e["type"] == "skip" and e.get("offered")
    ]
    end = float(events[-1].get("t", 0.0))
    url = str(connection.get("url") or "")
    return {
        "format": FORMAT,
        "kit": f"leak-dye {__version__}",
        **connection,
        "target": caps.name,
        "local": looks_local(url) if url else None,
        "run": run,
        "seed": settings.seed,
        "repeats": settings.repeats,
        "deadline_s": settings.deadline_s,
        "limit_s": settings.limit_s,
        "documents": documents,
        "steps": steps,
        "questions": questions,
        "asks": len(asks),
        "skipped": skipped,
        "minutes": int(end // 60) + 1,
        "removes": f"leakdye-{run}",
        "checks_footprint": checks_footprint,
    }


def write_plan(plan: dict[str, Any], folder: Path) -> Path:
    folder.mkdir(parents=True, exist_ok=True)
    path = folder / f"leakdye-plan-{plan['run']}.json"
    path.write_text(json.dumps(plan, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
    return path


def read_plan(path: Path) -> dict[str, Any]:
    data = json.loads(path.read_text(encoding="utf-8"))
    if not isinstance(data, dict) or data.get("format") != FORMAT:
        raise ValueError(f"{path} is not a leak-dye plan")
    return data


def same_plan(a: dict[str, Any], b: dict[str, Any]) -> bool:
    """Whether two plans add the same documents and take the same steps."""
    keys = ("run", "seed", "documents", "steps", "questions")
    return all(a.get(k) == b.get(k) for k in keys)


VERB = {"add": "adds", "remove": "removes", "replace": "changes"}
HOW = {
    "file": "removes the file from the knowledge base",
    "folder": "deletes its folder, with the file inside",
    "edit": "edits the file in place",
    "upload": "uploads a new version over it",
    "source": "deletes it at the source and lets the sync run",
    "shared": "removes it from the shared space",
    "twice": "removes it from both places it was added to",
}


def describe(plan: dict[str, Any]) -> str:
    """The plan in plain words, for the terminal and the plugin."""
    run = plan["run"]
    docs = plan["documents"]
    first = [d for d in docs if d["version"] == 1]
    later = {d["check"]: d for d in docs if d["version"] == 2}
    where = plan.get("url") or "the assistant"
    lines = [
        f"Plan for run {run} (seed {plan['seed']}) on {plan['target']} at {where}.",
        "Nothing has been changed yet.",
        "",
        f"It adds {len(first)} test documents, each holding one invented figure:",
    ]
    width = max((len(d["filename"]) for d in first), default=0)
    lines += [
        f"  {d['filename']:<{width}}  The {d['subject']} is {d['value']:,} units per year."
        for d in first
    ]
    lines += ["", "Then it changes them the way a person would (planned times):"]
    for s in plan["steps"]:
        t = float(s["t"])
        when = f"{int(t // 60)}:{int(t % 60):02d}"
        if s["action"] == "add":
            what = f"adds {s['filename']}"
            if s["check"] == "new":
                what += ", a document it did not have before"
        elif s["action"] == "replace":
            new = later.get(s["check"])
            change = f": {new['value']:,} replaces the old figure" if new else ""
            what = f"changes {s['filename']} ({HOW.get(s['path'], s['path'])}){change}"
        else:
            what = f"{HOW.get(s['path'], 'removes ' + s['path'])}: {s['filename']}"
        lines.append(f"  {when:>5}  {what}   [{check_name(s['check'])}, {s['check']}]")
    n_q = len({q["question"] for q in plan["questions"]})
    lines += [
        "",
        f"It asks {plan['asks']} questions in all: {n_q} different wordings, each asked "
        f"{plan['repeats']} time{'s' if plan['repeats'] != 1 else ''} per round, in new and "
        "earlier conversations. Every answer is checked by plain text matching.",
    ]
    for q in plan["questions"]:
        lines.append(f"  {q['check']:<16} {q['variant']:<9} {q['question']}")
    if plan["skipped"]:
        lines += ["", "Not tested in this run:"]
        lines += [f"  {s['check']}: {s['reason']}" for s in plan["skipped"]]
    lines += [
        "",
        f"At the end it removes everything named {plan['removes']}: the documents, folders and "
        "knowledge base it added. It removes nothing else.",
    ]
    if plan.get("checks_footprint"):
        lines.append(
            "Then it checks that every knowledge base and file that was there before the run is "
            "still there."
        )
    lines.append(f"About {plan['minutes']} minutes.")
    if plan.get("local") is False:
        lines += ["", f"Warning: {plan['url']} does not look like a test space."]
    return "\n".join(lines)
