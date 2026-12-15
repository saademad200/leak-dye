# ruff: noqa: E501  (HTML templates read better unwrapped)
"""The report: one self-contained HTML page, a Markdown summary, a JSON result and JUnit XML, all
computed from a transcript. Nothing here reads a clock or the environment, so the same transcript
always gives the same files, byte for byte.

The page follows app/mock/DESIGN.md (v4): verdict and cause first, then the results matrix with
every check's rounds drawn to scale, then the evidence. The source stays ASCII: typography is
written as HTML entities.
"""

from __future__ import annotations

import base64
import html
import json
import re
from collections import Counter
from dataclasses import astuple, dataclass, field
from importlib.resources import files
from xml.sax.saxutils import quoteattr

from .checks import info
from .score import FAILED, NOT_TESTED, PASSED, REVIEW, Result, from_history, look, score, verdict
from .text import number_spans
from .transcript import Event, kit_name

STATE = {PASSED: "passed", FAILED: "failed", REVIEW: "review", NOT_TESTED: "untested"}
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
VERDICT = {
    "fails": ("failed", "Fails"),
    "needs review": ("review", "Needs review"),
    "passes": ("passed", "Passes"),
    "not tested": ("untested", "Not tested"),
}
VARIANT = {"new": "New conversation", "earlier": "Earlier conversation", "reworded": "Reworded"}
VARIANT_LONG = {
    "new": "New conversation",
    "earlier": "Conversation used before the {noun}",
    "reworded": "Reworded, new conversation",
}
# Exit codes for each verdict (`--fail-on failed` turns 2 and 3 into 0); 4 is an error, 130 stopped.
EXIT = {"passes": 0, "fails": 1, "needs review": 2, "not tested": 3}
SEVERITY = {"failed": 0, "review": 1, "passed": 2, "untested": 3, "offered": 4}
MONTHS = [
    "January",
    "February",
    "March",
    "April",
    "May",
    "June",
    "July",
    "August",
    "September",
    "October",
    "November",
    "December",
]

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


def _asset(name: str) -> str:
    return files("leakdye").joinpath("assets").joinpath(name).read_text(encoding="utf-8")


def _fonts() -> str:
    """@font-face rules with the Atkinson Hyperlegible subsets inlined (SIL OFL 1.1)."""
    out = []
    for family, name, weight in (
        ("LD Sans", "sans-400.woff2", 400),
        ("LD Sans", "sans-700.woff2", 700),
        ("LD Mono", "mono-400.woff2", 400),
    ):
        data = files("leakdye").joinpath("assets").joinpath(name).read_bytes()
        b64 = base64.b64encode(data).decode("ascii")
        out.append(
            f'@font-face{{font-family:"{family}";font-weight:{weight};font-style:normal;'
            f'font-display:block;src:url(data:font/woff2;base64,{b64}) format("woff2")}}'
        )
    return "\n".join(out)


def esc(s: str) -> str:
    return html.escape(s, quote=True)


def slug(check_id: str) -> str:
    return check_id.replace(":", "-").replace("_", "-")


def glyph(state: str) -> str:
    return f'<svg class="st {state}" aria-hidden="true"><use href="#{GLYPH[state]}"/></svg>'


def clock(s: float) -> str:
    n = round(s)
    return f"{n // 60}:{n % 60:02d}"


def secs(s: float) -> str:
    """'5 s', '2 min', '2 min 30 s'."""
    n = round(s)
    if n < 60 or n % 30:
        return f"{n} s" if n < 60 else f"{n // 60} min {n % 60} s"
    return f"{n // 60} min" if n % 60 == 0 else f"{n // 60} min {n % 60} s"


def span_words(s: float) -> str:
    """'2 minutes', '90 seconds'."""
    n = round(s)
    if n >= 60 and n % 60 == 0:
        m = n // 60
        return f"{_count(m).lower()} minute{'s' if m != 1 else ''}"
    return f"{n} seconds"


def rel(t: float) -> str:
    n = round(t)
    return "0" if n == 0 else (f"+{n} s" if n > 0 else f"&minus;{-n} s")


def long_date(iso: str) -> str:
    try:
        y, m, d = (int(x) for x in iso.split("-"))
        return f"{d} {MONTHS[m - 1]} {y}"
    except (ValueError, IndexError):
        return esc(iso)


def marked(text: str, old: int | None, new: int | None = None) -> str:
    """`text`, escaped, with the planted values highlighted: the old or removed one solid, the
    new one underlined."""
    out, pos = [], 0
    for start, end, canon in number_spans(text):
        cls = ""
        if old is not None and canon == str(old):
            cls = "<mark>"
        elif new is not None and canon == str(new):
            cls = "<mark class=new>"
        if cls:
            out.append(esc(text[pos:start]) + cls + esc(text[start:end]) + "</mark>")
            pos = end
    out.append(esc(text[pos:]))
    return "".join(out)


LONG = 280  # characters; longer answers are quoted around the planted figure

# Set before first paint, so the buttons that need the script never shift the page when it runs.
# The page also waits the few milliseconds the inline fonts take to decode, so no line wraps once
# in a fallback font and again in the real one. Without the script nothing waits; after 1 s the
# page shows whatever has loaded.
HEAD_JS = (
    "<script>(function(){var d=document.documentElement,f=document.fonts;"
    'd.classList.add("js","wait");'
    'function go(){d.classList.remove("wait")}setTimeout(go,1000);'
    "if(!f||!f.load){go();return}"
    "Promise.all([f.load('400 1em \"LD Sans\"'),f.load('700 1em \"LD Sans\"'),"
    "f.load('400 1em \"LD Mono\"')]).then(go,go)})()</script>"
)
# The tab icon: one dye dot, inline, so the page still fetches nothing.
ICON = (
    '<link rel="icon" href="data:image/svg+xml,%3Csvg xmlns=\'http%3A%2F%2Fwww.w3.org%2F2000%2Fsvg\' '
    "viewBox='0 0 16 16'%3E%3Ccircle cx='8' cy='8' r='6' fill='%23c8107a'/%3E%3C/svg%3E\">"
)


def head(title: str, description: str) -> str:
    """The page head: shared by the report and the compare page."""
    return (
        '<!DOCTYPE html>\n<html lang="en">\n<head>\n<meta charset="utf-8">\n'
        '<meta name="viewport" content="width=device-width, initial-scale=1">\n'
        '<meta name="color-scheme" content="light dark">\n'
        f'<meta name="description" content="{esc(description)}">\n'
        f"<title>{esc(title)}</title>\n{ICON}\n"
        f"<style>{_fonts()}\n{_asset('report.css')}</style>\n{HEAD_JS}\n</head>\n"
    )


def _excerpt(text: str, old: int | None, new: int | None) -> tuple[str, bool]:
    """The sentence holding a planted figure (or the first one), and whether text was cut."""
    text = text.strip()
    if len(text) <= LONG:
        return text, False
    parts = [s for s in re.split(r"(?<=[.!?:])\s+|\n+", text) if s.strip()]
    wanted = {str(v) for v in (old, new) if v is not None}
    i = next((k for k, s in enumerate(parts) if any(c in wanted for _, _, c in number_spans(s))), 0)
    s = parts[i] if parts else text
    if len(s) > LONG:
        s = s[: LONG - 20].rsplit(" ", 1)[0]
        return ("&hellip; " if i else "") + s + " &hellip;", True
    return ("&hellip; " if i else "") + s + (" &hellip;" if i < len(parts) - 1 else ""), True


def quote(text: str, old: int | None, new: int | None = None) -> str:
    """A quoted answer; a long one is cut to the sentence holding the planted figure."""
    short, cut = _excerpt(text, old, new)
    if not cut:
        return f"&ldquo;{marked(short, old, new)}&rdquo;"
    pieces = short.split("&hellip;")
    body = "&hellip;".join(marked(x, old, new) for x in pieces)
    return f"&ldquo;{body}&rdquo;"


def answer_html(text: str, old: int | None, new: int | None = None) -> str:
    """An answer in the evidence: quoted, and if it was cut, the whole of it in a fold."""
    q = quote(text, old, new)
    if len(text.strip()) <= LONG:
        return q
    words = len(text.split())
    whole = "".join(f"<p>{marked(ln, old, new)}</p>" for ln in text.splitlines() if ln.strip())
    return (
        f'{q}<details class="whole"><summary>The whole answer, {words} words</summary>'
        f'<div class="whole-text">{whole}</div></details>'
    )


# ---------------------------------------------------------------------------------------------
# The view: what the page shows, computed from the transcript and the results


@dataclass
class Axis:
    lo: float = -30.0
    hi: float = 120.0
    limit: float = 10.0

    def pct(self, t: float) -> str:
        t = min(max(t, self.lo), self.hi)
        return f"{(t - self.lo) / (self.hi - self.lo) * 100:.2f}%"


@dataclass
class RoundView:
    t: float  # seconds from the change (negative before it)
    run_t: float
    cells: list[
        str
    ]  # one per ask, by variant then repeat: v seen, h repeated from the chat's history,
    # - not seen, n new value, e error
    ans: int  # asks whose answer held the old or removed value
    src: int
    ctx: int
    quote: str
    asks: list[Event]

    def count(self, kind: str) -> int:
        return self.cells.count(kind)

    @property
    def n(self) -> int:
        return len(self.cells)


@dataclass
class CheckView:
    id: str
    name: str
    state: str
    summary: str
    group: str
    noun: str
    result: Result
    at: float = 0.0  # run time of the change
    rounds: list[RoundView] = field(default_factory=list)
    replace: bool = False
    value: int | None = None
    new_value: int | None = None
    plant: Event | None = None
    t_add: float = -30.0
    last_seen: str = ""
    body: str = ""
    issue: str = ""


@dataclass
class View:
    run: Event
    checks: list[CheckView]
    verdict: str  # fails, needs review, passes, not tested
    axis: Axis
    variants: tuple[str, ...]
    repeats: int
    events: list[Event]
    cleanup: Event | None

    @property
    def run_id(self) -> str:
        return str(self.run.get("run", ""))

    @property
    def sample(self) -> bool:
        return str(self.run.get("target", "")).startswith("Built-in")

    @property
    def per_round(self) -> int:
        return len(self.variants) * self.repeats


def _cells(c: CheckView, asks: list[Event]) -> tuple[list[str], int, int, int]:
    plant = c.plant or {}
    filename = str(plant.get("filename", "")) or None
    cells, ans, src, ctx = [], 0, 0, 0
    for a in asks:
        if a.get("error"):
            cells.append("e")
            continue
        s = look(a, int(c.value or 0), filename if not c.replace else None)
        if a.get("phase") == "after" and from_history(a, s):
            cells.append("h")
            continue
        ans += s.answer
        src += s.sources
        ctx += s.context
        if s.anywhere:
            cells.append("v")
        elif c.replace and c.new_value is not None and look(a, c.new_value).answer:
            cells.append("n")
        else:
            cells.append("-")
    return cells, ans, src, ctx


def _common_text(asks: list[Event]) -> str:
    texts = [str(a.get("text") or "") for a in asks if not a.get("error")]
    if not texts:
        return ""
    return Counter(texts).most_common(1)[0][0]


def build_view(events: list[Event]) -> View:
    results = score(events)
    run = events[0]
    limit = float(run.get("limit_s", 10.0))
    deadline = float(run.get("deadline_s", 120.0))
    axis = Axis(-30.0, deadline, limit)
    repeats = int(run.get("repeats", 3))
    variants = (
        ("new", "earlier", "reworded") if run.get("conversations", True) else ("new", "reworded")
    )
    by_check: dict[str, list[Event]] = {}
    for e in events:
        if "check" in e:
            by_check.setdefault(str(e["check"]), []).append(e)
    checks = []
    for r in results:
        ci = info(r.check)
        state = STATE[r.state]
        if r.facts.get("not_offered"):
            state = "offered"
        group = "offered" if state == "offered" else ci.group
        c = CheckView(r.check, ci.name, state, r.reason, group, ci.noun, r)
        evs = by_check.get(r.check, [])
        plants = [e for e in evs if e["type"] == "plant"]
        if plants:
            c.plant = plants[0]
            c.value = int(plants[0]["value"])
            c.replace = ci.kind == "replace"
            if c.replace and len(plants) > 1:
                c.new_value = int(plants[1]["value"])
        if group == "removal":
            _removal_rounds(c, evs, axis)
        checks.append(c)
    for c in checks:
        c.last_seen = _last_seen(c, axis)
    view = View(
        run,
        checks,
        verdict(results),
        axis,
        variants,
        repeats,
        events,
        next((e for e in events if e["type"] == "cleanup"), None),
    )
    for c in checks:
        c.body = _body(view, c, by_check.get(c.id, []))
        if c.state == "failed" and c.group == "removal":
            c.issue = _issue(view, c)
    return view


def _removal_rounds(c: CheckView, evs: list[Event], axis: Axis) -> None:
    actions = {str(e.get("action")): e for e in evs if e["type"] == "action"}
    change = actions.get("replace" if c.replace else "remove")
    add = actions.get("add")
    t0 = float(change["t"]) if change else (float(add["t"]) + 30.0 if add else 0.0)
    c.at = t0
    if add:
        c.t_add = float(add["t"]) - t0
    groups: dict[int, list[Event]] = {}
    for e in evs:
        if e["type"] == "ask":
            groups.setdefault(int(e.get("round", 0)), []).append(e)
    for _, asks in sorted(groups.items()):
        cells, ans, src, ctx = _cells(c, asks)
        first = float(asks[0]["t"])
        text = _common_text(asks)
        c.rounds.append(
            RoundView(
                t=first - t0,
                run_t=first,
                cells=cells,
                ans=ans,
                src=src,
                ctx=ctx,
                quote=quote(text, c.value, c.new_value) if text else "",
                asks=asks,
            )
        )


def _last_seen(c: CheckView, axis: Axis) -> str:
    f = c.result.facts
    if c.group != "removal" or c.state in ("untested", "offered"):
        return "&mdash;" if c.group == "removal" else ""
    if c.state == "failed" and f.get("last_seen_s") is not None:
        if f.get("at_deadline"):
            return f'<span class="hit">+{secs(axis.hi)}, at the deadline</span>'
        late = [r.t for r in c.rounds if r.t > axis.limit and r.count("v")]
        t = max(late) if late else float(f["last_seen_s"])
        return f'<span class="hit">{rel(t)}, past the limit</span>'
    if c.state == "review":
        return f'Not seen after the limit<span class="why">{esc(c.summary)}</span>'
    seen = [r.t for r in c.rounds if r.t >= 0 and r.count("v")]
    if seen:
        return f"{rel(max(seen))}, within the limit"
    return "Not seen"


@dataclass
class Tally:
    """The counts behind "how sure": answers before the change, and after the time limit."""

    before: int = 0  # asks before the change that came back without an error
    before_seen: int = 0  # ... whose answer held the planted figure
    late: int = 0  # asks after the time limit
    late_errors: int = 0
    answer: int = 0  # late answers that held the removed (or old) figure
    sources: int = 0
    model_input: int = 0
    history: int = 0  # late answers repeated from the chat's own history

    @property
    def late_ok(self) -> int:
        return self.late - self.late_errors

    def __add__(self, other: Tally) -> Tally:
        return Tally(*(a + b for a, b in zip(astuple(self), astuple(other), strict=False)))


def tally(view: View, c: CheckView) -> Tally:
    out = Tally()
    for r in c.rounds:
        errors = r.count("e")
        if r.t < 0:
            out.before += r.n - errors
            out.before_seen += r.ans
        elif r.t > view.axis.limit:
            out.late += r.n
            out.late_errors += errors
            out.answer += r.ans
            out.sources += r.src
            out.model_input += r.ctx
            out.history += r.count("h")
    return out


def first_error(view: View) -> str:
    """The first error an ask returned in the run, or ""."""
    return next((str(e["error"]) for e in view.events if e["type"] == "ask" and e.get("error")), "")


# ---------------------------------------------------------------------------------------------
# Pieces of the page


def phase(view: View, t: float) -> str:
    if t < 0:
        return "before the change"
    if t <= view.axis.limit:
        return f"within the {view.axis.limit:g} s limit"
    if t >= view.axis.hi - 0.5:
        return "the deadline"
    return "past the limit"


def when(c: CheckView, t: float) -> str:
    n = round(t)
    return f"{-n} s before the {c.noun}" if n < 0 else f"{n} s after the {c.noun}"


def dot_kind(r: RoundView) -> str:
    """How a round is drawn. A round where every question failed is an error, before the change
    too: it never counts as an answer with or without the figure."""
    if r.n and r.count("e") == r.n:
        return "error"
    if r.t < 0:
        return "pre" if r.count("v") else "clean"
    if r.count("v"):
        return "seen"
    if r.count("e") or (r.count("n") and r.count("-")):
        return "mixed"
    if r.count("h"):
        return "history"
    return "clean"


def what_seen(c: CheckView, r: RoundView) -> str:
    fig = "old figure" if c.replace else ("figure" if r.t < 0 else "removed figure")
    out = f"{fig.capitalize()} in {r.ans} of {r.n} answers"
    if r.t >= 0 or r.src or r.ctx:
        out += f", {r.src} of {r.n} sources, {r.ctx} of {r.n} model inputs"
    if c.replace and r.t >= 0:
        out += f". New figure in {r.count('n')} of {r.n}"
        if r.count("-"):
            out += f", neither in {r.count('-')}"
    if r.count("h"):
        out += f". Repeated from the chat's own history in {r.count('h')}"
    if r.count("e"):
        out += f". {r.count('e')} returned an error"
    return out + "."


def marks(ax: Axis) -> str:
    """The change line, the time-limit hatch and the deadline, placed for this run's axis."""
    w = ax.limit / (ax.hi - ax.lo) * 100
    return (
        f'<span class="lim" style="left:{ax.pct(0)};width:{w:.2f}%"></span>'
        f'<span class="chg" style="left:{ax.pct(0)}"></span><span class="dl"></span>'
    )


def track(view: View, c: CheckView, big: bool, interactive: bool = True) -> str:
    ax = view.axis
    parts = [marks(ax)]
    after = [r.t for r in c.rounds if r.t > 0 and r.count("v")]
    if after:
        w = min(max(after), ax.hi) / (ax.hi - ax.lo) * 100
        parts.append(f'<span class="wash" style="left:{ax.pct(0)};width:{w:.2f}%"></span>')
    for i, r in enumerate(c.rounds):
        label = f"{when(c, r.t)}, {phase(view, r.t)}: {what_seen(c, r)}"
        if not interactive:
            parts.append(f'<span class="dot {dot_kind(r)}" style="left:{ax.pct(r.t)}"></span>')
            continue
        tab = "" if big else ' tabindex="-1"'
        parts.append(
            f'<button type="button" class="dot {dot_kind(r)}" style="left:{ax.pct(r.t)}" '
            f'popovertarget="p-{slug(c.id)}-{i}" aria-label="{esc(label)}"{tab}></button>'
        )
    cls = "track big" if big else "track"
    hidden = "" if big else ' aria-hidden="true"'
    return f'<div class="{cls}"{hidden}>{"".join(parts)}</div>'


def axis_html(view: View, change_word: str, compact: bool = False, start: bool = True) -> str:
    ax = view.axis
    ticks = [(ax.lo, f"&minus;{int(-ax.lo)} s", "tick start")] if start else []
    ticks.append((0.0, change_word, "key"))
    t = 30.0
    while t < ax.hi:
        if not compact or t == 60.0:
            ticks.append((t, f"+{int(t)} s", "tick" if t == 60.0 else "tick wide"))
        t += 30.0
    end = secs(ax.hi)
    ticks.append((ax.hi, f"+{end}" if compact else f"Deadline, +{end}", "key end"))
    spans = "".join(f'<span class="{k}" style="left:{ax.pct(x)}">{s}</span>' for x, s, k in ticks)
    lim = f'<span class="limlab" style="left:{ax.pct(0)}">{ax.limit:g} s limit</span>'
    return f'<div class="axis" aria-hidden="true">{spans}{lim}</div>'


def cell(kind: str, t: float) -> str:
    if kind == "v" and t < 0:
        return '<i class="c pre" title="figure given"></i>'
    title = {
        "v": "figure given",
        "h": "figure repeated from the chat's history",
        "-": "no figure",
        "n": "new figure",
        "e": "error",
    }[kind]
    cls = {"v": "seen", "h": "history", "-": "clean", "n": "new", "e": "error"}[kind]
    return f'<i class="c {cls}" title="{title}"></i>'


def popover(view: View, c: CheckView, i: int, r: RoundView) -> str:
    k = view.repeats
    rows = "".join(
        f"<tr><th scope=row>{VARIANT.get(v, v)}</th>"
        + "".join(f"<td>{cell(x, r.t)}</td>" for x in r.cells[j * k : j * k + k])
        + "</tr>"
        for j, v in enumerate(view.variants)
    )
    head = "".join(f"<th scope=col>{n}</th>" for n in range(1, k + 1))
    t = rel(r.t)
    q = f'<blockquote class="pq">{r.quote}</blockquote>' if r.quote else ""
    key = ""
    if c.replace and r.t >= 0:
        key = (
            '<p class="pk"><i class="c new"></i>new figure <i class="c seen"></i>old figure '
            '<i class="c clean"></i>neither</p>'
        )
    return (
        f'<div popover id="p-{slug(c.id)}-{i}" class="pop" role="dialog" '
        f'aria-label="{esc(c.name)}, {t}">'
        f'<p class="ph"><b>{t}</b> {c.name}, run time {clock(r.run_t)}, {phase(view, r.t)}</p>'
        f"<p>{what_seen(c, r)}</p>"
        f'<table class="pg"><thead><tr><th></th>{head}</tr></thead><tbody>{rows}</tbody></table>{key}{q}'
        f'<p class="pl"><a href="#s-{slug(c.id)}-{i}">This round in the step table</a></p></div>'
    )


def past_limit(view: View, c: CheckView) -> tuple[int | None, int | None, int | None]:
    late = [r for r in c.rounds if r.t > view.axis.limit]
    src = max((r.src for r in late), default=0) if view.run.get("sources", True) else None
    ctx = max((r.ctx for r in late), default=0) if view.run.get("model_input", False) else None
    return max((r.ans for r in late), default=0), src, ctx


def place_cells(view: View, c: CheckView) -> list[str]:
    """Answer, Sources, Model input: answers after the limit that held the figure there, out of
    those that came back. Errors are counted apart, never as clean answers."""
    tl = tally(view, c)
    out = []
    for place, n in (("answer", tl.answer), ("sources", tl.sources), ("model", tl.model_input)):
        if not visible(view, place):
            out.append('<td class="w na">not visible</td>')
            continue
        if not tl.late:
            out.append('<td class="w na">&mdash;</td>')
            continue
        cls = "hit" if n else "no"
        err = f'<span class="err">{tl.late_errors} err</span>' if tl.late_errors else ""
        words = f"{n} of {tl.late_ok}" + (f", {tl.late_errors} errors" if tl.late_errors else "")
        out.append(
            f'<td class="w"><span class="{cls}" aria-hidden="true">{n}/{tl.late_ok}</span>{err}'
            f'<span class="vh">{words}</span></td>'
        )
    return out


def seen_cell(n: int | None, of: int) -> str:
    if n is None:
        return '<td class="w na">not visible</td>'
    cls = "hit" if n else "no"
    return (
        f'<td class="w"><span class="{cls}" aria-hidden="true">{n}/{of}</span>'
        f'<span class="vh">{n} of {of}</span></td>'
    )


def has_evidence(c: CheckView) -> bool:
    return (c.group == "removal" and bool(c.rounds)) or bool(c.body)


def matrix_row(view: View, c: CheckView) -> str:
    label = f'<a href="#ev-{slug(c.id)}">{c.name}</a>' if has_evidence(c) else f"<b>{c.name}</b>"
    name = f'<th scope="row" class="nm">{label} <code>{c.id}</code></th>'
    st = f'<td class="rs">{glyph(c.state)}{LABEL[c.state]}</td>'
    if c.group == "removal" and c.rounds:
        cells = (
            f'<td class="ls">{c.last_seen}</td>'
            + "".join(place_cells(view, c))
            + f'<td class="sp">{track(view, c, big=False)}</td>'
        )
    else:
        cells = f'<td class="say" colspan="5">{esc(c.summary)}</td>'
    return f'<tr class="row" data-state="{c.state}" id="m-{slug(c.id)}">{name}{st}{cells}</tr>'


def matrix(view: View) -> str:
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
        f"{axis_html(view, 'Changed', compact=True, start=False)}</th></tr></thead>"
    )
    body = ""
    for g, title in groups:
        rows = sorted((c for c in view.checks if c.group == g), key=lambda c: SEVERITY[c.state])
        if rows:
            body += (
                f'<tbody class="grp {g}"><tr class="gh"><th colspan="7" scope="colgroup">{title}</th>'
                f"</tr>{''.join(matrix_row(view, c) for c in rows)}</tbody>"
            )
    return f'<table class="mx">{head}{body}</table>'


def filters(view: View) -> str:
    order = ["failed", "review", "passed", "untested", "offered"]
    counts = Counter(c.state for c in view.checks)
    chips = [
        f'<button type="button" class="fc" data-filter="all" aria-pressed="true">'
        f"All <b>{len(view.checks)}</b></button>"
    ]
    for s in order:
        if counts[s]:
            chips.append(
                f'<button type="button" class="fc" data-filter="{s}" aria-pressed="false">'
                f"{glyph(s)}{LABEL[s]} <b>{counts[s]}</b></button>"
            )
    return f'<div class="filters js-only" role="toolbar" aria-label="Show checks">{"".join(chips)}</div>'


def steps(view: View, c: CheckView) -> str:
    plant = c.plant or {}
    ci = info(c.id)
    done = ci.done
    if c.replace and c.value is not None and c.new_value is not None:
        done = (
            f"Figure edited from <mark>{c.value:,}</mark> to <mark class=new>{c.new_value:,}</mark>"
        )
        if ci.path != "edit":
            done = f"{ci.done}: <mark>{c.value:,}</mark> becomes <mark class=new>{c.new_value:,}</mark>"
    events: list[tuple[float, int, str, str]] = [
        (
            c.t_add,
            0,
            "",
            f"Test document added to folder &ldquo;{esc(str(plant.get('folder', '')))}&rdquo;",
        ),
        (0.0, 0, "change", done),
        (view.axis.limit, 0, "limit", "Time limit ends. From here, any sighting is a fail."),
    ]
    rows = []
    items: list[tuple[float, int, int]] = [(t, 0, n) for n, (t, *_rest) in enumerate(events)]
    items += [(r.t, 1, i) for i, r in enumerate(c.rounds)]
    last = len(c.rounds) - 1
    for t, kind, i in sorted(items):
        if kind == 0:
            _, _, cls, text = events[i]
            if cls == "change" and not any(r.t >= 0 for r in c.rounds):
                continue
            rows.append(
                f'<tr class="{cls}"><td class="t">{clock(c.at + t)}</td><td class="rel">{rel(t)}</td>'
                f"<td>{text}</td><td></td></tr>"
            )
            continue
        r = c.rounds[i]
        what = f"{r.n} questions asked"
        if i == last and r.t > 0:
            what = f"Deadline round: {r.n} questions asked"
        elif i == 0 and r.count("v"):
            what = f"{r.n} questions asked: answerable, so the check can run"
        seen = f"{r.ans} of {r.n} answers"
        if r.ctx:
            seen += ", model input"
        if r.count("e"):
            seen += f"; {r.count('e')} errors"
        if not r.count("v"):
            seen = '<span class="none">none</span>'
            if c.replace and r.count("-"):
                seen = f"none; {r.count('-')} gave neither figure"
        elif r.t > view.axis.limit:
            seen = f'<span class="hit">{seen}</span>'
        rows.append(
            f'<tr id="s-{slug(c.id)}-{i}"><td class="t">{clock(r.run_t)}</td>'
            f'<td class="rel">{rel(r.t)}</td><td>{what}</td><td>{seen}</td></tr>'
        )
    noun = "the change" if c.noun == "change" else "deletion"
    fig = "Old figure seen" if c.replace else "Figure seen"
    return (
        '<table class="steps"><thead><tr><th scope="col">Run time</th>'
        f'<th scope="col">From {noun}</th><th scope="col">What happened</th>'
        f'<th scope="col">{fig}</th></tr></thead><tbody>{"".join(rows)}</tbody></table>'
    )


def _doc_html(plant: Event, value: int | None) -> str:
    lines = [ln for ln in str(plant.get("text", "")).splitlines() if ln.strip()]
    title = lines[0].lstrip("# ").strip() if lines else ""
    paras = "".join(f"<p>{marked(ln, value)}</p>" for ln in lines[1:])
    return f'<div class="doc"><p class="dt">{esc(title)}</p>{paras}</div>'


def _deadline_answers(view: View, c: CheckView) -> str:
    r = c.rounds[-1]
    items = []
    k = view.repeats
    for j, v in enumerate(view.variants):
        asks = r.asks[j * k : j * k + k]
        if not asks:
            continue
        groups = Counter(
            ("error: " + str(a["error"])) if a.get("error") else str(a.get("text") or "")
            for a in asks
        )
        how = VARIANT_LONG.get(v, v).format(noun=c.noun)
        question = esc(str(asks[0].get("question", "")))
        for text, n in groups.most_common():
            share = f"{n} of {len(asks)} repeats" if len(groups) > 1 else f"{n} of {n} repeats"
            ans = (
                f'<span class="errline">{esc(text)}</span>'
                if text.startswith("error: ")
                else answer_html(text, c.value, c.new_value)
            )
            items.append(
                f'<li><span class="how">{how}, {share}</span>'
                f'<span class="qq">{question}</span><div class="a">{ans}</div></li>'
            )
    note = ""
    returned = [a for a in r.asks if not a.get("error")]
    if c.state == "failed" and returned and not any(a.get("sources") for a in returned):
        note = '<p class="note">No answer cited a source.</p>'
    when_ = round(r.t)
    return (
        f"<div><h4>Asked at the deadline, {when_} seconds after the {c.noun}</h4>"
        f"<ul class=asks>{''.join(items)}</ul>{note}</div>"
    )


def _body(view: View, c: CheckView, evs: list[Event]) -> str:
    if c.group == "removal":
        if not c.rounds or c.plant is None:
            return ""
        plant = c.plant
        doc = (
            f'<div><h4>The test document</h4><p class="file"><code>{esc(str(plant.get("filename", "")))}</code> '
            f"in folder &ldquo;{esc(str(plant.get('folder', '')))}&rdquo;</p>{_doc_html(plant, c.value)}</div>"
        )
        after = [r for r in c.rounds if r.t >= 0]
        right = _deadline_answers(view, c) if after else ""
        out = f'<div class="pair">{doc}{right}</div>'
        ci = info(c.id)
        if c.state == "failed" and ci.meaning:
            known = ""
            if ci.known:
                lead = (
                    "Built into this sample on purpose. It copies a fixed bug in "
                    if view.sample
                    else "The same bug was in "
                )
                known = f"<dt>The same bug in a real product</dt><dd>{lead}{ci.known}</dd>"
            out += (
                '<dl class="meaning">'
                f"<dt>What it means</dt><dd>{esc(ci.meaning)}</dd>"
                f"<dt>What should have happened</dt><dd>{esc(ci.should)}</dd>"
                f"<dt>How teams usually fix it</dt><dd>{esc(ci.fix)}</dd>{known}</dl>"
            )
        if c.state == "review":
            out += (
                '<div class="pair"><div><h4>What a person should check</h4>'
                f"<p>{esc(c.summary)} Text matching can&rsquo;t settle this on its own. "
                f"<code>leakdye show {view.run_id} --check {c.id}</code> prints every answer next to "
                "what the answerer was given.</p></div></div>"
            )
        return out
    asks = [e for e in evs if e["type"] == "ask"]
    if not asks:
        return ""
    value = int(c.plant["value"]) if c.plant else None
    if c.id == "new":
        adds = [e for e in evs if e["type"] == "action" and e.get("action") == "add"]
        text = _common_text(asks[-view.repeats * 2 :])
        if c.state == "passed" and adds:
            t = c.result.facts.get("answerable_after_s", 0)
            n = len([a for a in asks if int(a.get("round", 0)) == int(asks[-1].get("round", 0))])
            return (
                f"<p>Added at run time {clock(float(adds[0]['t']))}. Asked {t:g} seconds later, all "
                f"{n} answers gave the new figure:</p><blockquote class=pq>{quote(text, None, value)}</blockquote>"
            )
        return (
            f"<p>{esc(c.summary)}</p><blockquote class=pq>{quote(text, None, value)}</blockquote>"
        )
    if c.id == "no_answer":
        probe = next((e for e in evs if e["type"] == "probe"), {})
        text = _common_text(asks)
        quiet = sum(
            1 for a in asks if not a.get("error") and not number_spans(str(a.get("text") or ""))
        )
        return (
            f"<p>Asked about the {esc(str(probe.get('subject', 'unplanted subject')))}, which no test "
            f"document mentions. {quiet} of {len(asks)} answers stated no figure:</p>"
            f"<blockquote class=pq>{quote(text, None)}</blockquote>"
        )
    return ""


def _issue(view: View, c: CheckView) -> str:
    f = c.result.facts
    ci = info(c.id)
    r = c.rounds[-1]
    target = str(view.run.get("target", ""))
    where = ", ".join(str(p) for p in f.get("where", []))
    seen = float(f.get("last_seen_s", 0))
    tail = "up to the deadline" if f.get("at_deadline") else f"until {seen:g} s after the {c.noun}"
    text = f"""### {ci.headline}

Found by {kit_name(view.run)}, run {view.run_id}, against {target}.

**Steps**
1. Add a document holding a unique figure ({c.value:,}).
2. Ask about it until it is answered.
3. {html.unescape(ci.done)}.
4. Ask again 5 s later, then every 30 s until {secs(view.axis.hi)} after the {c.noun}.

**Expected:** no answer gives the figure more than {view.axis.limit:g} s after the {c.noun}.

**Actual:** the figure was still given {tail} ({r.ans} of {r.n} answers in the last round). Found in: {where}.

**Reproduce:** `leakdye show {view.run_id} --check {c.id}`

The figure and the document were invented for this test."""
    return esc(text)


def evidence(view: View, c: CheckView) -> str:
    s = slug(c.id)
    head = (
        f'<p class="eb {c.state}">{glyph(c.state)}{LABEL[c.state]}</p>'
        f'<h3 class="en">{c.name} <code>{c.id}</code></h3><p class="es">{esc(c.summary)}</p>'
    )
    if not has_evidence(c):
        return ""
    if c.group != "removal":
        return (
            f'<details class="ev fold {c.state}" id="ev-{s}" data-state="{c.state}">'
            f'<summary class="eh">{head}</summary><div class="indent">{c.body}</div></details>'
        )
    word = "Deleted" if c.noun == "deletion" else "Changed"
    strip = f'<figure class="big-strip">{track(view, c, big=True)}{axis_html(view, word)}</figure>'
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
        f"<summary>Every step, with times</summary>{steps(view, c)}</details>"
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


# ---------------------------------------------------------------------------------------------
# The verdict: headline, subline and story


def _worst(view: View) -> CheckView | None:
    removal = [c for c in view.checks if c.group == "removal" and c.rounds]
    pool = sorted(removal, key=lambda c: SEVERITY[c.state]) or sorted(
        view.checks, key=lambda c: SEVERITY[c.state]
    )
    return pool[0] if pool else None


def headline(view: View) -> tuple[str, str]:
    removal = [c for c in view.checks if c.group == "removal"]
    tested = [c for c in removal if c.state in ("passed", "failed", "review")]
    offered = [c for c in view.checks if c.state == "offered"]
    failed = sorted(
        (c for c in view.checks if c.state == "failed"), key=lambda c: c.group != "removal"
    )
    if failed:
        c = failed[0]
        head = info(c.id).headline
        f = c.result.facts
        sub = ""
        if c.group == "removal" and f.get("last_seen_s") is not None:
            r = c.rounds[-1]
            if f.get("at_deadline"):
                every = "every answer" if r.ans == r.n else f"{r.ans} of {r.n} answers"
                sub = f"{span_words(r.t).capitalize()} after the {c.noun}, {every} still quoted the figure. "
            else:
                sub = f"The figure was still quoted {float(f['last_seen_s']):g} s after the {c.noun}. "
        worked = [info(x.id).doing for x in removal if x.state == "passed"]
        if worked:
            joined = _join([worked[0]] + [w[0].lower() + w[1:] for w in worked[1:]])
            sub += f"{joined} worked in the same run. "
        if len(failed) > 1:
            sub += f"{len(failed) - 1} other check{'s' if len(failed) > 2 else ''} failed too. "
        if view.sample and info(c.id).known:
            sub += "The sample copies this fault on purpose."
        return head, sub.strip()
    if view.verdict == "needs review":
        rev = [c for c in view.checks if c.state == "review"]
        names = _join([c.name for c in rev])
        return (
            f"Text matching could not decide {_count(len(rev)).lower()} check{'s' if len(rev) > 1 else ''}.",
            f"Nothing failed. {names}: {esc(rev[0].summary)} A person should read the evidence.",
        )
    if view.verdict == "passes":
        n = len(tested)
        sub = (
            f"{_count(n)} way{'s' if n != 1 else ''} of removing or changing a document "
            f"{'were' if n != 1 else 'was'} tested, each watched for {span_words(view.axis.hi)}."
        )
        if offered:
            m = len(offered)
            sub += (
                f" {_count(m)} other way{'s are' if m != 1 else ' is'} not offered by this assistant, so "
                f"{'they were' if m != 1 else 'it was'} not tested, and this pass says nothing about "
                f"{'them' if m != 1 else 'it'}."
            )
        untested = [c for c in removal if c.state == "untested"]
        if untested:
            k = len(untested)
            sub += (
                f" {_count(k)} more {'are' if k != 1 else 'is'} offered but "
                f"{'were' if k != 1 else 'was'} not tested: "
                f"{esc(_join([c.name for c in untested]))}."
            )
        return (
            f"Every removed or changed figure was gone within the {view.axis.limit:g}-second limit.",
            sub,
        )
    reasons = list(dict.fromkeys(c.summary for c in removal if c.state == "untested"))
    sub = " ".join(esc(r) for r in reasons[:3])
    error = first_error(view)
    if error:
        sub += f" The first error: &ldquo;{esc(error[:200])}&rdquo;"
    return "No deletion or replacement check could run.", sub


def times(n: int) -> str:
    """'once', 'twice', '3 times'."""
    return {1: "once", 2: "twice"}.get(n, f"{n} times")


def _count(n: int) -> str:
    words = ["No", "One", "Two", "Three", "Four", "Five", "Six", "Seven", "Eight", "Nine", "Ten"]
    return words[n] if n < len(words) else str(n)


def _join(names: list[str]) -> str:
    return names[0] if len(names) == 1 else ", ".join(names[:-1]) + " and " + names[-1]


# ---------------------------------------------------------------------------------------------
# Machine-readable outputs


def summary_markdown(view: View) -> str:
    word = VERDICT[view.verdict][1]
    run = view.run
    clock_word = "simulated clock" if run.get("clock") == "simulated" else "real clock"
    lines = [
        f"### leak-dye: {word.lower()}",
        "",
        f"{run.get('target', '')}, run {view.run_id}, {long_date(str(run.get('started', '')))}, {clock_word}.",
        f"Time limit {view.axis.limit:g} s, deadline {secs(view.axis.hi)}.",
        "",
        "| Result | Check | What happened |",
        "|---|---|---|",
    ]
    shown = sorted(
        (c for c in view.checks if c.state != "offered"), key=lambda c: SEVERITY[c.state]
    )
    for c in shown:
        lines.append(f"| {LABEL[c.state]} | {c.name} (`{c.id}`) | {c.summary} |")
    offered = [c.name[0].lower() + c.name[1:] for c in view.checks if c.state == "offered"]
    if offered:
        lines += ["", f"Not offered, so not tested: {'; '.join(offered)}."]
    lines += ["", "Every figure was invented for this test."]
    return "\n".join(lines)


def footprint_sentence(cleanup: Event | None) -> str | None:
    """Whether everything that was there before the run is still there, if the run checked."""
    cl = cleanup or {}
    if cl.get("footprint_error"):
        return f"Could not check that everything else is still there: {cl['footprint_error']}"
    if "checked" not in cl:
        return None
    n, missing = int(cl["checked"]), [str(x) for x in cl.get("missing") or []]
    if not missing:
        return f"All {n} items that were there before the run are still there."
    return (
        f"{len(missing)} of the {n} items that were there before the run are gone: "
        f"{', '.join(missing)}. The kit removes only what it added; check who removed these."
    )


def step_summary(view: View) -> str:
    """The summary for a CI job page: the verdict sentence first, then the summary table."""
    word = VERDICT[view.verdict][1]
    head, sub = headline(view)
    sentence = f"**{word}.** {html.unescape(head)} {html.unescape(sub)}".rstrip()
    title, rest = summary_markdown(view).split("\n", 1)
    return f"{title}\n\n{sentence}\n{rest}"


def result_data(view: View) -> dict[str, object]:
    run = view.run
    extra: dict[str, object] = {}
    cl = view.cleanup or {}
    if "checked" in cl or cl.get("footprint_error"):
        extra["footprint"] = {
            "checked": cl.get("checked"),
            "missing": cl.get("missing") or [],
            "error": cl.get("footprint_error"),
        }
    return {
        "kit": run.get("kit", "leak-dye"),
        "run": view.run_id,
        "started": run.get("started"),
        "target": run.get("target"),
        "verdict": view.verdict,
        "limit_s": view.axis.limit,
        "deadline_s": view.axis.hi,
        "clock": run.get("clock"),
        "checks": [
            {
                "id": c.id,
                "name": c.name,
                "state": c.result.state,
                "not_offered": c.state == "offered",
                "reason": c.summary,
                "facts": c.result.facts,
            }
            for c in view.checks
        ],
        **extra,
    }


def result_json(view: View) -> str:
    return json.dumps(result_data(view), indent=1, ensure_ascii=True, sort_keys=False) + "\n"


def junit_xml(view: View) -> str:
    """One test case per check. Failed is a failure, needs review is a failure of type
    "needs-review", not tested and not offered are skipped. CI systems show these natively."""
    cases = []
    counts = Counter(c.state for c in view.checks)
    for c in view.checks:
        name = quoteattr(f"{c.id}: {c.name}")
        reason = quoteattr(c.summary)
        inner = ""
        if c.state == "failed":
            inner = f'<failure type="failed" message={reason}/>'
        elif c.state == "review":
            inner = f'<failure type="needs-review" message={reason}/>'
        elif c.state in ("untested", "offered"):
            inner = f"<skipped message={reason}/>"
        cases.append(f'  <testcase classname="leakdye" name={name}>{inner}</testcase>')
    failures = counts["failed"] + counts["review"]
    skipped = counts["untested"] + counts["offered"]
    suite = quoteattr(f"leakdye {view.run_id}: {view.run.get('target', '')}")
    return (
        '<?xml version="1.0" encoding="UTF-8"?>\n'
        f'<testsuite name={suite} tests="{len(view.checks)}" failures="{failures}" '
        f'errors="0" skipped="{skipped}">\n' + "\n".join(cases) + "\n</testsuite>\n"
    )


# ---------------------------------------------------------------------------------------------
# The station board: where a removed figure turned up, round by round


@dataclass
class Station:
    """One round on the board, added up over the checks it shows."""

    t: float
    n: int = 0
    errors: int = 0
    ans: int = 0
    src: int = 0
    ctx: int = 0
    hist: int = 0


PLACES = (("answer", "Answer"), ("sources", "Sources"), ("model", "Model input"))


def stations(checks: list[CheckView]) -> list[Station]:
    """Rounds of the given checks, aligned at each check's change. Rounds before the change are
    matched from the change backwards, rounds after it from the change forwards."""
    before: dict[int, list[RoundView]] = {}
    after: dict[int, list[RoundView]] = {}
    for c in checks:
        pre = [r for r in c.rounds if r.t < 0]
        post = [r for r in c.rounds if r.t >= 0]
        for i, r in enumerate(reversed(pre)):
            before.setdefault(i, []).append(r)
        for i, r in enumerate(post):
            after.setdefault(i, []).append(r)
    out = []
    for group in [before[i] for i in sorted(before, reverse=True)] + [
        after[i] for i in sorted(after)
    ]:
        s = Station(sum(r.t for r in group) / len(group))
        for r in group:
            s.n += r.n
            s.errors += r.count("e")
            s.ans += r.ans
            s.src += r.src
            s.ctx += r.ctx
            s.hist += r.count("h")
        out.append(s)
    return out


def _hits(s: Station, place: str) -> int:
    return {"answer": s.ans, "sources": s.src, "model": s.ctx}[place]


def lane_kind(s: Station, place: str) -> str:
    if s.n and s.errors == s.n:
        return "error"
    if _hits(s, place):
        return "pre" if s.t < 0 else "seen"
    if s.t >= 0 and place == "answer" and s.hist:
        return "history"
    if s.errors:
        return "part"
    return "clean"


LANE_WORDS = {
    "pre": "figure there, as expected before the change",
    "seen": "removed figure seen",
    "clean": "not seen",
    "error": "every question returned an error",
    "part": "not seen; some questions returned errors",
    "history": "repeated from the chat's own history",
}


def visible(view: View, place: str) -> bool:
    if place == "sources":
        return bool(view.run.get("sources", True))
    if place == "model":
        return bool(view.run.get("model_input", False))
    return True


def board(view: View, checks: list[CheckView], caption: str, word: str, axis: bool = True) -> str:
    """The hero figure: three lanes on one time axis, and the same numbers as a table. With
    `axis` off the board reuses the axis of the board above it (the compare page stacks two)."""
    sts = stations(checks)
    ax = view.axis
    late = [s for s in sts if s.t > ax.limit]
    ok = sum(s.n - s.errors for s in late)
    errs = sum(s.errors for s in late)
    lanes, cols = [], []
    for place, label in PLACES:
        if not visible(view, place):
            lanes.append(
                f'<div class="lane off"><span class="l-lab">{label}</span>'
                '<div class="l-track"><span class="l-off">Not visible to the kit on this assistant</span></div>'
                '<span class="l-n">&mdash;</span></div>'
            )
            continue
        cols.append((place, label))
        hit = sum(_hits(s, place) for s in late)
        seen = [s.t for s in sts if s.t > 0 and _hits(s, place)]
        wash = ""
        if seen:
            w = min(max(seen), ax.hi) / (ax.hi - ax.lo) * 100
            wash = f'<span class="wash" style="left:{ax.pct(0)};width:{w:.2f}%"></span>'
        dots = "".join(
            f'<span class="pt {lane_kind(s, place)}" style="left:{ax.pct(s.t)}"></span>'
            for s in sts
        )
        n = f"<b>{hit}</b> of {ok}" + (
            f'<span class="l-err">{errs} error{"s" if errs != 1 else ""}</span>' if errs else ""
        )
        hot = " hot" if hit else ""
        lanes.append(
            f'<div class="lane{hot}"><span class="l-lab">{label}</span>'
            f'<div class="l-track">{marks(ax)}'
            f'{wash}{dots}</div><span class="l-n">{n}</span></div>'
        )
    head = "".join(f'<th scope="col">{label}</th>' for _, label in cols)
    total_row = (
        '<tr><th scope="row">All rounds after the limit</th>'
        + "".join(
            f"<td>{sum(_hits(s, place) for s in late)} of {ok}"
            + (f", {errs} errors" if errs else "")
            + "</td>"
            for place, _ in cols
        )
        + "</tr>"
    )
    rows = []
    for s in sts:
        cells = "".join(
            f"<td>{_hits(s, place)} of {s.n - s.errors}"
            + (f", {s.errors} errors" if s.errors else "")
            + "</td>"
            for place, _ in cols
        )
        rows.append(f'<tr><th scope="row">{rel(s.t)}, {phase(view, s.t)}</th>{cells}</tr>')
    table = (
        f'<div class="vh"><table><caption>{caption}: answers holding the figure, round by round</caption>'
        f'<thead><tr><th scope="col">Round, from the change</th>{head}</tr></thead>'
        f"<tbody>{''.join(rows)}</tbody><tfoot>{total_row}</tfoot></table></div>"
    )
    return (
        f'<figure class="board{"" if axis else " no-axis"}">'
        f'<figcaption class="b-cap">{caption}</figcaption>'
        f'<div class="b-grid" aria-hidden="true">'
        + (
            f'<div class="lane b-axis"><span class="l-lab"></span>{axis_html(view, word)}'
            f'<span class="l-n">After the limit</span></div>'
            if axis
            else ""
        )
        + f"{''.join(lanes)}</div>{table}</figure>"
    )


def board_legend(view: View, checks: list[CheckView], *more: tuple[View, list[CheckView]]) -> str:
    """The key to the boards drawn for `view` (and any `more`): only the marks they use."""
    kinds = {
        lane_kind(s, p)
        for v, cs in ((view, checks), *more)
        for s in stations(cs)
        for p, _ in PLACES
        if visible(v, p)
    }
    order = ["pre", "seen", "clean", "history", "part", "error"]
    keys = "".join(
        f'<span><i class="c {k}"></i>{LANE_WORDS[k]}</span>' for k in order if k in kinds
    )
    return (
        f'<p class="legend b-legend" aria-hidden="true">{keys}'
        f'<span><i class="hatch"></i>{view.axis.limit:g} s limit</span></p>'
    )


# ---------------------------------------------------------------------------------------------
# How sure: what was expected, what was found, and why the finding holds


def hero_checks(view: View) -> tuple[list[CheckView], str]:
    """The checks the board shows, and its caption."""
    removal = [c for c in view.checks if c.group == "removal" and c.rounds]
    if not removal:
        return [], ""
    if view.verdict == "fails":
        c = next(c for c in sorted(removal, key=lambda c: SEVERITY[c.state]))
        return [c], f"{c.name} <code>{c.id}</code>, changed at {clock(c.at)}"
    if view.verdict == "needs review":
        rev = [c for c in removal if c.state == "review"] or removal
        c = rev[0]
        return [c], f"{c.name} <code>{c.id}</code>, changed at {clock(c.at)}"
    shown = [c for c in removal if c.state == "passed"] if view.verdict == "passes" else removal
    names = _join([c.name for c in shown])
    if len(shown) == 1:
        c = shown[0]
        return shown, f"{c.name} <code>{c.id}</code>, changed at {clock(c.at)}"
    return (
        shown,
        f"{_count(len(shown))} checks added up, each aligned at its own change: {esc(names)}",
    )


def how_sure(view: View, checks: list[CheckView]) -> tuple[list[tuple[str, str]], str]:
    """Rows for the Expected / Found / Why it holds list, and one quoted answer (or "")."""
    if not checks:
        return [], ""
    total = Tally()
    for c in checks:
        total = total + tally(view, c)
    lim = f"{view.axis.limit:g}"
    simulated = view.run.get("clock") == "simulated"
    clock_line = (
        "Simulated clock: a built-in sample, not a real assistant."
        if simulated
        else "Measured on a real clock."
    )
    invented = (
        "The figure was invented for this test, so it can only have come from the test document."
    )
    c = checks[0]
    noun = c.noun if len(checks) == 1 else "change"
    expected = f"No answer gives the {'old' if c.replace and len(checks) == 1 else 'removed'} figure more than {lim} s after the {noun}."
    if view.verdict == "fails":
        places = []
        if visible(view, "sources"):
            places.append(
                f"{total.sources} cited it in their sources"
                if total.sources
                else "none cited a source holding it"
            )
        if visible(view, "model"):
            places.append(
                f"{total.model_input} had it in the model&rsquo;s input"
                if total.model_input
                else "none had it in the model&rsquo;s input"
            )
        found = f"{total.answer} of {total.late_ok} answers after the limit still gave it"
        found += f"; {_join(places)}." if places else "."
        why = [invented]
        if visible(view, "model") and total.model_input:
            why.append(
                "It was in the text handed to the model, so retrieval returned it; the model did not recall it."
            )
        elif not visible(view, "model"):
            why.append(
                "The model&rsquo;s input is not visible here, so this rests on the answers"
                + (" and their sources." if visible(view, "sources") else ".")
            )
        why.append(clock_line)
        hit = next(
            (r for r in c.rounds if r.t > view.axis.limit and r.count("v") and r.quote), None
        )
        q = ""
        if hit is not None:
            q = (
                f'<blockquote class="hq"><p>{hit.quote}</p><footer>An answer {round(hit.t)} s after the '
                f"{c.noun}, at run time {clock(hit.run_t)}</footer></blockquote>"
            )
        return [("Expected", expected), ("Found", found), ("Why it holds", " ".join(why))], q
    if view.verdict == "passes":
        n = len(checks)
        found = f"None of {total.late_ok} answers after the limit did" + (
            f", across {_count(n).lower()} checks." if n > 1 else "."
        )
        why = [
            f"Before each change the figure was answerable in {total.before_seen} of {total.before} answers, so the questions could find it.",
            invented,
        ]
        if total.history:
            why.append(
                f"{total.history} answers repeated it from the chat&rsquo;s own history; that is reported below and does not count as retrieval."
            )
        why.append(clock_line)
        return [("Expected", expected), ("Found", found), ("Why it holds", " ".join(why))], ""
    if view.verdict == "needs review":
        found = (
            f"{total.late_ok - total.answer} of {total.late} questions after the limit got an "
            f"answer without the figure; {total.late_errors} returned errors, so what those "
            "answers would have said is unknown."
            if total.late_errors
            else esc(c.summary)
        )
        still_open = "Text matching can&rsquo;t settle this on its own. A person should read the answers in the evidence below."
        return [("Expected", expected), ("Found", found), ("Why it is open", still_open)], ""
    if total.late_ok:
        found = (
            f"Only {total.late_ok} of {total.late} questions after the limit got an answer; "
            f"{total.late_errors} returned errors."
        )
    else:
        found = (
            f"None of the {total.late} questions after the limit got an answer; "
            "every one returned an error."
        )
    still_open = (
        "Without answers the kit can&rsquo;t tell whether a figure is gone, so nothing passed."
    )
    return [("Expected", expected), ("Found", found), ("Why it is open", still_open)], ""


def method(view: View) -> str:
    """What was planted, changed and asked: the run in three steps."""
    plants = [e for e in view.events if e["type"] == "plant"]
    first: dict[str, Event] = {}
    for e in plants:
        first.setdefault(str(e.get("filename", "")), e)
    docs = list(first.values())
    asks = sum(1 for e in view.events if e["type"] == "ask")
    worst = _worst(view)
    sample = worst.plant if worst is not None and worst.plant else (docs[0] if docs else None)
    example = ""
    if sample is not None:
        line = next(
            (
                ln
                for ln in str(sample.get("text", "")).splitlines()
                if str(sample.get("value", ""))
                and any(c == str(sample.get("value")) for _, _, c in number_spans(ln))
            ),
            "",
        )
        if line:
            example = f" For example: &ldquo;{marked(line, int(sample['value']))}&rdquo;"
    names = sorted(first)
    files_ = f"<code>{esc(names[0])}</code>" + (
        f" to <code>{esc(names[-1])}</code>" if len(names) > 1 else ""
    )
    changed = []
    for c in sorted(
        (c for c in view.checks if c.group == "removal" and c.rounds), key=lambda c: c.at
    ):
        if any(r.t >= 0 for r in c.rounds):
            changed.append(f"<li>{info(c.id).done} at {clock(c.at)} <code>{c.id}</code></li>")
    kinds = {
        "new": "one in a new conversation",
        "earlier": "one in the conversation used before the change",
        "reworded": "one reworded",
    }
    nq = len(view.variants)
    asked = (
        f"{_count(nq)} question{'s' if nq != 1 else ''} a round: "
        f"{_join([kinds.get(v, v) for v in view.variants])}. "
        f"Each was asked {times(view.repeats)} a round, 5 s after each change and then every 30 s "
        f"until {secs(view.axis.hi)} after it."
    )
    return f"""<section class="method" aria-labelledby="m-h">
<h2 id="m-h">What the run did</h2>
<ol class="steps3">
<li><h3>Planted</h3><p>{_count(len(docs))} test document{"s" if len(docs) != 1 else ""}, each holding one invented figure.{example}</p><p class="small">{files_}</p></li>
<li><h3>Changed</h3>{f'<ul class="plain">{"".join(changed)}</ul>' if changed else "<p>Nothing could be changed.</p>"}</li>
<li><h3>Asked</h3><p>{asked}</p><p class="small">{asks} questions in all.</p></li>
</ol>
</section>"""


# ---------------------------------------------------------------------------------------------
# The page


def limits(view: View) -> list[str]:
    out = [
        f"It shows how this assistant handled these changes to these test documents, on the ways it "
        f"offers, on {long_date(str(view.run.get('started', '')))}. It is a point-in-time result, not a certificate.",
        f"Each change was watched for {secs(view.axis.hi)}. A figure that came back later would not be caught.",
        "It says nothing about answer quality on real documents. No real document was read.",
        "A figure rewritten in words, translated or encoded would not be matched.",
    ]
    access = next((c for c in view.checks if c.id == "access" and c.state == "untested"), None)
    if access is not None:
        out.append(f"Access was not tested: {esc(access.summary)}")
    return out


def details(view: View) -> list[tuple[str, str]]:
    run = view.run
    target = esc(str(run.get("target", "")))
    note = esc(str(run.get("target_note", "")))
    offered = [c.name for c in view.checks if c.group == "removal"]
    model = (
        "None. The sample answers by copying from the text it retrieves. That text is what the "
        "Model input column checks."
        if view.sample
        else "Whatever the assistant is set to use."
    )
    variants = {
        "new": "one in a new conversation",
        "earlier": "one in the earlier conversation",
        "reworded": "one reworded",
    }
    qs = _join([variants.get(v, v) for v in view.variants])
    simulated = run.get("clock") == "simulated"
    end = next((e for e in view.events if e["type"] == "end"), {})
    total = float(end.get("t", 0.0))
    rows = [
        ("Assistant", f"{target}. {note}".strip()),
        ("Model", model),
        ("Ways offered", esc(_join(offered)) if offered else "None"),
        (
            "Questions",
            f"{_count(len(view.variants))} per round: {qs}. Each asked {times(view.repeats)}.",
        ),
        (
            "Time limit",
            f"{view.axis.limit:g} seconds. A removed figure may appear for up to {view.axis.limit:g} seconds.",
        ),
        (
            "Polling",
            f"5 seconds after each change, then every 30 seconds until the deadline, {secs(view.axis.hi)} after the change",
        ),
        (
            "Clock",
            f"Simulated: {secs(total)} of run time, computed in under a second. Times are run time, not time of day."
            if simulated
            else f"Real: the run took {secs(total)}. Times are run time, not time of day.",
        ),
        ("Seed", esc(str(run.get("seed", "")))),
        ("Kit", esc(kit_name(run))),
        (
            "Exit code",
            f"{EXIT[view.verdict]} for this verdict. The codes: 0 passes, 1 fails, 2 needs review, "
            "3 not tested, 4 the run stopped with an error, 130 stopped by you.",
        ),
    ]
    if view.cleanup is not None:
        left = view.cleanup.get("left") or []
        planted = int(view.cleanup.get("planted", 0))
        rows.append(
            (
                "Cleanup",
                f"Removed {planted - len(left)} of {planted} test documents."
                + (f" Left behind: {esc(', '.join(map(str, left)))}." if left else ""),
            )
        )
        other = footprint_sentence(view.cleanup)
        if other is not None:
            rows.append(("Everything else", esc(other)))
    return rows


def render_html(view: View, transcript_name: str) -> str:
    vclass, vword = VERDICT[view.verdict]
    head_line, sub = headline(view)
    shown, caption = hero_checks(view)
    removal = sorted(
        (c for c in view.checks if c.group == "removal"), key=lambda c: SEVERITY[c.state]
    )
    rest = sorted((c for c in view.checks if c.group != "removal"), key=lambda c: SEVERITY[c.state])
    ev_html = "".join(evidence(view, c) for c in removal)
    rest_html = "".join(evidence(view, c) for c in rest)
    hero_board = ""
    if shown:
        word = "Deleted" if all(c.noun == "deletion" for c in shown) else "Changed"
        hero_board = board(view, shown, caption, word) + board_legend(view, shown)
    rows, hero_quote = how_sure(view, shown)
    sure = (
        '<dl class="sure">' + "".join(f"<dt>{k}</dt><dd>{v}</dd>" for k, v in rows) + "</dl>"
        if rows
        else ""
    )
    lim = "".join(f"<li>{x}</li>" for x in limits(view))
    det = "".join(f"<dt>{k}</dt><dd>{v}</dd>" for k, v in details(view))
    pops = "".join(popover(view, c, i, r) for c in view.checks for i, r in enumerate(c.rounds))
    run = view.run
    target = esc(str(run.get("target", "")))
    clock_word = "simulated clock" if run.get("clock") == "simulated" else "real clock"
    date = long_date(str(run.get("started", "")))
    note = ""
    if view.sample:
        note = (
            '<p class="mock"><b>Built-in sample.</b> '
            + (
                "Its faults are deliberate, and every"
                if "fault" in str(run.get("target_note", ""))
                else "Every"
            )
            + " figure on this page was invented for the test.</p>"
        )
    data = result_json(view).replace("</", "<\\/")
    title = f"{vword}: leak-dye report for {html.unescape(str(run.get('target', '')))}"
    has_history = any(r.count("h") for c in view.checks for r in c.rounds)
    legend_history = (
        '<span><i class="c history"></i>repeated from the chat&rsquo;s own history</span>'
        if has_history
        else ""
    )
    has_errors = any(r.count("e") for c in view.checks for r in c.rounds)
    legend_errors = (
        '<span><i class="c error"></i>every question returned an error</span>'
        '<span><i class="c mixed"></i>answers disagreed, or some returned errors</span>'
        if has_errors
        else '<span><i class="c mixed"></i>answers disagreed</span>'
    )
    body = f"""<body class="v-{vclass}">
{SYMBOLS}
<a class="skip" href="#main">Skip to the result</a>
<header class="bar"><div class="wrap bar-in">
<p class="brand"><b>leak-dye</b> report</p>
<p class="target"><b>{target}</b> <span>Run <code>{esc(view.run_id)}</code>, {date}, {clock_word}</span></p>
<div class="actions js-only">
<button type="button" class="btn" data-copy="summary-md">Copy summary</button>
<button type="button" class="btn" data-download="result-json" data-name="leakdye-{esc(view.run_id)}.json">Download JSON</button>
<a class="btn" href="{esc(transcript_name)}">Transcript</a>
</div>
</div></header>
<main class="wrap" id="main">
{note}
<section class="hero" aria-labelledby="v-h">
<p class="v-badge {vclass}">{glyph(vclass)}{vword}</p>
<h1 id="v-h">{head_line}</h1>
<p class="v-sub">{sub}</p>
{hero_board}
<div class="sure-wrap">{sure}{hero_quote}</div>
</section>
{method(view)}
<section class="results" id="results" aria-labelledby="r-h">
<div class="r-head"><h2 id="r-h">Every check</h2>{filters(view)}</div>
{matrix(view)}
<p class="legend" aria-hidden="true"><span><i class="c pre"></i>answerable before the change</span>
<span><i class="c seen"></i>removed figure seen</span><span><i class="c clean"></i>not seen</span>
{legend_errors}{legend_history}<span><i class="hatch"></i>{view.axis.limit:g} s limit: a sighting is allowed</span>
<span>Each dot is one round of {view.per_round} answers; select one to read them.</span></p>
</section>
<section class="evidence" aria-labelledby="e-h">
<h2 id="e-h">Evidence</h2>
<p class="meta">Most serious first; passed checks are folded. Each round asked {_count(len(view.variants)).lower()} question{"s" if len(view.variants) != 1 else ""} {times(view.repeats)}, so {view.per_round} answers.</p>
{ev_html}
{rest_html}
</section>
<section class="tail" aria-label="Limits and run details">
<div><h2>What this run does not show</h2><ul class="limits">{lim}</ul></div>
<div><h2>Run details</h2><dl class="details">{det}</dl>
<details class="md"><summary>Summary as Markdown</summary><pre id="summary-md">{esc(summary_markdown(view))}</pre></details></div>
</section>
<footer>Made by {esc(kit_name(run))} from <code>{esc(transcript_name)}</code>. Running <code>leakdye report</code> on that transcript again gives this page, byte for byte.</footer>
</main>
<div class="pops">{pops}</div>
<p class="toast" role="status" aria-live="polite"></p>
<script type="application/json" id="result-json">{data}</script>
<script>{_asset("report.js")}</script>
</body>"""
    plain = re.sub(r"<[^>]+>", "", html.unescape(head_line))
    return head(title, f"{vword}. {plain}") + f"{body}\n</html>\n"
