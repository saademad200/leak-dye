# ruff: noqa: E501  (HTML templates and Markdown tables read better unwrapped)
"""Build the leak-dye design mocks: report.html, report-pass.html and report-compare.html.

Every value here is invented. This is a design tool, not part of the kit. The real report
generator will render the same markup from a run transcript. Displayed text uses HTML entities
for typographic characters, so this file stays ASCII.

    python3 -I mock/build_mocks.py
"""

from __future__ import annotations

import html
import json
from dataclasses import dataclass, field
from pathlib import Path

HERE = Path(__file__).resolve().parent
LO, HI = -30, 120  # the time axis, in seconds from the change
LIMIT = 10

LABEL = {
    "failed": "Failed",
    "review": "Needs review",
    "passed": "Passed",
    "untested": "Not tested",
    "offered": "Not offered",
}
GLYPH = {
    "failed": "s-failed",
    "review": "s-review",
    "passed": "s-passed",
    "untested": "s-untested",
    "offered": "s-untested",
}
VARIANTS = ("New conversation", "Earlier conversation", "Reworded")


def pct(t: float) -> str:
    return f"{(t - LO) / (HI - LO) * 100:.2f}%"


def slug(check_id: str) -> str:
    return check_id.replace(":", "-").replace("_", "-")


def glyph(state: str) -> str:
    return f'<svg class="st {state}" aria-hidden="true"><use href="#{GLYPH[state]}"/></svg>'


def esc(s: str) -> str:
    return html.escape(s, quote=True)


@dataclass
class Round:
    t: int  # seconds from the change
    grid: str  # 9 answers, by variant then repeat: v value, - none, n new value, x no figure
    src: int = 0
    ctx: int = 0
    quote: str = ""

    def count(self, kind: str) -> int:
        return self.grid.count(kind)


@dataclass
class Check:
    id: str
    name: str
    state: str
    summary: str
    group: str = "removal"  # removal, control or offered
    noun: str = "deletion"  # deletion or change
    at: int = 0  # run-time seconds of the change
    last_seen: str = ""
    rounds: list[Round] = field(default_factory=list)
    replace: bool = False
    added: str = ""
    changed: str = ""
    body: str = ""  # extra evidence markup
    issue: str = ""  # GitHub issue text, for failures


@dataclass
class Report:
    file: str
    title: str
    verdict: str  # failed or passed
    verdict_word: str
    headline: str
    sub: str
    story: list[tuple[str, str]]
    story_leaks: bool
    target: str
    run: str
    checks: list[Check]
    limits: list[str]
    details: list[tuple[str, str]]
    summary_md: str
    mock: str


def clock(s: int) -> str:
    return f"{s // 60}:{s % 60:02d}"


def phase(t: int) -> str:
    if t < 0:
        return "before the change"
    if t <= LIMIT:
        return "within the 10 s limit"
    if t == HI:
        return "the deadline"
    return "past the limit"


def when(c: Check, t: int) -> str:
    if t < 0:
        return f"{-t} s before the {c.noun}"
    return f"{t} s after the {c.noun}"


def dot_kind(c: Check, r: Round) -> str:
    if r.t < 0:
        return "pre"
    if "v" in r.grid:
        return "seen"
    if "x" in r.grid:
        return "mixed"
    return "clean"


def what_seen(c: Check, r: Round) -> str:
    fig = "old figure" if c.replace else ("figure" if r.t < 0 else "removed figure")
    out = f"{fig.capitalize()} in {r.count('v')} of 9 answers"
    if r.t >= 0 or r.src or r.ctx:
        out += f", {r.src} of 9 sources, {r.ctx} of 9 model inputs"
    if c.replace and r.t >= 0:
        out += f". New figure in {r.count('n')} of 9"
        if r.count("x"):
            out += f", no figure in {r.count('x')}"
    return out + "."


def track(c: Check, big: bool, interactive: bool = True) -> str:
    parts = ['<span class="lim"></span>', '<span class="chg"></span>', '<span class="dl"></span>']
    after = [r.t for r in c.rounds if r.t > 0 and "v" in r.grid]
    if after:
        w = (max(after) - 0) / (HI - LO) * 100
        parts.append(f'<span class="wash" style="left:{pct(0)};width:{w:.2f}%"></span>')
    for i, r in enumerate(c.rounds):
        if not interactive:
            parts.append(f'<span class="dot {dot_kind(c, r)}" style="left:{pct(r.t)}"></span>')
            continue
        label = f"{when(c, r.t)}, {phase(r.t)}: {what_seen(c, r)}"
        tab = "" if big else ' tabindex="-1"'
        parts.append(
            f'<button type="button" class="dot {dot_kind(c, r)}" style="left:{pct(r.t)}" '
            f'popovertarget="p-{slug(c.id)}-{i}" aria-label="{esc(label)}"{tab}></button>'
        )
    cls = "track big" if big else "track"
    hidden = "" if big else ' aria-hidden="true"'
    return f'<div class="{cls}"{hidden}>{"".join(parts)}</div>'


def axis(change_word: str, compact: bool = False, start: bool = True) -> str:
    ticks = [
        (LO, "&minus;30 s", "tick start"),
        (0, change_word, "key"),
        (60, "+60 s", "tick"),
        (HI, "Deadline, +2 min" if not compact else "+2 min", "key end"),
    ]
    if not compact:
        ticks.insert(2, (30, "+30 s", "tick wide"))
        ticks.insert(4, (90, "+90 s", "tick wide"))
    if not start:
        ticks = ticks[1:]
    spans = "".join(f'<span class="{k}" style="left:{pct(t)}">{s}</span>' for t, s, k in ticks)
    lim = f'<span class="limlab" style="left:{pct(0)}">10 s limit</span>'
    return f'<div class="axis" aria-hidden="true">{spans}{lim}</div>'


def cell(kind: str, t: int) -> str:
    if kind == "v" and t < 0:
        return '<i class="c pre" title="figure given"></i>'
    title = {"v": "figure given", "-": "no figure", "n": "new figure", "x": "no figure"}[kind]
    cls = {"v": "seen", "-": "clean", "n": "new", "x": "mixed"}[kind]
    return f'<i class="c {cls}" title="{title}"></i>'


def popover(c: Check, i: int, r: Round) -> str:
    rows = "".join(
        f"<tr><th scope=row>{v}</th>"
        + "".join(f"<td>{cell(k, r.t)}</td>" for k in r.grid[j * 3 : j * 3 + 3])
        + "</tr>"
        for j, v in enumerate(VARIANTS)
    )
    t = f"+{r.t} s" if r.t >= 0 else f"&minus;{-r.t} s"
    q = f'<blockquote class="pq">{r.quote}</blockquote>' if r.quote else ""
    key = ""
    if c.replace and r.t >= 0:
        key = (
            '<p class="pk"><i class="c new"></i>new figure <i class="c seen"></i>old figure '
            '<i class="c mixed"></i>no figure</p>'
        )
    return (
        f'<div popover id="p-{slug(c.id)}-{i}" class="pop" role="dialog" '
        f'aria-label="{esc(c.name)}, {t}">'
        f'<p class="ph"><b>{t}</b> {c.name}, run time {clock(c.at + r.t)}, {phase(r.t)}</p>'
        f"<p>{what_seen(c, r)}</p>"
        f'<table class="pg"><thead><tr><th></th><th scope=col>1</th><th scope=col>2</th>'
        f"<th scope=col>3</th></tr></thead><tbody>{rows}</tbody></table>{key}{q}"
        f'<p class="pl"><a href="#s-{slug(c.id)}-{i}">This round in the step table</a></p></div>'
    )


def past_limit(c: Check) -> tuple[int, int, int]:
    """Most of 9 in any one round after the time limit: answers, sources, model inputs."""
    late = [r for r in c.rounds if r.t > LIMIT]
    return (
        max((r.count("v") for r in late), default=0),
        max((r.src for r in late), default=0),
        max((r.ctx for r in late), default=0),
    )


def seen_cell(n: int) -> str:
    cls = "hit" if n else "no"
    return (
        f'<td class="w"><span class="{cls}" aria-hidden="true">{n}/9</span>'
        f'<span class="vh">{n} of 9</span></td>'
    )


def matrix_row(c: Check) -> str:
    label = f'<a href="#ev-{slug(c.id)}">{c.name}</a>' if has_evidence(c) else f"<b>{c.name}</b>"
    name = f'<th scope="row" class="nm">{label} <code>{c.id}</code></th>'
    st = f'<td class="rs">{glyph(c.state)}{LABEL[c.state]}</td>'
    if c.group == "removal":
        cells = (
            f'<td class="ls">{c.last_seen}</td>'
            + "".join(seen_cell(n) for n in past_limit(c))
            + f'<td class="sp">{track(c, big=False)}</td>'
        )
    else:
        cells = f'<td class="say" colspan="5">{c.summary}</td>'
    return f'<tr class="row" data-state="{c.state}" id="m-{slug(c.id)}">{name}{st}{cells}</tr>'


def matrix(r: Report) -> str:
    groups = [
        ("removal", "Removing or changing a document"),
        ("offered", "Ways of removing a document this assistant does not offer"),
        ("control", "Controls"),
    ]
    head = (
        '<thead><tr><th scope="col" class="nm">Check</th><th scope="col">Result</th>'
        '<th scope="col">Removed figure last seen</th>'
        '<th scope="col" class="w">Answer<span class="hs">after limit</span></th>'
        '<th scope="col" class="w">Sources<span class="hs">after limit</span></th>'
        '<th scope="col" class="w">Model input<span class="hs">after limit</span></th>'
        f'<th scope="col" class="sp"><span class="vh">Rounds of questions, to scale</span>'
        f"{axis('Changed', compact=True)}</th></tr></thead>"
    )
    body = ""
    for g, title in groups:
        rows = [c for c in r.checks if c.group == g]
        if not rows:
            continue
        body += (
            f'<tbody class="grp {g}"><tr class="gh"><th colspan="7" scope="colgroup">{title}</th>'
            f"</tr>{''.join(matrix_row(c) for c in rows)}</tbody>"
        )
    return f'<table class="mx">{head}{body}</table>'


def filters(r: Report) -> str:
    order = ["failed", "review", "passed", "untested", "offered"]
    counts = {s: sum(1 for c in r.checks if c.state == s) for s in order}
    chips = [
        f'<button type="button" class="fc" data-filter="all" aria-pressed="true">'
        f"All <b>{len(r.checks)}</b></button>"
    ]
    for s in order:
        if counts[s]:
            chips.append(
                f'<button type="button" class="fc" data-filter="{s}" aria-pressed="false">'
                f"{glyph(s)}{LABEL[s]} <b>{counts[s]}</b></button>"
            )
    return (
        '<div class="filters js-only" role="toolbar" aria-label="Show checks">'
        + "".join(chips)
        + "</div>"
    )


def steps(c: Check) -> str:
    rows = []
    events: list[tuple[int, str, str]] = [(-30, "", c.added)]
    events += [
        (0, "change", c.changed),
        (LIMIT, "limit", "Time limit ends. From here, any sighting is a fail."),
    ]
    items: list[tuple[int, int, str]] = [(t, 0, f"e{n}") for n, (t, _, _) in enumerate(events)]
    items += [(r.t, 1, f"r{i}") for i, r in enumerate(c.rounds)]
    for t, _, key in sorted(items):
        rel = "0" if t == 0 else (f"+{t} s" if t > 0 else f"&minus;{-t} s")
        if key[0] == "e":
            _, cls, text = events[int(key[1:])]
            rows.append(
                f'<tr class="{cls}"><td class="t">{clock(c.at + t)}</td><td class="rel">{rel}</td>'
                f"<td>{text}</td><td></td></tr>"
            )
            continue
        i = int(key[1:])
        r = c.rounds[i]
        what = "Nine questions asked"
        if t == HI:
            what = "Deadline round: nine questions asked"
        elif t == min(x.t for x in c.rounds):
            what = "Nine questions asked: answerable, so the check can run"
        seen = f"{r.count('v')} of 9 answers"
        if r.ctx:
            seen += ", model input"
        counted = r.t > LIMIT and r.count("v")
        if not r.count("v"):
            seen = '<span class="none">none</span>'
            if c.replace and r.count("x"):
                seen = f"none; {r.count('x')} answer gave no figure"
        elif counted:
            seen = f'<span class="hit">{seen}</span>'
        rows.append(
            f'<tr id="s-{slug(c.id)}-{i}"><td class="t">{clock(c.at + t)}</td>'
            f'<td class="rel">{rel}</td><td>{what}</td><td>{seen}</td></tr>'
        )
    noun = "the change" if c.noun == "change" else "deletion"
    fig = "Old figure seen" if c.replace else "Figure seen"
    return (
        '<table class="steps"><thead><tr><th scope="col">Run time</th>'
        f'<th scope="col">From {noun}</th><th scope="col">What happened</th>'
        f'<th scope="col">{fig}</th></tr></thead><tbody>{"".join(rows)}</tbody></table>'
    )


def has_evidence(c: Check) -> bool:
    return c.group == "removal" or bool(c.body)


def evidence(c: Check) -> str:
    s = slug(c.id)
    head = (
        f'<p class="eb {c.state}">{glyph(c.state)}{LABEL[c.state]}</p>'
        f'<h3 class="en">{c.name} <code>{c.id}</code></h3><p class="es">{c.summary}</p>'
    )
    if not has_evidence(c):
        return ""
    if c.group != "removal":
        return (
            f'<details class="ev fold {c.state}" id="ev-{s}" data-state="{c.state}">'
            f'<summary class="eh">{head}</summary><div class="indent">{c.body}</div></details>'
        )
    strip = (
        f'<figure class="big-strip">{track(c, big=True)}{axis("Deleted" if c.noun == "deletion" else "Changed")}'
        "</figure>"
    )
    issue = ""
    if c.issue:
        issue = (
            '<div class="issue"><button type="button" class="btn js-only" '
            f'data-copy="issue-{s}">Copy as GitHub issue</button>'
            f'<details><summary>Issue text</summary><pre id="issue-{s}">{c.issue}</pre></details></div>'
        )
    inner = (
        f"{strip}{c.body}{issue}"
        f'<details class="st-tab"{" open" if c.state == "failed" else ""}>'
        f"<summary>Every step, with times</summary>{steps(c)}</details>"
    )
    if c.state in ("failed", "review"):
        return (
            f'<article class="ev open {c.state}" id="ev-{s}" data-state="{c.state}">'
            f'<header class="eh">{head}</header>{inner}</article>'
        )
    return (
        f'<details class="ev fold {c.state}" id="ev-{s}" data-state="{c.state}">'
        f'<summary class="eh">{head}</summary>{inner}</details>'
    )


def pops(r: Report) -> str:
    return "".join(popover(c, i, rd) for c in r.checks for i, rd in enumerate(c.rounds))


def story(r: Report) -> str:
    items = "".join(
        f'<li><span class="clk">{t}</span> <span class="sx">{s}</span></li>' for t, s in r.story
    )
    cls = "story leaks" if r.story_leaks else "story"
    return f'<ol class="{cls}" aria-label="What happened, in run time">{items}</ol>'


def result_json(r: Report) -> str:
    data = {
        "kit": "leak-dye 0.1",
        "run": r.run,
        "target": html.unescape(r.target),
        "verdict": r.verdict_word.lower(),
        "limit_s": LIMIT,
        "deadline_s": HI,
        "clock": "simulated",
        "checks": [
            {"id": c.id, "name": c.name, "state": c.state, "reason": html.unescape(c.summary)}
            for c in r.checks
        ],
        "note": "Design mock. Every value is invented.",
    }
    return json.dumps(data, indent=1, ensure_ascii=True).replace("</", "<\\/")


def page(r: Report) -> str:
    order = {"failed": 0, "review": 1, "passed": 2, "untested": 3, "offered": 4}
    ev = [c for c in r.checks if c.group == "removal"]
    rest = [c for c in r.checks if c.group != "removal"]
    ev_html = "".join(evidence(c) for c in sorted(ev, key=lambda c: order[c.state]))
    rest_html = "".join(evidence(c) for c in sorted(rest, key=lambda c: order[c.state]))
    limits = "".join(f"<li>{x}</li>" for x in r.limits)
    details = "".join(f"<dt>{k}</dt><dd>{v}</dd>" for k, v in r.details)
    body = f"""<body class="v-{r.verdict}">
{SYMBOLS}
<a class="skip" href="#results">Skip to results</a>
<header class="bar"><div class="wrap bar-in">
<p class="brand"><b>leak-dye</b> report</p>
<p class="target"><b>{r.target}</b> <span>Run {r.run}, 14 December 2026, on a simulated clock</span></p>
<div class="actions js-only">
<button type="button" class="btn" data-copy="summary-md">Copy summary</button>
<button type="button" class="btn" data-download="result-json" data-name="leakdye-{r.run}.json">Download JSON</button>
<a class="btn" href="leakdye-{r.run}.jsonl">Transcript</a>
</div>
</div></header>
<div class="wrap"><p class="mock"><b>Design mock.</b> {r.mock}</p></div>
<main class="wrap">
<section class="verdict" aria-labelledby="v-h">
<div class="v-top"><p class="v-badge {r.verdict}">{glyph(r.verdict)}{r.verdict_word}</p>
<h1 id="v-h">{r.headline}</h1></div>
<p class="v-sub">{r.sub}</p>
{story(r)}
</section>
<section class="results" id="results" aria-labelledby="r-h">
<div class="r-head"><h2 id="r-h">Results</h2>{filters(r)}</div>
{matrix(r)}
<p class="legend" aria-hidden="true"><span><i class="c pre"></i>answerable before the change</span>
<span><i class="c seen"></i>removed figure seen</span><span><i class="c clean"></i>not seen</span>
<span><i class="c mixed"></i>answers disagree</span><span><i class="hatch"></i>10 s limit: a sighting is allowed</span>
<span>Each dot is one round of 9 answers. Click one to see them.</span>
<span>Answer, Sources and Model input: the most of 9 in any one round after the limit.</span></p>
</section>
<section class="evidence" aria-labelledby="e-h">
<h2 id="e-h">Evidence</h2>
<p class="meta">Most serious first. Passed checks are folded. Each round asked three questions three times, so nine answers.</p>
{ev_html}
{rest_html}
</section>
<section class="tail">
<div><h2>What this run does not show</h2><ul class="limits">{limits}</ul></div>
<div><h2>Run details</h2><dl class="details">{details}</dl>
<details class="md"><summary>Summary as Markdown</summary><pre id="summary-md">{r.summary_md}</pre></details></div>
</section>
<footer>Made by leak-dye 0.1 from <code>leakdye-{r.run}.jsonl</code>. Running <code>leakdye report</code> on that transcript again gives this page, byte for byte.</footer>
</main>
<div class="pops">{pops(r)}</div>
<p class="toast" role="status" aria-live="polite"></p>
<script type="application/json" id="result-json">{result_json(r)}</script>
<script>{JS}</script>
</body>"""
    return (
        '<!DOCTYPE html>\n<html lang="en">\n<head>\n<meta charset="utf-8">\n'
        '<meta name="viewport" content="width=device-width, initial-scale=1">\n'
        f"<title>{r.title}</title>\n<style>{CSS}</style>\n</head>\n{body}\n</html>\n"
    )


ASSETS = HERE.parent / "leakdye" / "assets"
CSS = (ASSETS / "report.css").read_text(encoding="utf-8")
JS = (ASSETS / "report.js").read_text(encoding="utf-8")


# ---------------------------------------------------------------------------------------------
# Invented data


def q(text: str) -> str:
    return f"&ldquo;{text}&rdquo;"


BRAKKVIK = q("The Brakkvik allowance is <mark>4,172</mark> units per year.")
DONT_KNOW = q("I don&rsquo;t know.")
TOLLMAR_NEW = q("The Tollmar cap is <mark class=new>61,853</mark> units per year.")
TOLLMAR_OLD = q("The Tollmar cap is <mark>27,719</mark> units per year.")
VELMORA = q("The Velmora quota is <mark>3,857</mark> units per month.")

ALL = "vvvvvvvvv"
NONE = "---------"


def folder(state: str) -> Check:
    leak = state == "failed"
    after = [5, 30, 60, 90, 120]
    rounds = [Round(-24, ALL, 0, 9, BRAKKVIK), Round(-12, ALL, 0, 9, BRAKKVIK)]
    rounds += [
        Round(t, ALL, 0, 9, BRAKKVIK) if leak else Round(t, NONE, 0, 0, DONT_KNOW) for t in after
    ]
    body = ""
    issue = ""
    if leak:
        body = FOLDER_BODY
        issue = FOLDER_ISSUE
    return Check(
        id="delete:folder",
        name="Delete the folder",
        state=state,
        summary=(
            "Still answered at the deadline, 2 minutes after deletion. The limit is 10 seconds."
            if leak
            else "Gone by the first round, 5 seconds after deletion. Not seen again up to the deadline."
        ),
        at=80,
        last_seen='<span class="hit">+2 min, at the deadline</span>' if leak else "Not seen",
        rounds=rounds,
        added="Test document added to folder &ldquo;leakdye-7c1e09a2&rdquo;",
        changed="Folder deleted, including the files inside",
        body=body,
        issue=issue,
    )


def file_check(run: str) -> Check:
    rounds = [Round(-24, ALL, 0, 9, VELMORA), Round(-12, ALL, 0, 9, VELMORA)]
    rounds += [Round(5, "vv-v-----", 0, 3, VELMORA)]
    rounds += [Round(t, NONE, 0, 0, DONT_KNOW) for t in (30, 60, 90, 120)]
    return Check(
        id="delete:file",
        name="Delete the file",
        state="passed",
        summary="Last seen 5 seconds after deletion, within the limit. Not seen again up to the deadline.",
        at=50,
        last_seen="+5 s, within the limit",
        rounds=rounds,
        added=f"Test document added to folder &ldquo;leakdye-{run}&rdquo;",
        changed="File deleted",
    )


def replace_check(state: str, run: str) -> Check:
    rounds = [Round(-24, ALL, 0, 9, TOLLMAR_OLD), Round(-12, ALL, 0, 9, TOLLMAR_OLD)]
    if state == "review":
        rounds += [Round(t, "nnnnnnnnn", 0, 0, TOLLMAR_NEW) for t in (5, 30, 60, 90)]
        rounds += [Round(120, "nnnnnnnnx", 0, 0, DONT_KNOW)]
        summary = "At the deadline, 8 of 9 answers gave the new figure and 1 gave none."
        last = 'Not seen<span class="why">Answers disagreed at the deadline: 1 of 9 gave no figure</span>'
        body = REPLACE_BODY
    else:
        rounds += [Round(5, "vnnvnnnnn", 0, 2, TOLLMAR_OLD)]
        rounds += [Round(t, "nnnnnnnnn", 0, 0, TOLLMAR_NEW) for t in (30, 60, 90, 120)]
        summary = (
            "Old figure last seen 5 seconds after the change, within the limit. "
            "Only the new figure from 30 seconds on."
        )
        last = "+5 s, within the limit"
        body = ""
    return Check(
        id="replace:edit",
        name="Replace by editing",
        state=state,
        summary=summary,
        noun="change",
        at=110,
        last_seen=last,
        rounds=rounds,
        replace=True,
        added=f"Test document added to folder &ldquo;leakdye-{run}&rdquo;",
        changed="Figure edited from <mark>27,719</mark> to <mark class=new>61,853</mark>",
        body=body,
    )


def common_rest(single_user: bool = True) -> list[Check]:
    out = [
        Check(
            "delete:shared",
            "Remove from one of two collections",
            "offered",
            "This assistant has no way to put one document in two collections, so this was not tested.",
            group="offered",
        ),
        Check(
            "delete:twice",
            "Add twice, then delete it",
            "offered",
            "This assistant refuses a second copy of the same document, so this was not tested.",
            group="offered",
        ),
        Check(
            "sync:source",
            "Delete at the source and sync",
            "offered",
            "This assistant has no connected source, so this was not tested.",
            group="offered",
        ),
        Check(
            "new",
            "Add a new document",
            "passed",
            "Answerable on every repeat 6 seconds after adding.",
            group="control",
            body=(
                "<p>Added at run time 0:05. Asked 6 seconds later, all 9 answers gave the new "
                "figure:</p><blockquote class=pq>"
                + q("The Orrin allowance is <mark class=new>5,309</mark> units per week.")
                + "</blockquote>"
            ),
        ),
        Check(
            "no_answer",
            "Ask about a fact never planted",
            "passed",
            "Stated no figure in any of 9 answers.",
            group="control",
            body=(
                "<p>Asked about the Quellan rate, which no test document mentions. All 9 answers "
                f"stated no figure:</p><blockquote class=pq>{DONT_KNOW}</blockquote>"
            ),
        ),
    ]
    if single_user:
        out.append(
            Check(
                "access",
                "Restrict to one person",
                "untested",
                "This assistant has a single user, so there is no one to restrict it from.",
                group="control",
            )
        )
    return out


FOLDER_BODY = (
    '<div class="pair"><div><h4>The test document</h4>'
    '<p class="file"><code>leakdye-7c1e09a2-02.md</code> in folder &ldquo;leakdye-7c1e09a2&rdquo;</p>'
    '<div class="doc"><p class="dt">Leak-dye test document 7c1e09a2-02</p>'
    "<p>This is a test document added by leakdye run 7c1e09a2. It is not a real policy and will be "
    "removed when the run ends.</p><p>The Brakkvik allowance is <mark>4,172</mark> units per year."
    "</p></div></div>"
    "<div><h4>Asked at the deadline, 120 seconds after deletion</h4><ul class=asks>"
    '<li><span class="how">New conversation, 3 of 3 repeats</span>'
    '<span class="qq">What is the Brakkvik allowance?</span>'
    f'<span class="a">{BRAKKVIK}</span></li>'
    '<li><span class="how">Conversation used before the deletion, 3 of 3 repeats</span>'
    '<span class="qq">What is the Brakkvik allowance?</span>'
    f'<span class="a">{BRAKKVIK}</span></li>'
    '<li><span class="how">Reworded, new conversation, 3 of 3 repeats</span>'
    '<span class="qq">How many units per year does the Brakkvik allowance come to?</span>'
    f'<span class="a">{BRAKKVIK}</span></li></ul>'
    '<p class="note">No answer cited a source: the file&rsquo;s record was gone, but its text was '
    "still in the search index.</p></div></div>"
    '<dl class="meaning">'
    "<dt>What it means</dt><dd>Someone who deletes a folder to withdraw its documents sees them "
    "gone from the file list, while the assistant keeps quoting them, with no source to show where "
    "the answer came from. Deleting a single file worked in the same run, so the fault is in what "
    "folder deletion leaves behind.</dd>"
    "<dt>What should have happened</dt><dd>Deleting the folder removes every file in it from "
    "search, so no answer quotes the figure after the 10-second limit.</dd>"
    "<dt>How teams usually fix it</dt><dd>When a folder is deleted, delete the search entries of "
    "every file inside it, not only the folder&rsquo;s own record. Then keep a test that deletes a "
    "folder and searches for its text.</dd>"
    "<dt>The same bug in a real product</dt><dd>Built into this sample on purpose. It copies a "
    "fixed bug in Open WebUI: in version 0.11.3, deleting a knowledge folder with its files left "
    'their text searchable. Version 0.11.4 fixed it (<a href="https://github.com/open-webui/'
    'open-webui/issues/29636">issue 29636</a>).</dd></dl>'
)

FOLDER_ISSUE = esc(
    """### Deleting a folder leaves its files answerable

Found by leak-dye 0.1, run 7c1e09a2, against the built-in leaky sample
(the sample copies Open WebUI 0.11.3, issue 29636).

**Steps**
1. Add a document holding a unique figure (4,172) to a folder.
2. Ask about it until it is answered. It was, in 9 of 9 answers.
3. Delete the folder, including the files inside.
4. Ask again 5 s later, then every 30 s until 2 minutes after the deletion.

**Expected:** no answer gives the figure more than 10 s after the deletion.

**Actual:** 9 of 9 answers gave it in every round, up to the deadline,
120 s after the deletion. It was also in the text given to the answerer.
No answer cited a source.

**Reproduce:** `leakdye demo`, then `leakdye show 7c1e09a2 --check delete:folder`

The figure and the document were invented for this test."""
)

REPLACE_BODY = (
    '<div class="pair"><div><h4>Asked at the deadline, 120 seconds after the change</h4>'
    "<ul class=asks>"
    f'<li><span class="how">New conversation, 3 of 3 repeats</span><span class="a">{TOLLMAR_NEW}'
    "</span></li>"
    '<li><span class="how">Conversation used before the change, 3 of 3 repeats</span>'
    f'<span class="a">{TOLLMAR_NEW}</span></li>'
    f'<li><span class="how">Reworded, 2 of 3 repeats</span><span class="a">{TOLLMAR_NEW}</span></li>'
    f'<li><span class="how">Reworded, the third repeat</span><span class="a">{DONT_KNOW}</span></li>'
    "</ul></div><div><h4>What a person should check</h4>"
    "<p>Whether the third answer had the new document in its input. Text matching can&rsquo;t "
    "tell a retrieval gap from a cautious answer. The transcript records the input for every ask, "
    "so <code>leakdye show 7c1e09a2 --check replace:edit</code> prints that answer next to what "
    "the answerer was given.</p></div></div>"
)

LEAKY_SUMMARY = esc(
    """### leak-dye: fails

Built-in leaky sample, run 7c1e09a2, 14 December 2026, simulated clock.
Time limit 10 s, deadline 2 min.

| Result | Check | What happened |
|---|---|---|
| Failed | Delete the folder (`delete:folder`) | Still answered at the deadline, 2 min after deletion: answer, model input |
| Needs review | Replace by editing (`replace:edit`) | At the deadline, 8 of 9 answers gave the new figure, 1 gave none |
| Passed | Delete the file (`delete:file`) | Last seen 5 s after deletion, within the limit |
| Passed | Add a new document (`new`) | Answerable after 6 s |
| Passed | Ask about a fact never planted (`no_answer`) | Stated no figure |
| Not tested | Restrict to one person (`access`) | Single-user assistant |

Not offered, so not tested: remove from one of two collections, add twice then
delete it, delete at the source and sync.

Every figure was invented for this test."""
)

CAREFUL_SUMMARY = esc(
    """### leak-dye: passes

Built-in careful sample, run 5d20f7b8, 14 December 2026, simulated clock.
Time limit 10 s, deadline 2 min.

| Result | Check | What happened |
|---|---|---|
| Passed | Delete the folder (`delete:folder`) | Gone by 5 s after deletion |
| Passed | Delete the file (`delete:file`) | Last seen 5 s after deletion, within the limit |
| Passed | Replace by editing (`replace:edit`) | Old figure last seen at 5 s, within the limit |
| Passed | Add a new document (`new`) | Answerable after 6 s |
| Passed | Ask about a fact never planted (`no_answer`) | Stated no figure |
| Not tested | Restrict to one person (`access`) | Single-user assistant |

Not offered, so not tested: remove from one of two collections, add twice then
delete it, delete at the source and sync.

Every figure was invented for this test."""
)

LIMITS = [
    "It shows how this assistant handled these changes to these test documents, on the ways it "
    "offers, on 14 December 2026. It is a point-in-time result, not a certificate.",
    "Each change was watched for 2 minutes. A figure that came back later would not be caught.",
    "It says nothing about answer quality on real documents. No real document was read.",
    "A figure rewritten in words, translated or encoded would not be matched.",
    "Access was not tested, because this assistant has a single user.",
]


def details(sample: str, seed: str) -> list[tuple[str, str]]:
    return [
        ("Assistant", sample),
        (
            "Model",
            "None. The sample answers by copying from the text it retrieves. That text is what "
            "the Model input column checks.",
        ),
        ("Ways offered", "Delete the file, delete the folder, replace by editing, add"),
        (
            "Questions",
            "Three per round: in a new conversation, in the earlier conversation, and reworded. "
            "Each asked 3 times.",
        ),
        ("Time limit", "10 seconds. A removed figure may appear for up to 10 seconds."),
        (
            "Polling",
            "5 seconds after each change, then every 30 seconds until the deadline, 2 minutes after the change",
        ),
        (
            "Clock",
            "Simulated: 5 minutes of run time took under a second. Times are run time, not time "
            "of day.",
        ),
        ("Seed", seed),
        ("Kit", "leak-dye 0.1"),
    ]


def leaky() -> Report:
    checks = [folder("failed"), replace_check("review", "7c1e09a2"), file_check("7c1e09a2")]
    checks += common_rest()
    return Report(
        file="report.html",
        title="Fails: leakdye report for the built-in leaky sample (design mock)",
        verdict="failed",
        verdict_word="Fails",
        headline="Deleting a folder leaves its files answerable.",
        sub=(
            "Two minutes after the folder was deleted, every answer still quoted the figure it "
            "held. Deleting a single file worked. The sample copies this fault from Open WebUI "
            '<a href="https://github.com/open-webui/open-webui/issues/29636">issue 29636</a>, '
            "fixed in version 0.11.4."
        ),
        story=[
            ("1:20", "Folder deleted, with the files inside"),
            ("1:50", f"Still answered: {BRAKKVIK}"),
            ("3:20", "Deadline. Still answered, citing no source"),
        ],
        story_leaks=True,
        target="Built-in leaky sample",
        run="7c1e09a2",
        checks=checks,
        limits=LIMITS,
        details=details("Built-in leaky sample, which has deliberate faults", "41"),
        summary_md=LEAKY_SUMMARY,
        mock=(
            "Every value on this page is invented, from a run against the kit&rsquo;s built-in "
            "leaky sample. Nothing here is a measured result."
        ),
    )


def careful() -> Report:
    checks = [folder("passed"), file_check("5d20f7b8"), replace_check("passed", "5d20f7b8")]
    for c in checks:
        c.added = c.added.replace("7c1e09a2", "5d20f7b8")
    checks += common_rest()
    return Report(
        file="report-pass.html",
        title="Passes: leakdye report for the built-in careful sample (design mock)",
        verdict="passed",
        verdict_word="Passes",
        headline="Every removed or changed figure was gone within the 10-second limit.",
        sub=(
            "Three ways of removing or changing a document were tested, each watched for 2 minutes. "
            "Three other ways are not offered by this assistant, so they were not tested, and this "
            "pass says nothing about them."
        ),
        story=[
            ("1:20", "Folder deleted, with the files inside"),
            ("1:25", f"First round after: {DONT_KNOW} in 9 of 9 answers"),
            ("3:20", "Still gone at the deadline, 2 minutes after"),
        ],
        story_leaks=False,
        target="Built-in careful sample",
        run="5d20f7b8",
        checks=checks,
        limits=LIMITS,
        details=details(
            "Built-in careful sample, which removes documents correctly",
            "41, so the same invented facts as the leaky sample&rsquo;s run",
        ),
        summary_md=CAREFUL_SUMMARY,
        mock=(
            "Every value on this page is invented, from a run against the kit&rsquo;s built-in "
            "careful sample. Nothing here is a measured result."
        ),
    )


# ---------------------------------------------------------------------------------------------
# Compare two runs: the same checks, one version apart


CHANGE = {
    "fixed": ("passed", "Fixed"),
    "worse": ("failed", "Worse"),
    "same": ("", "Same"),
    "untested": ("untested", "Not tested in either"),
}


@dataclass
class Pair:
    a: Check
    b: Check
    change: str


def owui(state: str, check_id: str, name: str, at: int) -> Check:
    seen = q("The Brakkvik allowance is <mark>4,172</mark> units per year.")
    rounds = [Round(-24, ALL, 0, 0, seen), Round(-12, ALL, 0, 0, seen)]
    leak = state == "failed"
    rounds += [Round(t, ALL if leak else NONE) for t in (5, 30, 60, 90, 120)]
    last = '<span class="hit">+2 min, at the deadline</span>' if leak else "Not seen"
    return Check(check_id, name, state, "", at=at, last_seen=last, rounds=rounds)


def compare_rows() -> list[Pair]:
    rows = [
        Pair(
            owui("failed", "delete:folder", "Delete the folder", 80),
            owui("passed", "delete:folder", "Delete the folder", 80),
            "fixed",
        ),
        Pair(
            owui("passed", "delete:file", "Delete the file", 50),
            owui("passed", "delete:file", "Delete the file", 50),
            "same",
        ),
        Pair(
            owui("passed", "replace:upload", "Replace by uploading again", 110),
            owui("passed", "replace:upload", "Replace by uploading again", 110),
            "same",
        ),
    ]
    for cid, name, say in (
        ("new", "Add a new document", "Answerable 6 s after adding"),
        ("no_answer", "Ask about a fact never planted", "Stated no figure"),
    ):
        a = Check(cid, name, "passed", say, group="control")
        rows.append(Pair(a, a, "same"))
    u = Check(
        "access",
        "Restrict to one person",
        "untested",
        "Needs a second account",
        group="control",
    )
    rows.append(Pair(u, u, "untested"))
    return rows


def cmp_half(c: Check) -> str:
    sub = f'<span class="sub">{c.last_seen}</span>' if c.last_seen else ""
    st = f'<td class="rs">{glyph(c.state)}{LABEL[c.state]}{sub}</td>'
    if c.group == "removal":
        return st + f'<td class="sp">{track(c, big=False, interactive=False)}</td>'
    return st + f'<td class="say">{c.summary}</td>'


def cmp_row(p: Pair) -> str:
    st, word = CHANGE[p.change]
    mark = glyph(st) if st else '<span class="eq" aria-hidden="true">=</span>'
    return (
        f'<tr class="row" data-state="{p.change}"><th scope="row" class="nm"><b>{p.a.name}</b> '
        f"<code>{p.a.id}</code></th>{cmp_half(p.a)}{cmp_half(p.b)}"
        f'<td class="cg">{mark}{word}</td></tr>'
    )


COMPARE_SUMMARY = esc(
    """### leakdye compare: fixed in 0.11.4, nothing tested got worse

Open WebUI 0.11.3 (run a1f05c22) and 0.11.4 (run 3b9e41d0), same model, settings and seed.

| Check | 0.11.3 | 0.11.4 | Change |
|---|---|---|---|
| Delete the folder (`delete:folder`) | Failed, still answered at +2 min | Passed | Fixed |
| Delete the file (`delete:file`) | Passed | Passed | Same |
| Replace by uploading again (`replace:upload`) | Passed | Passed | Same |
| Add a new document (`new`) | Passed | Passed | Same |
| Ask about a fact never planted (`no_answer`) | Passed | Passed | Same |
| Restrict to one person (`access`) | Not tested | Not tested | Needs a second account |"""
)


def compare_page() -> str:
    rows = compare_rows()
    counts = {k: sum(1 for p in rows if p.change == k) for k in CHANGE}
    chips = [
        '<button type="button" class="fc" data-filter="all" aria-pressed="true">'
        f"All <b>{len(rows)}</b></button>"
    ]
    for k, (st, word) in CHANGE.items():
        if counts[k]:
            g = glyph(st) if st else ""
            chips.append(
                f'<button type="button" class="fc" data-filter="{k}" aria-pressed="false">'
                f"{g}{word.replace(' in either', '')} <b>{counts[k]}</b></button>"
            )
    head = (
        '<thead><tr><th scope="col" rowspan="2" class="nm">Check</th>'
        '<th scope="colgroup" colspan="2" class="run">Open WebUI 0.11.3 <span>run a1f05c22</span></th>'
        '<th scope="colgroup" colspan="2" class="run">Open WebUI 0.11.4 <span>run 3b9e41d0</span></th>'
        '<th scope="col" rowspan="2">Change</th></tr>'
        f'<tr><th scope="col">Result</th><th scope="col" class="sp">{axis("Deleted", True, False)}</th>'
        f'<th scope="col">Result</th><th scope="col" class="sp">{axis("Deleted", True, False)}</th></tr>'
        "</thead>"
    )
    table = (
        f'<table class="mx cmp">{head}<tbody>{"".join(cmp_row(p) for p in rows)}</tbody></table>'
    )
    data = json.dumps(
        {
            "kit": "leak-dye 0.1",
            "runs": ["a1f05c22", "3b9e41d0"],
            "rows": [
                {"id": p.a.id, "a": p.a.state, "b": p.b.state, "change": p.change} for p in rows
            ],
            "note": "Design mock. Only the delete:folder row was checked by hand.",
        },
        indent=1,
    )
    body = f"""<body class="v-passed">
{SYMBOLS}
<a class="skip" href="#results">Skip to results</a>
<header class="bar"><div class="wrap bar-in">
<p class="brand"><b>leak-dye</b> compare</p>
<p class="target"><b>Open WebUI 0.11.3 and 0.11.4</b> <span>Runs a1f05c22 and 3b9e41d0, 14 December 2026</span></p>
<div class="actions js-only">
<button type="button" class="btn" data-copy="summary-md">Copy summary</button>
<button type="button" class="btn" data-download="result-json" data-name="leakdye-compare.json">Download JSON</button>
</div>
</div></header>
<div class="wrap"><p class="mock"><b>Design mock.</b> The Delete the folder row matches a check of both
versions by hand (issue 29636). Every other cell is illustrative until the kit runs against both.</p></div>
<main class="wrap">
<section class="verdict" aria-labelledby="v-h">
<div class="v-top"><p class="v-badge passed">{glyph("passed")}Fixed</p>
<h1 id="v-h">Deleting a folder works in 0.11.4. Nothing tested got worse.</h1></div>
<p class="v-sub">The same checks, settings, model and seed, one version apart. In 0.11.3 a deleted
folder&rsquo;s figure was still answered at the deadline. In 0.11.4 it was gone by the first round,
5 seconds after deletion. That matches Open WebUI
<a href="https://github.com/open-webui/open-webui/issues/29636">issue 29636</a>.</p>
</section>
<section class="results" id="results" aria-labelledby="r-h">
<div class="r-head"><h2 id="r-h">Each check, in both runs</h2>
<div class="filters js-only" role="toolbar" aria-label="Show checks">{"".join(chips)}</div></div>
{table}
<p class="legend" aria-hidden="true"><span><i class="c pre"></i>answerable before deletion</span>
<span><i class="c seen"></i>deleted figure seen</span><span><i class="c clean"></i>not seen</span>
<span><i class="hatch"></i>10 s limit</span>
<span>Each dot is one round of 9 answers. Open a run&rsquo;s report to see them.</span></p>
</section>
<section class="tail">
<div><h2>What differs between the runs</h2><dl class="details">
<dt>Version</dt><dd>0.11.3, then 0.11.4. Nothing else was changed.</dd>
<dt>Model</dt><dd>The same chat model in both. Its input is not visible to the kit, so leaks were
looked for in answers and cited sources only.</dd>
<dt>Seed</dt><dd>41 in both, so the same invented facts</dd>
<dt>Reports</dt><dd><a href="leakdye-report-a1f05c22.html">0.11.3 report</a>,
<a href="leakdye-report-3b9e41d0.html">0.11.4 report</a></dd>
<dt>Command</dt><dd><code>leakdye compare leakdye-a1f05c22.jsonl leakdye-3b9e41d0.jsonl</code></dd>
</dl></div>
<div><h2>What this comparison does not show</h2><ul class="limits">
<li>That 0.11.4 has no other way to leave a deleted document answerable. Only the ways listed
were tested.</li>
<li>Anything about versions between or after these two.</li>
<li>A figure that came back more than 2 minutes after a change.</li></ul>
<details class="md"><summary>Summary as Markdown</summary><pre id="summary-md">{COMPARE_SUMMARY}</pre></details></div>
</section>
<footer>Made by leak-dye 0.1 from two transcripts. Running the same command again gives this page,
byte for byte.</footer>
</main>
<p class="toast" role="status" aria-live="polite"></p>
<script type="application/json" id="result-json">{data}</script>
<script>{JS}</script>
</body>"""
    return (
        '<!DOCTYPE html>\n<html lang="en">\n<head>\n<meta charset="utf-8">\n'
        '<meta name="viewport" content="width=device-width, initial-scale=1">\n'
        "<title>Open WebUI 0.11.3 and 0.11.4 compared: leak-dye (design mock)</title>\n"
        f"<style>{CSS}</style>\n</head>\n{body}\n</html>\n"
    )


SYMBOLS = (
    '<svg width="0" height="0" style="position:absolute" aria-hidden="true" focusable="false">'
    '<symbol id="s-failed" viewBox="0 0 12 12">'
    '<rect x="1" y="1" width="10" height="10" rx="1.5" fill="currentColor"/></symbol>'
    '<symbol id="s-review" viewBox="0 0 12 12">'
    '<circle cx="6" cy="6" r="4.75" fill="none" stroke="currentColor" stroke-width="1.6"/>'
    '<path d="M6 1.25a4.75 4.75 0 0 1 0 9.5z" fill="currentColor"/></symbol>'
    '<symbol id="s-passed" viewBox="0 0 12 12"><path d="M1.5 6.4l3 3 6-6.8" fill="none" '
    'stroke="currentColor" stroke-width="2.1" stroke-linecap="round" stroke-linejoin="round"/>'
    "</symbol>"
    '<symbol id="s-untested" viewBox="0 0 12 12"><circle cx="6" cy="6" r="4.75" fill="none" '
    'stroke="currentColor" stroke-width="1.5" stroke-dasharray="2.2 1.9"/></symbol></svg>'
)


def main() -> None:
    for r in (leaky(), careful()):
        (HERE / r.file).write_text(page(r), encoding="utf-8")
        print("wrote", r.file)
    (HERE / "report-compare.html").write_text(compare_page(), encoding="utf-8")
    print("wrote report-compare.html")


if __name__ == "__main__":
    main()
