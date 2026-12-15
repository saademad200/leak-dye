"""Transcripts recorded before the kit was renamed (it was called tracer then) still read, report
and compare. The fixtures are two real by-hand runs on Open WebUI, copied unchanged: 0.11.3 fails,
0.11.4 passes."""

from __future__ import annotations

import io
import shutil
from pathlib import Path

from leakdye.cli import main
from leakdye.report import build_view, render_html
from leakdye.transcript import read

OLD = Path(__file__).parent / "fixtures" / "before-rename"
FAILS, PASSES = "026fec63", "f1723b7f"


def test_old_transcripts_read_and_keep_their_verdicts() -> None:
    for run, verdict in ((FAILS, "fails"), (PASSES, "passes")):
        events = read(OLD / f"tracer-{run}.jsonl")
        assert events[0]["format"] == "tracer-transcript/1"
        assert build_view(events).verdict == verdict


def test_old_transcript_reports_name_the_kit_and_rebuild_identically() -> None:
    path = OLD / f"tracer-{FAILS}.jsonl"
    first = render_html(build_view(read(path)), path.name)
    again = render_html(build_view(read(path)), path.name)
    assert first == again
    assert "leak-dye 0.0.1, then called tracer" in first


def test_cli_finds_old_transcripts_by_run_id(tmp_path: Path) -> None:
    for run in (FAILS, PASSES):
        shutil.copy(OLD / f"tracer-{run}.jsonl", tmp_path)
    out = io.StringIO()
    assert main(["report", FAILS, "--dir", str(tmp_path)], out=out) == 1  # the run failed
    assert (tmp_path / f"leakdye-report-{FAILS}.html").is_file()
    out = io.StringIO()
    assert main(["compare", FAILS, PASSES, "--dir", str(tmp_path)], out=out) == 0
    assert "Fixed." in out.getvalue()
    assert (tmp_path / f"leakdye-compare-{FAILS}-{PASSES}.html").is_file()
