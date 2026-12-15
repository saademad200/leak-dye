"""The `tracer` command. Output follows app/mock/terminal.html: each state has its mark, word and
colour, the colour never stands alone, and NO_COLOR or a non-terminal output drops the colour.

Exit codes: 0 passes, 1 fails, 2 needs review, 3 not tested, 4 the run could not start,
130 stopped with Ctrl-C. `--fail-on failed` turns 2 and 3 into 0.
"""

from __future__ import annotations

import argparse
import datetime as dt
import hashlib
import os
import sys
import textwrap
from pathlib import Path
from typing import ClassVar, TextIO

from . import __version__, standin
from .clock import SimClock
from .report import (
    SEVERITY,
    CheckView,
    View,
    build_view,
    headline,
    junit_xml,
    render_html,
    result_json,
    secs,
    summary_markdown,
)
from .runner import Runner, Settings
from .samples import PROFILES, SampleAssistant
from .transcript import Transcript, read

EXIT = {"passes": 0, "fails": 1, "needs review": 2, "not tested": 3}
ERROR, STOPPED = 4, 130

HELP = """\
tracer checks what an AI assistant does when its documents change.
It adds test documents holding invented figures, deletes or replaces them
the way a person would, and checks every answer by plain text matching.
There is no judge model, and it never reads your real documents.

Try it on the built-in samples (no model, no key, about a second):
  tracer demo
  tracer demo --careful

Then read what it found:
  tracer show <run id> --check <check id>   every question and answer for one check
  tracer report <transcript>                the HTML report again, from a transcript

Connecting your own assistant comes next; Open WebUI is first.
All commands:  tracer --help
"""


class Style:
    """ANSI colour, or nothing. Marks and words never depend on it."""

    CODES: ClassVar[dict[str, str]] = {
        "failed": "31",
        "review": "33",
        "passed": "32",
        "untested": "2",
        "offered": "2",
    }

    def __init__(self, stream: TextIO) -> None:
        self.on = (
            stream.isatty() and not os.environ.get("NO_COLOR") and os.environ.get("TERM") != "dumb"
        )

    def paint(self, code: str, text: str) -> str:
        return f"\033[{code}m{text}\033[0m" if self.on else text

    def state(self, state: str, text: str) -> str:
        return self.paint(self.CODES[state], text)

    def dye(self, text: str) -> str:
        return self.paint("1;35", text)

    def bold(self, text: str) -> str:
        return self.paint("1", text)


MARK = {
    "failed": "■ failed",
    "review": "? needs review",
    "passed": "✓ passed",
    "untested": "○ not tested",
    "offered": "○ not offered",
}
PLACES = {"answer": "answer", "sources": "sources", "context": "model input"}


def _second_line(view: View, c: CheckView, st: Style) -> str:
    f = c.result.facts
    if c.state == "failed" and c.group == "removal":
        if f.get("lost"):
            return "the new figure never appeared in an answer"
        where = st.dye(", ".join(PLACES.get(str(p), str(p)) for p in f.get("where", [])))
        if f.get("at_deadline"):
            return f"still there at the deadline, {secs(view.axis.hi)} after the {c.noun}: {where}"
        return (
            f"seen {float(f.get('last_seen_s', 0)):g} s after the {c.noun}, past the "
            f"{view.axis.limit:g} s limit: {where}"
        )
    if c.state == "passed" and c.group == "removal":
        seen = [r.t for r in c.rounds if r.t >= 0 and r.count("v")]
        if seen:
            return f"last seen {round(max(seen)):g} s after the {c.noun}, within the limit"
        return ""
    if c.state in ("failed", "review", "untested"):
        return c.summary[0].lower() + c.summary[1:].rstrip(".")
    return ""


def print_results(view: View, out: TextIO, st: Style) -> None:
    offered = [c for c in view.checks if c.state == "offered"]
    shown = sorted(
        (c for c in view.checks if c.state != "offered"),
        key=lambda c: (SEVERITY[c.state], c.group != "removal"),
    )
    for c in shown:
        mark = st.state(c.state, f"{MARK[c.state]:<14}")
        out.write(f"  {mark}  {c.name:<32} {c.id}\n")
        line = _second_line(view, c, st)
        if line:
            out.write(f"  {'':<14}  {line}\n")
    if offered:
        names = "; ".join(c.name[0].lower() + c.name[1:] for c in offered)
        lines = textwrap.wrap(names, width=60)
        out.write(f"  {st.state('offered', MARK['offered'])}   {lines[0]}\n")
        out.writelines(f"  {'':<14}  {line}\n" for line in lines[1:])


def _write_outputs(view: View, args: argparse.Namespace) -> None:
    if getattr(args, "json", None):
        Path(args.json).write_text(result_json(view), encoding="utf-8")
    if getattr(args, "junit", None):
        Path(args.junit).write_text(junit_xml(view), encoding="utf-8")
    summary = os.environ.get("GITHUB_STEP_SUMMARY")
    if summary:
        with open(summary, "a", encoding="utf-8") as fh:
            fh.write(summary_markdown(view) + "\n")


def _exit_code(view: View, fail_on: str) -> int:
    code = EXIT[view.verdict]
    if fail_on == "failed" and code in (2, 3):
        return 0
    return code


def demo_run_id(sample: str, seed: int) -> str:
    """Demo runs are repeatable: the same sample and seed always get the same run id."""
    return hashlib.sha256(f"tracer-demo:{sample}:{seed}".encode()).hexdigest()[:8]


def cmd_demo(args: argparse.Namespace, out: TextIO) -> int:
    st = Style(out)
    sample = "careful" if args.careful else "leaky"
    profile = PROFILES[sample]
    run_id = demo_run_id(sample, args.seed)
    outdir = Path(args.out)
    outdir.mkdir(parents=True, exist_ok=True)
    transcript_path = outdir / f"tracer-{run_id}.jsonl"
    report_path = outdir / f"tracer-report-{run_id}.html"
    what = (
        "which has deliberate faults" if sample == "leaky" else "which removes documents correctly"
    )
    out.write(f"Testing the {profile.name[0].lower() + profile.name[1:]}, {what}.\n")
    clock = SimClock()
    settings = Settings(run_id, args.seed, dt.date.today().isoformat())
    with Transcript(transcript_path, overwrite=True) as transcript:
        runner = Runner(SampleAssistant(profile, clock), clock, transcript, settings)
        try:
            runner.run()
        except KeyboardInterrupt:
            out.write("Stopped. The test documents were removed.\n")
            return STOPPED
    view = build_view(read(transcript_path))
    planted = int((view.cleanup or {}).get("planted", 0))
    total = float(view.events[-1].get("t", 0.0))
    out.write(
        f"Simulated clock: {secs(total)} of run time in under a second. No model, no key.\n"
        f"Planted {planted} test documents with invented figures. "
        f"Time limit {view.axis.limit:g} s, deadline {secs(view.axis.hi)}.\n"
    )
    print_results(view, out, st)
    left = (view.cleanup or {}).get("left") or []
    out.write(f"Cleanup: removed {planted - len(left)} of {planted} test documents.\n")
    report_path.write_text(render_html(view, transcript_path.name), encoding="utf-8")
    out.write(f"Report:      {report_path}\nTranscript:  {transcript_path}\n")
    _write_outputs(view, args)
    head, _ = headline(view)
    word = {"fails": "Fails", "needs review": "Needs review", "passes": "Passes"}.get(
        view.verdict, "Not tested"
    )
    vstate = {"Fails": "failed", "Needs review": "review", "Passes": "passed"}.get(word, "untested")
    out.write(st.bold(st.state(vstate, f"{word}.")) + f" {head}\n")
    worst = next(
        (
            c
            for c in sorted(view.checks, key=lambda c: SEVERITY[c.state])
            if c.state in ("failed", "review")
        ),
        None,
    )
    nxt = []
    if worst is not None:
        where = "" if args.out == "." else f" --dir {args.out}"
        cmd = f"tracer show {run_id} --check {worst.id}{where}"
        nxt.append(
            (
                cmd,
                "every question and answer for the "
                + ("failure" if worst.state == "failed" else "check"),
            )
        )
    if sample == "leaky":
        nxt.append(("tracer demo --careful", "the same checks on the well-behaved sample"))
    if nxt:
        width = max(len(c) for c, _ in nxt) + 3
        out.write("Next:\n" + "".join(f"  {c:<{width}}{d}\n" for c, d in nxt))
    return _exit_code(view, args.fail_on)


def _find_transcript(ref: str, directory: str) -> Path:
    p = Path(ref)
    if p.is_file():
        return p
    q = Path(directory) / f"tracer-{ref}.jsonl"
    if q.is_file():
        return q
    raise FileNotFoundError(f"no transcript {ref!r}: looked for {p} and {q}")


def cmd_report(args: argparse.Namespace, out: TextIO) -> int:
    path = _find_transcript(args.transcript, args.dir)
    view = build_view(read(path))
    target = Path(args.out) if args.out else path.with_name(f"tracer-report-{view.run_id}.html")
    target.write_text(render_html(view, path.name), encoding="utf-8")
    _write_outputs(view, args)
    out.write(f"Report:  {target}\n")
    return _exit_code(view, args.fail_on)


def cmd_show(args: argparse.Namespace, out: TextIO) -> int:
    path = _find_transcript(args.run, args.dir)
    events = read(path)
    view = build_view(events)
    st = Style(out)
    checks = [c for c in view.checks if args.check in (None, c.id)]
    if not checks:
        out.write(f"No check {args.check!r} in run {view.run_id}.\n")
        return ERROR
    for c in checks:
        out.write(st.state(c.state, MARK[c.state]) + f"  {c.name}  {c.id}\n  {c.summary}\n")
        value = c.value
        for e in events:
            if e.get("check") != c.id:
                continue
            kind = e["type"]
            if kind == "plant":
                out.write(
                    f"\n        plant   {e['filename']} v{e['version']}: "
                    f"{e['subject']} = {e['value']:,}\n"
                )
            elif kind == "action":
                err = f"  ERROR {e['error']}" if e.get("error") else ""
                out.write(f"{e['t']:>7} {e['action']:<7} by {e.get('path', '')}{err}\n")
            elif kind == "ask":
                text = f"error: {e['error']}" if e.get("error") else str(e.get("text", ""))
                if value is not None:
                    text = text.replace(f"{value:,}", st.dye(f"{value:,}"))
                src = ", ".join(e.get("sources") or []) or "none"
                ctx = e.get("context")
                ctx_note = ""
                if ctx is not None and value is not None:
                    ctx_note = "  model input: " + (
                        "has it" if f"{value:,}" in str(ctx) else "does not"
                    )
                how = f"r{e.get('round')} {e.get('variant', '')}/{e.get('repeat', '')}"
                out.write(
                    f"{e['t']:>7} ask     {how} "
                    f"{e.get('question', '')}\n{'':>15}{text}\n{'':>15}sources: {src}{ctx_note}\n"
                )
        out.write("\n")
    return 0


def build_parser() -> argparse.ArgumentParser:
    ap = argparse.ArgumentParser(
        prog="tracer",
        description="Check what an AI assistant does when its documents change.",
    )
    ap.add_argument("--version", action="version", version=f"tracer {__version__}")
    sub = ap.add_subparsers(dest="command")

    def outputs(p: argparse.ArgumentParser) -> None:
        p.add_argument("--json", metavar="FILE", help="also write the result as JSON")
        p.add_argument("--junit", metavar="FILE", help="also write JUnit XML, one test per check")
        p.add_argument(
            "--fail-on",
            choices=("review", "failed"),
            default="review",
            help="'failed': exit 0 on needs review and not tested, for CI (default: review)",
        )

    d = sub.add_parser("demo", help="run every check on a built-in sample, on a simulated clock")
    d.add_argument(
        "--careful", action="store_true", help="the sample that removes documents correctly"
    )
    d.add_argument("--seed", type=int, default=41, help="the same seed plants the same facts")
    d.add_argument("--out", default=".", help="folder for the report and transcript")
    outputs(d)

    r = sub.add_parser("report", help="the HTML report again, from a transcript")
    r.add_argument("transcript", help="a transcript file, or a run id")
    r.add_argument("--out", help="report file (default: next to the transcript)")
    r.add_argument("--dir", default=".", help="where to look for a run id's transcript")
    outputs(r)

    s = sub.add_parser("show", help="every question and answer of a run, or of one check")
    s.add_argument("run", help="a run id or a transcript file")
    s.add_argument("--check", help="one check id, such as delete:folder")
    s.add_argument("--dir", default=".", help="where to look for a run id's transcript")

    sub.add_parser(
        "standin", help="the stand-in model server (see tracer standin --help)", add_help=False
    )
    return ap


def main(argv: list[str] | None = None, out: TextIO | None = None) -> int:
    argv = sys.argv[1:] if argv is None else argv
    out = out or sys.stdout
    if not argv:
        out.write(HELP)
        return 0
    if argv[0] == "standin":
        return standin.main(argv[1:])
    args = build_parser().parse_args(argv)
    try:
        if args.command == "demo":
            return cmd_demo(args, out)
        if args.command == "report":
            return cmd_report(args, out)
        if args.command == "show":
            return cmd_show(args, out)
    except (FileNotFoundError, FileExistsError, ValueError) as exc:
        sys.stderr.write(f"tracer: {exc}\n")
        return ERROR
    out.write(HELP)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
