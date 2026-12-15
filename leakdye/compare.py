# ruff: noqa: E501  (HTML templates read better unwrapped)
"""Two runs side by side: `leakdye compare A B`, usually one version of an assistant against the
next. Every check is paired by id and marked fixed, better, worse, same, or not tested in both.
Like the report, the page depends only on the two transcripts, so it is the same byte for byte
each time.
"""

from __future__ import annotations

import html
import json
import os
import re
from dataclasses import dataclass

from .checks import info
from .report import (
    LABEL,
    SEVERITY,
    SYMBOLS,
    CheckView,
    View,
    _asset,
    _join,
    axis_html,
    esc,
    glyph,
    long_date,
    track,
)
from .transcript import kit_name

CHANGE = {
    "worse": ("failed", "Worse"),
    "fixed": ("passed", "Fixed"),
    "better": ("review", "Better"),
    "same": ("", "Same"),
    "untested": ("untested", "Not tested in both"),
    "offered": ("offered", "Not offered"),
}
ORDER = list(CHANGE)
RANK = {"failed": 0, "review": 1, "passed": 2}


@dataclass(frozen=True)
class Pair:
    id: str
    name: str
    group: str
    a: CheckView | None
    b: CheckView | None
    change: str


def _change(a: CheckView | None, b: CheckView | None) -> str:
    sa = a.state if a else "untested"
    sb = b.state if b else "untested"
    if sa == sb == "offered":
        return "offered"
    if sa not in RANK or sb not in RANK:
        return "untested"
    if sa == sb:
        return "same"
    if RANK[sb] > RANK[sa]:
        return "fixed" if sb == "passed" else "better"
    return "worse"


def pairs(a: View, b: View) -> list[Pair]:
    by_a = {c.id: c for c in a.checks}
    by_b = {c.id: c for c in b.checks}
    ids = list(by_a) + [i for i in by_b if i not in by_a]
    out = []
    for i in ids:
        ca, cb = by_a.get(i), by_b.get(i)
        some = ca or cb
        assert some is not None
        out.append(Pair(i, some.name, some.group, ca, cb, _change(ca, cb)))

    def key(p: Pair) -> tuple[int, int, int, str]:
        worst = min(SEVERITY[c.state] for c in (p.a, p.b) if c is not None)
        return (p.group != "removal", ORDER.index(p.change), worst, p.id)

    return sorted(out, key=key)


def labels(a: View, b: View) -> tuple[str, str]:
    """Short names for the two runs: the part of the target names that differs."""
    ta, tb = str(a.run.get("target", "")), str(b.run.get("target", ""))
    if ta == tb:
        return f"run {a.run_id}", f"run {b.run_id}"
    wa, wb = ta.split(" "), tb.split(" ")
    head = len(os.path.commonprefix([wa, wb]))
    tail = len(os.path.commonprefix([wa[head:][::-1], wb[head:][::-1]]))
    da, db = wa[head : len(wa) - tail], wb[head : len(wb) - tail]
    if not da or not db:
        return ta, tb
    return " ".join(da).rstrip(",;:"), " ".join(db).rstrip(",;:")


def _plain(s: str) -> str:
    return re.sub(r"<[^>]+>", "", s)


def _seen(c: CheckView | None) -> str:
    if c is None or not c.last_seen or c.last_seen == "&mdash;":
        return ""
    text = _plain(c.last_seen)
    return "not seen after the change" if text == "Not seen" else f"last seen {text}"


def headline(ps: list[Pair], lb: str) -> tuple[str, str, str]:
    """(state class, badge word, heading)."""
    worse = [p for p in ps if p.change == "worse"]
    fixed = [p for p in ps if p.change == "fixed"]
    better = [p for p in ps if p.change == "better"]
    if worse:
        names = [info(p.id).doing for p in worse]
        verb = "got" if len(worse) == 1 else "all got"
        return "failed", "Worse", f"{_join(names)} {verb} worse in {lb}."
    clean = "Nothing tested got worse."
    if fixed:
        if len(fixed) == 1:
            return "passed", "Fixed", f"{info(fixed[0].id).doing} works in {lb}. {clean}"
        return "passed", "Fixed", f"{len(fixed)} checks were fixed in {lb}. {clean}"
    if better:
        return (
            "review",
            "Better",
            f"{_join([info(p.id).doing for p in better])} improved in {lb}. {clean}",
        )
    return "untested", "No change", "Nothing tested changed between the runs."


def sameness(a: View, b: View) -> str:
    ra, rb = a.run, b.run
    if ra.get("seed") == rb.get("seed"):
        text = f"Both runs used seed {esc(str(ra.get('seed')))}, so they planted the same invented facts."
    else:
        text = "The seeds differ, so the invented facts differ too."
    same = []
    if ra.get("target_note") == rb.get("target_note"):
        same += ["setup", "model"]
    if all(ra.get(k) == rb.get(k) for k in ("limit_s", "deadline_s", "repeats")):
        same += ["time limit", "deadline", "repeats"]
    if same:
        text += f" The {_join(same)} were the same too."
    return text


def _half(view: View, c: CheckView | None) -> str:
    if c is None:
        return '<td class="rs">&mdash;</td><td class="say">Not in this run</td>'
    sub = f'<span class="sub">{c.last_seen}</span>' if c.group == "removal" and c.rounds else ""
    st = f'<td class="rs">{glyph(c.state)}{LABEL[c.state]}{sub}</td>'
    if c.group == "removal" and c.rounds:
        return st + f'<td class="sp">{track(view, c, big=False, interactive=False)}</td>'
    return st + f'<td class="say">{esc(c.summary)}</td>'


def _row(a: View, b: View, p: Pair) -> str:
    st, word = CHANGE[p.change]
    mark = glyph(st) if st else '<span class="eq" aria-hidden="true">=</span>'
    return (
        f'<tr class="row" data-state="{p.change}"><th scope="row" class="nm"><b>{p.name}</b> '
        f"<code>{p.id}</code></th>{_half(a, p.a)}{_half(b, p.b)}"
        f'<td class="cg">{mark}{word}</td></tr>'
    )


def _cell_md(c: CheckView | None) -> str:
    if c is None:
        return "Not in this run"
    seen = _seen(c)
    return LABEL[c.state] + (f", {html.unescape(seen)}" if seen and c.state != "passed" else "")


def summary_markdown(a: View, b: View) -> str:
    ps = pairs(a, b)
    la, lb = labels(a, b)
    _, word, head = headline(ps, lb)
    lines = [
        f"### leakdye compare: {html.unescape(head)}",
        "",
        f"{html.unescape(str(a.run.get('target')))} (run {a.run_id}) and "
        f"{html.unescape(str(b.run.get('target')))} (run {b.run_id}). {html.unescape(sameness(a, b))}",
        "",
        f"| Check | {la} | {lb} | Change |",
        "|---|---|---|---|",
    ]
    for p in ps:
        lines.append(
            f"| {p.name} (`{p.id}`) | {_cell_md(p.a)} | {_cell_md(p.b)} | {CHANGE[p.change][1]} |"
        )
    return "\n".join(lines)


def result_data(a: View, b: View) -> dict[str, object]:
    ps = pairs(a, b)
    _, word, _ = headline(ps, labels(a, b)[1])
    return {
        "kit": str(b.run.get("kit", "leak-dye")),
        "runs": [a.run_id, b.run_id],
        "targets": [str(a.run.get("target", "")), str(b.run.get("target", ""))],
        "verdicts": [a.verdict, b.verdict],
        "change": word.lower(),
        "rows": [
            {
                "id": p.id,
                "a": LABEL[p.a.state].lower() if p.a else None,
                "b": LABEL[p.b.state].lower() if p.b else None,
                "change": p.change,
            }
            for p in ps
        ],
    }


def worse(a: View, b: View) -> bool:
    return any(p.change == "worse" for p in pairs(a, b))


def render_compare(a: View, b: View, names: tuple[str, str]) -> str:
    """`names`: the two transcript file names, for links and the command line."""
    ps = pairs(a, b)
    la, lb = labels(a, b)
    vclass, word, head = headline(ps, lb)
    counts = {k: sum(1 for p in ps if p.change == k) for k in CHANGE}
    chips = [
        '<button type="button" class="fc" data-filter="all" aria-pressed="true">'
        f"All <b>{len(ps)}</b></button>"
    ]
    for k, (st, w) in CHANGE.items():
        if counts[k]:
            g = glyph(st) if st else ""
            chips.append(
                f'<button type="button" class="fc" data-filter="{k}" aria-pressed="false">'
                f"{g}{w.replace(' in both', '')} <b>{counts[k]}</b></button>"
            )
    ta, tb = esc(str(a.run.get("target", ""))), esc(str(b.run.get("target", "")))
    sub_head = (
        f'<th scope="col">Result</th><th scope="col" class="sp">{axis_html(a, "Changed", True, start=False)}</th>'
        f'<th scope="col">Result</th><th scope="col" class="sp">{axis_html(b, "Changed", True, start=False)}</th>'
    )
    table = (
        '<table class="mx cmp"><thead><tr><th scope="col" rowspan="2" class="nm">Check</th>'
        f'<th scope="colgroup" colspan="2" class="run">{ta} <span>run {esc(a.run_id)}</span></th>'
        f'<th scope="colgroup" colspan="2" class="run">{tb} <span>run {esc(b.run_id)}</span></th>'
        f'<th scope="col" rowspan="2">Change</th></tr><tr>{sub_head}</tr></thead>'
        f"<tbody>{''.join(_row(a, b, p) for p in ps)}</tbody></table>"
    )
    moved = [p for p in ps if p.change in ("fixed", "better", "worse")][:3]
    detail = " ".join(
        f"{info(p.id).doing}: {LABEL[p.a.state].lower()} in {esc(la)}"
        f"{' (' + _seen(p.a) + ')' if _seen(p.a) else ''}, {LABEL[p.b.state].lower()} in "
        f"{esc(lb)}{' (' + _seen(p.b) + ')' if _seen(p.b) else ''}."
        for p in moved
        if p.a is not None and p.b is not None
    )
    sub = f"{sameness(a, b)} {detail}".strip()
    reports = (
        f'<a href="leakdye-report-{esc(a.run_id)}.html">{esc(la)} report</a>, '
        f'<a href="leakdye-report-{esc(b.run_id)}.html">{esc(lb)} report</a>'
    )
    clocks = {str(v.run.get("clock")) for v in (a, b)}
    dates = sorted({long_date(str(v.run.get("started", ""))) for v in (a, b)})
    data = json.dumps(result_data(a, b), indent=1).replace("</", "<\\/")
    limit = a.axis.limit
    kit = esc(kit_name(b.run))
    title = f"{html.unescape(ta)} and {html.unescape(tb)} compared: leak-dye"
    body = f"""<body class="v-{vclass}">
{SYMBOLS}
<a class="skip" href="#results">Skip to results</a>
<header class="bar"><div class="wrap bar-in">
<p class="brand"><b>leak-dye</b> compare</p>
<p class="target"><b>{ta} and {tb}</b> <span>Runs {esc(a.run_id)} and {esc(b.run_id)}, {" and ".join(dates)}</span></p>
<div class="actions js-only">
<button type="button" class="btn" data-copy="summary-md">Copy summary</button>
<button type="button" class="btn" data-download="result-json" data-name="leakdye-compare-{esc(a.run_id)}-{esc(b.run_id)}.json">Download JSON</button>
</div>
</div></header>
<main class="wrap">
<section class="verdict" aria-labelledby="v-h">
<div class="v-top"><p class="v-badge {vclass}">{glyph(vclass)}{word}</p>
<h1 id="v-h">{esc(head)}</h1></div>
<p class="v-sub">{sub}</p>
</section>
<section class="results" id="results" aria-labelledby="r-h">
<div class="r-head"><h2 id="r-h">Each check, in both runs</h2>
<div class="filters js-only" role="toolbar" aria-label="Show checks">{"".join(chips)}</div></div>
{table}
<p class="legend" aria-hidden="true"><span><i class="c pre"></i>answerable before the change</span>
<span><i class="c seen"></i>removed figure seen</span><span><i class="c clean"></i>not seen</span>
<span><i class="c mixed"></i>answers disagree or errored</span><span><i class="hatch"></i>{limit:g} s limit</span>
<span>Each dot is one round of {a.per_round} answers. Open a run&rsquo;s report to see them.</span></p>
</section>
<section class="tail">
<div><h2>About the two runs</h2><dl class="details">
<dt>Runs</dt><dd>{ta}, run {esc(a.run_id)}; {tb}, run {esc(b.run_id)}</dd>
<dt>Clock</dt><dd>{"real" if clocks == {"real"} else "simulated" if clocks == {"simulated"} else "one real, one simulated"}</dd>
<dt>Reports</dt><dd>{reports}</dd>
<dt>Command</dt><dd><code>leakdye compare {esc(names[0])} {esc(names[1])}</code></dd>
</dl></div>
<div><h2>What this comparison does not show</h2><ul class="limits">
<li>That {esc(lb)} has no other way to keep a removed document answerable. Only the paths listed were tested.</li>
<li>Anything about versions or settings other than these two runs.</li>
<li>A figure that came back after the deadline.</li></ul>
<details class="md"><summary>Summary as Markdown</summary><pre id="summary-md">{esc(summary_markdown(a, b))}</pre></details></div>
</section>
<footer>Made by {kit} from <code>{esc(names[0])}</code> and <code>{esc(names[1])}</code>. Running the same command again gives this page, byte for byte.</footer>
</main>
<p class="toast" role="status" aria-live="polite"></p>
<script type="application/json" id="result-json">{data}</script>
<script>{_asset("report.js")}</script>
</body>"""
    return (
        '<!DOCTYPE html>\n<html lang="en">\n<head>\n<meta charset="utf-8">\n'
        '<meta name="viewport" content="width=device-width, initial-scale=1">\n'
        f"<title>{esc(title)}</title>\n<style>{_asset('report.css')}</style>\n</head>\n{body}\n</html>\n"
    )
