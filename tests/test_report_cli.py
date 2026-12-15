"""The report and the `leakdye` command on the built-in samples: exit codes, files written, and a
report that depends only on its transcript."""

from __future__ import annotations

import io
import json
import re
import xml.etree.ElementTree as ET
from pathlib import Path

import pytest

from leakdye.cli import demo_run_id, main
from leakdye.report import build_view, render_html, summary_markdown
from leakdye.transcript import read


def demo(tmp_path: Path, *extra: str) -> tuple[int, str]:
    out = io.StringIO()
    code = main(["demo", "--out", str(tmp_path), *extra], out=out)
    return code, out.getvalue()


def test_leaky_demo_fails_with_exit_1(tmp_path: Path) -> None:
    code, text = demo(tmp_path)
    assert code == 1
    assert "Fails. Deleting a folder leaves its files answerable." in text
    assert "\033[" not in text  # not a terminal: no colour, marks and words stay
    assert "■ failed" in text and "✓ passed" in text
    run = demo_run_id("leaky", 41)
    assert (tmp_path / f"leakdye-{run}.jsonl").is_file()
    assert (tmp_path / f"leakdye-report-{run}.html").is_file()


def test_careful_demo_passes_with_exit_0(tmp_path: Path) -> None:
    code, text = demo(tmp_path, "--careful")
    assert code == 0
    assert text.rstrip().endswith("within the 10-second limit.")


def test_ci_outputs(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    summary = tmp_path / "summary.md"
    monkeypatch.setenv("GITHUB_STEP_SUMMARY", str(summary))
    code, _ = demo(tmp_path, "--json", str(tmp_path / "r.json"), "--junit", str(tmp_path / "j.xml"))
    assert code == 1
    data = json.loads((tmp_path / "r.json").read_text())
    assert data["verdict"] == "fails"
    folder = next(c for c in data["checks"] if c["id"] == "delete:folder")
    assert folder["state"] == "failed"
    suite = ET.parse(tmp_path / "j.xml").getroot()
    assert (
        suite.get("tests") == "10" and suite.get("failures") == "1" and suite.get("skipped") == "5"
    )
    assert summary.read_text().startswith("### leak-dye: fails")
    assert "\n\n**Fails.** Deleting a folder leaves its files answerable." in summary.read_text()


def test_fail_on_failed_only_stops_on_a_fail(tmp_path: Path) -> None:
    code, _ = demo(tmp_path, "--fail-on", "failed")
    assert code == 1  # a fail still fails


def test_report_is_a_pure_function_of_the_transcript(tmp_path: Path) -> None:
    demo(tmp_path)
    run = demo_run_id("leaky", 41)
    transcript = tmp_path / f"leakdye-{run}.jsonl"
    first = (tmp_path / f"leakdye-report-{run}.html").read_text()
    out = io.StringIO()
    assert main(["report", str(transcript), "--out", str(tmp_path / "again.html")], out=out) == 1
    assert (tmp_path / "again.html").read_text() == first
    assert render_html(build_view(read(transcript)), transcript.name) == first


def test_report_content(tmp_path: Path) -> None:
    demo(tmp_path)
    run = demo_run_id("leaky", 41)
    page = (tmp_path / f"leakdye-report-{run}.html").read_text()
    assert '<h1 id="v-h">Deleting a folder leaves its files answerable.</h1>' in page
    assert "+2 min, at the deadline" in page
    assert "Design mock" not in page
    assert "http://" not in page and "https://cdn" not in page  # self-contained
    blob = re.search(r'<script type="application/json" id="result-json">(.*?)</script>', page, re.S)
    assert blob is not None
    assert json.loads(blob.group(1).replace("<\\/", "</"))["verdict"] == "fails"
    md = summary_markdown(build_view(read(tmp_path / f"leakdye-{run}.jsonl")))
    assert "| Failed | Delete the folder (`delete:folder`) |" in md


def test_show_prints_every_answer_for_a_check(tmp_path: Path) -> None:
    demo(tmp_path)
    run = demo_run_id("leaky", 41)
    out = io.StringIO()
    assert main(["show", run, "--dir", str(tmp_path), "--check", "delete:folder"], out=out) == 0
    text = out.getvalue()
    assert text.count(" ask ") == 9 * 7
    assert "model input: has it" in text


def test_unknown_transcript_is_an_error(tmp_path: Path) -> None:
    assert main(["show", "nope", "--dir", str(tmp_path)], out=io.StringIO()) == 4


def test_no_arguments_prints_the_short_help() -> None:
    out = io.StringIO()
    assert main([], out=out) == 0
    assert out.getvalue().startswith("leakdye checks what an AI assistant does")
