"""The report tells the truth in every state it can be in.

An error is never a clean answer: not in a dot, a count, a sentence or an exit code. What the page
says in words (the headline, the how-sure lines) agrees with the counts it shows. And every saved
run rebuilds to the same page, byte for byte, with nothing fetched from anywhere.
"""

from __future__ import annotations

import re
from pathlib import Path

import pytest
from design_states import FIXTURES, REFUSED, states

from leakdye.compare import render_compare
from leakdye.report import (
    EXIT,
    _fonts,
    build_view,
    dot_kind,
    headline,
    hero_checks,
    how_sure,
    render_html,
    tally,
)
from leakdye.transcript import read

STATES = states()
VERDICTS = {
    "01-fail-owui-0.11.3": "fails",
    "02-pass-owui-0.11.4": "passes",
    "03-fail-demo-leaky": "fails",
    "04-pass-demo-careful": "passes",
    "05-sparse-byhand-paste": "fails",
    "06-history-confirmed": "passes",
    "07-history-unconfirmed": "passes",
    "08-review-errors": "needs review",
    "09-not-tested-unreachable": "not tested",
    "10-long-answers": "fails",
}


def _text(html: str) -> str:
    return re.sub(r"<[^>]+>", "", html).replace("&rsquo;", "'")


@pytest.mark.parametrize("name", VERDICTS)
def test_each_state_has_its_verdict_and_exit_code(name: str) -> None:
    view = build_view(STATES[name])
    assert view.verdict == VERDICTS[name]
    page = render_html(view, "t.jsonl")
    assert f"{EXIT[view.verdict]} for this verdict" in page
    assert EXIT == {"passes": 0, "fails": 1, "needs review": 2, "not tested": 3}


@pytest.mark.parametrize("name", VERDICTS)
def test_errors_never_count_as_clean_answers(name: str) -> None:
    view = build_view(STATES[name])
    page = render_html(view, "t.jsonl")
    for c in view.checks:
        for r in c.rounds:
            if r.n and r.count("e") == r.n:
                assert dot_kind(r) == "error", (c.id, r.t)
        if c.group != "removal" or not c.rounds:
            continue
        tl = tally(view, c)
        assert tl.late_ok + tl.late_errors == tl.late
        assert tl.answer <= tl.late_ok
        if tl.late_errors:
            # the matrix says how many came back as errors, apart from the answers
            assert f"{tl.answer} of {tl.late_ok}, {tl.late_errors} errors" in page
        if tl.late and tl.late_ok == 0:
            assert c.state not in ("passed", "failed"), c.id


@pytest.mark.parametrize("name", VERDICTS)
def test_the_words_agree_with_the_counts(name: str) -> None:
    view = build_view(STATES[name])
    shown, _ = hero_checks(view)
    rows, _ = how_sure(view, shown)
    found = _text(dict(rows)["Found"])
    late = sum(tally(view, c).late for c in shown)
    ok = sum(tally(view, c).late_ok for c in shown)
    errors = sum(tally(view, c).late_errors for c in shown)
    seen = sum(tally(view, c).answer for c in shown)
    head, sub = headline(view)
    if view.verdict == "fails":
        assert found.startswith(f"{seen} of {ok} answers after the limit still gave it")
        assert seen > 0
    elif view.verdict == "passes":
        assert found.startswith(f"None of {ok} answers after the limit did")
        assert errors == 0 and "error" not in _text(head + sub).lower()
    elif view.verdict == "needs review":
        assert f"{errors} returned errors" in found
        assert f"{ok - seen} of {late} questions" in found
    else:
        assert found == (
            f"None of the {late} questions after the limit got an answer; "
            "every one returned an error."
        )
        assert REFUSED in _text(sub)
        # nothing on the page calls an unanswered question clean
        assert "Still gone" not in render_html(view, "t.jsonl")


def test_a_board_has_a_text_equivalent_with_the_same_counts() -> None:
    view = build_view(STATES["01-fail-owui-0.11.3"])
    page = render_html(view, "t.jsonl")
    board = page[page.index('<figure class="board">') : page.index("</figure>")]
    assert '<div class="vh"><table><caption>' in board
    assert "<b>36</b> of 36" in board  # each lane's count
    assert (
        "All rounds after the limit</th><td>36 of 36</td>" in board
    )  # the same totals, in the table


def test_long_answers_are_quoted_around_the_figure() -> None:
    page = render_html(build_view(STATES["10-long-answers"]), "t.jsonl")
    assert "The whole answer, " in page
    quote = re.search(r'<blockquote class="hq"><p>(.*?)</p>', page)
    assert quote is not None
    assert "<mark>" in quote.group(1)
    assert len(_text(quote.group(1))) < 300


SAVED = sorted(FIXTURES.glob("*.jsonl"))
PAIRS = [
    ("tracer-b8f0276e.jsonl", "tracer-2a392b60.jsonl"),
    ("tracer-026fec63.jsonl", "tracer-f1723b7f.jsonl"),
    ("tracer-90352639.jsonl", "tracer-f2fbab47.jsonl"),
]


def _self_contained(page: str) -> None:
    assert not re.search(r'<link[^>]+href="(?!data:)', page)  # the icon is inline
    # the js class is set before first paint, so the bar's buttons never shift the page
    assert page.index('classList.add("js","wait")') < page.index("<body")
    assert not re.search(r'src="https?:', page)  # links are fine; nothing is fetched
    assert "url(http" not in page
    assert page.count("@font-face") == 3


@pytest.mark.parametrize("path", SAVED, ids=lambda p: p.name)
def test_every_saved_run_rebuilds_identically(path: Path) -> None:
    first = render_html(build_view(read(path)), path.name)
    again = render_html(build_view(read(path)), path.name)
    assert first == again
    _self_contained(first)
    assert " 1 times" not in first  # a by-hand run asks each question once


@pytest.mark.parametrize("pair", PAIRS, ids=lambda p: "-".join(p))
def test_every_saved_comparison_rebuilds_identically(pair: tuple[str, str]) -> None:
    def page() -> str:
        a, b = (build_view(read(FIXTURES / n)) for n in pair)
        return render_compare(a, b, pair)

    first = page()
    assert first == page()
    _self_contained(first)
    assert '<div class="pairs">' in first  # the change is the hero: A's board over B's


def test_the_fonts_are_embedded_the_same_way_every_time() -> None:
    assert _fonts() == _fonts()
    assert _fonts().count("data:font/woff2;base64,") == 3
