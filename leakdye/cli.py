"""The `leakdye` command. Output follows app/mock/terminal.html: each state has its mark, word and
colour, the colour never stands alone, and NO_COLOR or a non-terminal output drops the colour.

Exit codes: 0 passes, 1 fails, 2 needs review, 3 not tested, 4 the run could not start,
130 stopped with Ctrl-C. `--fail-on failed` turns 2 and 3 into 0.
"""

from __future__ import annotations

import argparse
import datetime as dt
import hashlib
import os
import secrets
import shlex
import sys
import textwrap
from pathlib import Path
from typing import Any, ClassVar, TextIO, cast

from . import __version__, standin
from .adapters import available
from .adapters import load as load_adapter
from .adapters.base import Adapter, AdapterError, Capabilities, Target
from .adapters.httpconfig import load as load_config
from .adapters.httpconfig import secret_values
from .clock import RealClock, SimClock
from .compare import CHANGE, render_compare
from .compare import headline as compare_headline
from .compare import labels as compare_labels
from .compare import pairs as compare_pairs
from .compare import worse as compare_worse
from .plan import describe, make_plan, read_plan, same_plan, write_plan
from .report import (
    EXIT,
    LABEL,
    SEVERITY,
    CheckView,
    View,
    build_view,
    clock,
    footprint_sentence,
    headline,
    junit_xml,
    render_html,
    result_json,
    secs,
    step_summary,
)
from .runner import Runner, Settings
from .samples import PROFILES, SampleAssistant
from .transcript import Transcript, read, scrub
from .where import warning as address_warning

ERROR, STOPPED = 4, 130
TOKEN_VAR = "LEAKDYE_TOKEN"

HELP = """\
leakdye checks what an AI assistant does when its documents change.
It adds test documents holding invented figures, deletes or replaces them
the way a person would, and checks every answer by plain text matching.
There is no judge model, and it never reads your real documents.

Try it on the built-in samples (no model, no key, about a second):
  leakdye demo
  leakdye demo --careful

Then read what it found:
  leakdye show <run id> --check <check id>   every question and answer for one check
  leakdye report <transcript>                the HTML report again, from a transcript

On your own assistant (Open WebUI first), with a token in $LEAKDYE_TOKEN:
  leakdye doctor openwebui --url <address> --model <model>   check the setup; changes nothing
  leakdye plan openwebui --url <address> --model <model>     what a run would do; changes nothing
  leakdye run --plan <plan file>                             carry out that plan, about 5 minutes
  leakdye compare <run id> <run id>                          two runs side by side

Any other assistant with an HTTP API, described in a config file:
  leakdye doctor http --config <file>      check the config and the connection
  leakdye plan http --config <file>        then run --plan, as above

All commands:  leakdye --help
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
    history = f.get("history")
    note = ""
    if history and c.state in ("passed", "review"):
        n = int(history["answers"])
        lead = "repeated" if history.get("confirmed") else "probably repeated"
        note = (
            f"{lead} from this chat's own history, not retrieved: {n} "
            f"{'answer' if n == 1 else 'answers'} in the chat used before the {c.noun}"
        )
    if c.state == "passed" and c.group == "removal":
        seen = [r.t for r in c.rounds if r.t >= 0 and r.count("v")]
        line = (
            f"last seen {round(max(seen)):g} s after the {c.noun}, within the limit" if seen else ""
        )
        return "\n".join(x for x in (line, note) if x)
    if c.state == "review" and note and history:
        reason = c.summary.replace(str(history["sentence"]), "").strip()
        return f"{_lower_first(reason).rstrip('.')}\n{note}"
    if c.state in ("failed", "review", "untested"):
        return _lower_first(c.summary).rstrip(".")
    return ""


def _lower_first(text: str) -> str:
    """Lowercase the first letter, unless the sentence starts with a name ("Open WebUI ...")."""
    words = text.split(maxsplit=2)
    if len(words) > 1 and words[1][:1].isupper():
        return text
    return text[:1].lower() + text[1:]


def print_results(view: View, out: TextIO, st: Style) -> None:
    offered = [c for c in view.checks if c.state == "offered"]
    shown = sorted(
        (c for c in view.checks if c.state != "offered"),
        key=lambda c: (SEVERITY[c.state], c.group != "removal"),
    )
    width = max([32, *(len(c.name) for c in shown)])
    for c in shown:
        mark = st.state(c.state, f"{MARK[c.state]:<14}")
        out.write(f"  {mark}  {c.name:<{width}} {c.id}\n")
        for line in _second_line(view, c, st).splitlines():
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
            fh.write(step_summary(view) + "\n")


def _exit_code(view: View, fail_on: str) -> int:
    code = EXIT[view.verdict]
    if fail_on == "failed" and code in (2, 3):
        return 0
    return code


def demo_run_id(sample: str, seed: int) -> str:
    """Demo runs are repeatable: the same sample and seed always get the same run id."""
    return hashlib.sha256(f"leakdye-demo:{sample}:{seed}".encode()).hexdigest()[:8]


def _finish(
    view: View,
    paths: tuple[Path, Path],
    args: argparse.Namespace,
    out: TextIO,
    first_line: str,
    more_next: list[tuple[str, str]],
) -> int:
    """Everything after a run: results, cleanup, files, verdict and what to do next."""
    st = Style(out)
    transcript_path, report_path = paths
    planted = int((view.cleanup or {}).get("planted", 0))
    out.write(
        first_line + f"Planted {planted} test documents with invented figures. "
        f"Time limit {view.axis.limit:g} s, deadline {secs(view.axis.hi)}.\n"
    )
    print_results(view, out, st)
    left = [str(x) for x in (view.cleanup or {}).get("left") or []]
    cleanup_error = (view.cleanup or {}).get("error")
    if cleanup_error:
        out.write(f"Cleanup failed: {cleanup_error}\n")
    else:
        out.write(f"Cleanup: removed {planted - len(left)} of {planted} test documents.\n")
        out.writelines(f"  not removed: {x}\n" for x in left)
    other = footprint_sentence(view.cleanup)
    if other is not None:
        missing = (view.cleanup or {}).get("missing") or (view.cleanup or {}).get("footprint_error")
        out.write(("Warning: " if missing else "Everything else: ") + other + "\n")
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
        what = "failure" if worst.state == "failed" else "check"
        nxt.append(
            (
                f"leakdye show {view.run_id} --check {worst.id}{where}",
                f"every question and answer for the {what}",
            )
        )
    nxt += more_next
    if nxt:
        width = max(len(c) for c, _ in nxt) + 3
        out.write("Next:\n" + "".join(f"  {c:<{width}}{d}\n" for c, d in nxt))
    return _exit_code(view, args.fail_on)


def _paths(outdir: str, run_id: str) -> tuple[Path, Path]:
    d = Path(outdir)
    d.mkdir(parents=True, exist_ok=True)
    return d / f"leakdye-{run_id}.jsonl", d / f"leakdye-report-{run_id}.html"


def cmd_demo(args: argparse.Namespace, out: TextIO) -> int:
    sample = "careful" if args.careful else "leaky"
    profile = PROFILES[sample]
    run_id = demo_run_id(sample, args.seed)
    transcript_path, report_path = _paths(args.out, run_id)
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
    total = float(view.events[-1].get("t", 0.0))
    first = f"Simulated clock: {secs(total)} of run time in under a second. No model, no key.\n"
    more = []
    if sample == "leaky":
        more.append(("leakdye demo --careful", "the same checks on the well-behaved sample"))
    return _finish(view, (transcript_path, report_path), args, out, first, more)


# -- real assistants ------------------------------------------------------------------------------


def _target(args: argparse.Namespace) -> Target:
    options: dict[str, str] = {}
    for kv in args.set or []:
        key, sep, value = kv.partition("=")
        if not sep or not key.strip():
            raise ValueError(f"--set wants key=value, not {kv!r}")
        options[key.strip()] = value.strip()
    return Target(
        url=args.url or "",
        model=args.model,
        token=os.environ.get(TOKEN_VAR) or None,
        standin_log=args.standin_log,
        options=options,
        config=args.config,
    )


def _connect(args: argparse.Namespace) -> Adapter:
    return load_adapter(args.adapter)(_target(args))


def _about(caps: Capabilities, out: TextIO) -> None:
    run = [f"delete:{p}" for p in caps.remove_paths] + [f"sync:{p}" for p in caps.sync_paths]
    run += [f"replace:{p}" for p in caps.change_paths]
    out.write(f"Paths it can test: {', '.join(run) or 'none'}.\n")
    if caps.untested:
        out.write(f"Not tested: {', '.join(sorted(caps.untested))}.\n")
    if caps.not_offered:
        out.write(f"Not offered: {', '.join(sorted(caps.not_offered))}.\n")


def _connection(args: argparse.Namespace) -> dict[str, Any]:
    """Where a plan points: everything needed to reach the assistant except the token."""
    found: dict[str, Any] = {
        "adapter": args.adapter,
        "url": args.url,
        "model": args.model,
        "standin_log": args.standin_log,
        "set": list(args.set or []),
    }
    if args.config:
        found["config"] = args.config
        found["config_sha256"] = load_config(args.config).sha256
    return found


def _settings(args: argparse.Namespace, run_id: str, seed: int, confirmed: str = "") -> Settings:
    repeats = 3 if args.repeats is None else args.repeats
    deadline = 120.0 if args.deadline is None else args.deadline
    if repeats < 1 or deadline < 30:
        raise ValueError("--repeats must be at least 1 and --deadline at least 30 seconds")
    return Settings(
        run_id,
        seed,
        dt.date.today().isoformat(),
        repeats=repeats,
        deadline_s=deadline,
        confirmed=confirmed,
    )


def _warn_address(args: argparse.Namespace, out: TextIO) -> None:
    w = address_warning(args.url) if args.url else None
    if w:
        out.write(f"Warning: {w}\n")


def _footprint(adapter: Adapter) -> bool:
    return callable(getattr(adapter, "inventory", None))


def _use_plan(args: argparse.Namespace) -> dict[str, Any] | None:
    """Fill the run's settings from `--plan`; refuse a flag that contradicts the plan."""
    if not args.plan:
        if not args.adapter:
            raise ValueError("name the adapter, such as `leakdye run openwebui`, or give --plan")
        return None
    plan = read_plan(Path(args.plan))
    pairs = (("adapter", "adapter"), ("url", "--url"), ("model", "--model"), ("config", "--config"))
    for key, flag in pairs:
        given = getattr(args, key)
        if given is not None and given != plan.get(key):
            raise ValueError(f"{flag} {given!r} is not the plan's {plan.get(key)!r}")
    for key, flag, plan_key in (
        ("seed", "--seed", "seed"),
        ("repeats", "--repeats", "repeats"),
        ("deadline", "--deadline", "deadline_s"),
    ):
        given = getattr(args, key)
        if given is not None and given != plan.get(plan_key):
            raise ValueError(f"{flag} {given} is not the plan's {plan.get(plan_key)}")
    args.adapter, args.url, args.model = plan["adapter"], plan.get("url"), plan.get("model")
    args.config = plan.get("config")
    if args.config and load_config(args.config).sha256 != plan.get("config_sha256"):
        raise ValueError(f"{args.config} has changed since the plan was made; make a new plan")
    args.standin_log = args.standin_log or plan.get("standin_log")
    args.set = list(plan.get("set") or []) + list(args.set or [])
    args.seed, args.repeats, args.deadline = plan["seed"], plan["repeats"], plan["deadline_s"]
    return plan


def cmd_plan(args: argparse.Namespace, out: TextIO) -> int:
    adapter = _connect(args)
    caps = adapter.capabilities()
    run_id = secrets.token_hex(4)
    seed = args.seed if args.seed is not None else int(run_id, 16) % 100_000
    plan = make_plan(
        caps, _settings(args, run_id, seed), _connection(args), checks_footprint=_footprint(adapter)
    )
    path = write_plan(plan, Path(args.out))
    out.write(describe(plan) + "\n\n")
    out.write(f"Plan:             {path}\nTo carry it out:  leakdye run --plan {path}\n")
    return 0


def _minutes(caps: Capabilities, s: Settings) -> int:
    n = len(caps.remove_paths) + len(caps.sync_paths) + len(caps.change_paths)
    last_change = s.first_add_s + s.stagger_s * max(n - 1, 0) + s.change_after_s
    return int((last_change + s.deadline_s) // 60) + 1


def cmd_run(args: argparse.Namespace, out: TextIO) -> int:
    plan = _use_plan(args)
    if plan is not None:
        done = Path(args.out) / f"leakdye-{plan['run']}.jsonl"
        if done.exists():
            raise ValueError(f"this plan has run already ({done}); make a new plan")
    adapter = _connect(args)
    caps = adapter.capabilities()
    _warn_address(args, out)
    if args.yes:
        confirmed = "--yes"
    else:
        if not sys.stdin.isatty():
            raise AdapterError(
                "a run adds test documents to the assistant; add --yes to confirm that "
                f"{caps.name} is a test space"
            )
        out.write(
            f"This adds test documents to {caps.name} and removes them at the end.\n"
            "Use a test space, not one other people rely on. Continue? [y/N] "
        )
        out.flush()
        if sys.stdin.readline().strip().lower() not in ("y", "yes"):
            out.write("Stopped before changing anything.\n")
            return 0
        confirmed = "typed yes"
    run_id = plan["run"] if plan is not None else secrets.token_hex(4)
    seed = args.seed if args.seed is not None else int(run_id, 16) % 100_000
    settings = _settings(args, run_id, seed, confirmed)
    if plan is not None:
        now = make_plan(caps, settings, _connection(args), checks_footprint=_footprint(adapter))
        if not same_plan(plan, now):
            raise ValueError(
                f"{caps.name} would now get a different run than the plan describes; "
                "make a new plan"
            )
    transcript_path, report_path = _paths(args.out, run_id)
    out.write(
        f"Testing {caps.name}: run {run_id}, seed {seed}. "
        f"This takes about {_minutes(caps, settings)} minutes.\n"
    )
    verbs = {"add": "added", "remove": "removed", "replace": "changed"}

    def progress(e: dict[str, object]) -> None:
        if e.get("type") != "action":
            return
        t = float(str(e.get("t", 0.0)))
        line = f"  {clock(t):>5}  {verbs.get(str(e.get('action')), str(e.get('action')))} "
        line += f"{e.get('check')}"
        if e.get("error"):
            line += f": {e.get('error')}"
        out.write(line + "\n")
        out.flush()

    clock_ = RealClock()
    with Transcript(transcript_path, secrets=_secrets(args)) as transcript:
        runner = Runner(adapter, clock_, transcript, settings, on_event=progress)
        try:
            runner.run()
        except KeyboardInterrupt:
            out.write(f"Stopped. Cleanup ran; the transcript is {transcript_path}.\n")
            return STOPPED
    view = build_view(read(transcript_path))
    total = float(view.events[-1].get("t", 0.0))
    first = f"Real clock: {secs(total)} of run time.\n"
    more = []
    if (view.cleanup or {}).get("left") or (view.cleanup or {}).get("error"):
        again = ["leakdye", "cleanup", args.adapter, run_id]
        again += ["--url", args.url] if args.url else []
        again += ["--model", args.model] if args.model else []
        again += ["--config", args.config] if args.config else []
        for kv in args.set or []:
            again += ["--set", kv]
        more.append((shlex.join(again), "remove what this run left behind"))
    return _finish(view, (transcript_path, report_path), args, out, first, more)


def cmd_doctor(args: argparse.Namespace, out: TextIO) -> int:
    st = Style(out)
    _warn_address(args, out)
    adapter = _connect(args)
    checkup = getattr(adapter, "checkup", None)
    caps = adapter.capabilities()
    lines: list[tuple[bool | None, str]] = (
        checkup() if callable(checkup) else [(True, f"Connected to {caps.name}.")]
    )
    for ok, text in lines:
        state = "passed" if ok else "failed" if ok is False else "review"
        out.write(f"  {st.state(state, MARK[state].split()[0])} {text}\n")
    _about(caps, out)
    if any(ok is False for ok, _ in lines):
        out.write("Not ready: fix the lines marked ■ first.\n")
        return ERROR
    out.write("Ready to run.\n")
    return 0


def cmd_cleanup(args: argparse.Namespace, out: TextIO) -> int:
    adapter = _connect(args)
    name = adapter.capabilities().name
    left = adapter.cleanup(args.run)
    if left:
        out.write(f"Could not remove everything from run {args.run}:\n")
        out.writelines(f"  {x}\n" for x in left)
        return ERROR
    out.write(f"Nothing from run {args.run} is left in {name}.\n")
    return 0


def cmd_compare(args: argparse.Namespace, out: TextIO) -> int:
    st = Style(out)
    pa, pb = _find_transcript(args.a, args.dir), _find_transcript(args.b, args.dir)
    va, vb = build_view(read(pa)), build_view(read(pb))
    page = render_compare(va, vb, (pa.name, pb.name))
    dest = (
        Path(args.out) if args.out else pb.parent / f"leakdye-compare-{va.run_id}-{vb.run_id}.html"
    )
    dest.write_text(page, encoding="utf-8")
    ps = compare_pairs(va, vb)
    la, lb = compare_labels(va, vb)
    width = max(len(p.name) for p in ps) + 2
    col = max(16, len(la) + 2, len(lb) + 2)
    out.write(f"  {'':<{width}}{la:<{col}}{lb:<{col}}change\n")
    for p in ps:
        sa = LABEL[p.a.state] if p.a else "-"
        sb = LABEL[p.b.state] if p.b else "-"
        state, word = CHANGE[p.change]
        out.write(
            f"  {p.name:<{width}}{sa:<{col}}{sb:<{col}}{st.state(state, word) if state else word}\n"
        )
    vclass, badge, head = compare_headline(ps, lb)
    out.write(f"Compare page: {dest}\n")
    out.write(st.bold(st.state(vclass, f"{badge}.")) + f" {head}\n")
    return 1 if compare_worse(va, vb) else 0


def _find_transcript(ref: str, directory: str) -> Path:
    p = Path(ref)
    if p.is_file():
        return p
    q = Path(directory) / f"leakdye-{ref}.jsonl"
    if q.is_file():
        return q
    old = Path(directory) / f"tracer-{ref}.jsonl"  # written before the kit was renamed
    if old.is_file():
        return old
    raise FileNotFoundError(f"no transcript {ref!r}: looked for {p} and {q}")


def cmd_report(args: argparse.Namespace, out: TextIO) -> int:
    path = _find_transcript(args.transcript, args.dir)
    view = build_view(read(path))
    target = Path(args.out) if args.out else path.with_name(f"leakdye-report-{view.run_id}.html")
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
        prog="leakdye",
        description="Check what an AI assistant does when its documents change.",
        epilog="Exit codes: 0 passes, 1 fails, 2 needs review, 3 not tested, 4 the run stopped "
        "with an error, 130 stopped by you.",
    )
    ap.add_argument("--version", action="version", version=f"leak-dye {__version__}")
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

    def connection(p: argparse.ArgumentParser, optional: bool = False) -> None:
        p.add_argument(
            "adapter",
            nargs="?" if optional else None,
            help=f"the assistant's adapter ({', '.join(available())})",
        )
        p.add_argument("--url", help="the assistant's address (by hand: its chat address)")
        p.add_argument("--model", help="the model to ask, where the assistant has several")
        p.add_argument(
            "--standin-log",
            metavar="FILE",
            help="the stand-in model server's log, to record what the model was given",
        )
        p.add_argument(
            "--set",
            action="append",
            metavar="KEY=VALUE",
            help="an adapter setting, such as timeout=120 (repeatable)",
        )
        p.add_argument(
            "--config",
            metavar="FILE",
            help="the http adapter's config file, which describes the assistant's API",
        )

    def run_settings(p: argparse.ArgumentParser) -> None:
        p.add_argument("--seed", type=int, help="the same seed plants the same facts")
        p.add_argument(
            "--repeats", type=int, help="asks per question per round (default 3; by hand: try 1)"
        )
        p.add_argument(
            "--deadline", type=float, help="seconds to keep asking after a change (default 120)"
        )

    d = sub.add_parser("demo", help="run every check on a built-in sample, on a simulated clock")
    d.add_argument(
        "--careful", action="store_true", help="the sample that removes documents correctly"
    )
    d.add_argument("--seed", type=int, default=41, help="the same seed plants the same facts")
    d.add_argument("--out", default=".", help="folder for the report and transcript")
    outputs(d)

    run = sub.add_parser(
        "run",
        help="run every check on a real assistant (adds and removes test documents)",
        epilog=f"The token is read from ${TOKEN_VAR}, never from the command line.",
    )
    connection(run, optional=True)
    run.add_argument(
        "--plan", metavar="FILE", help="carry out a plan from `leakdye plan` (same run id, seed)"
    )
    run.add_argument("--yes", action="store_true", help="confirm that the target is a test space")
    run_settings(run)
    run.add_argument("--out", default=".", help="folder for the report and transcript")
    outputs(run)

    pl = sub.add_parser(
        "plan",
        help="what a run would add, change and ask, written to a plan file (changes nothing)",
        epilog=f"The token is read from ${TOKEN_VAR}, never from the command line.",
    )
    connection(pl)
    run_settings(pl)
    pl.add_argument("--out", default=".", help="folder for the plan file")

    doc = sub.add_parser("doctor", help="check the connection before a run (adds no documents)")
    connection(doc)

    cl = sub.add_parser("cleanup", help="remove what a run left behind, by its run id")
    connection(cl)
    cl.add_argument("run", help="the run id")

    cmp_ = sub.add_parser("compare", help="two runs side by side, such as two versions")
    cmp_.add_argument("a", help="the earlier run: a transcript file or run id")
    cmp_.add_argument("b", help="the later run: a transcript file or run id")
    cmp_.add_argument("--out", help="compare page (default: next to the later transcript)")
    cmp_.add_argument("--dir", default=".", help="where to look for run ids' transcripts")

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
        "standin", help="the stand-in model server (see leakdye standin --help)", add_help=False
    )
    return ap


COMMANDS = {
    "demo": cmd_demo,
    "plan": cmd_plan,
    "run": cmd_run,
    "doctor": cmd_doctor,
    "cleanup": cmd_cleanup,
    "compare": cmd_compare,
    "report": cmd_report,
    "show": cmd_show,
}


def _config_file(args: argparse.Namespace) -> str | None:
    """The config a command will use: --config, or the one its --plan names."""
    if getattr(args, "config", None):
        return str(args.config)
    plan = getattr(args, "plan", None)
    if plan:
        try:
            return read_plan(Path(plan)).get("config")
        except (OSError, ValueError):
            return None
    return None


def _secrets(args: argparse.Namespace | None = None) -> tuple[str, ...]:
    """Every value to hide in output: the token, and what a config's [auth] reads."""
    found = [os.environ.get(TOKEN_VAR) or ""]
    config = _config_file(args) if args is not None else None
    if config:
        found += secret_values(config)
    return tuple(sorted({s for s in found if s}, key=len, reverse=True))


class _Scrubbed:
    """Passes writes through to `out` with every copy of the token replaced by [token]."""

    def __init__(self, out: TextIO, secrets: tuple[str, ...]) -> None:
        self._out = out
        self._secrets = secrets

    def write(self, text: str) -> int:
        return self._out.write(scrub(text, self._secrets))

    def __getattr__(self, name: str) -> Any:
        return getattr(self._out, name)


def main(argv: list[str] | None = None, out: TextIO | None = None) -> int:
    argv = sys.argv[1:] if argv is None else argv
    out = out or sys.stdout
    if not argv:
        out.write(HELP)
        return 0
    if argv[0] == "standin":
        return standin.main(argv[1:])
    args = build_parser().parse_args(argv)
    hidden = _secrets(args)
    if hidden:
        out = cast(TextIO, _Scrubbed(out, hidden))
    if getattr(args, "config", None) and not args.url and not getattr(args, "plan", None):
        try:
            args.url = load_config(args.config).url
        except AdapterError as exc:
            sys.stderr.write(f"leakdye: {scrub(str(exc), hidden)}\n")
            return ERROR
    command = COMMANDS.get(str(args.command))
    if command is None:
        out.write(HELP)
        return 0
    try:
        return command(args, out)
    except (AdapterError, FileNotFoundError, FileExistsError, ValueError) as exc:
        sys.stderr.write(f"leakdye: {scrub(str(exc), hidden)}\n")
        return ERROR


if __name__ == "__main__":
    raise SystemExit(main())
