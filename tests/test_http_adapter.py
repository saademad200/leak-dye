"""The http adapter, driven by config files, against in-memory assistants on a simulated clock: the
fake Open WebUI with examples/openwebui.toml, a deliberately different API with
tests/configs/simple.toml, and stored files attached to workspaces with
tests/configs/workspace.toml. No network: the adapter's transport is the fake itself."""

from __future__ import annotations

import dataclasses
import io
import json
import re
from pathlib import Path
from typing import Any

import pytest
from fake_openwebui import FakeOpenWebUI, ToOpenWebUI
from fake_simple_rag import SimpleRag
from fake_workspace_rag import WorkspaceRag

import leakdye.cli as cli
from leakdye.adapters import available
from leakdye.adapters.base import AdapterError, Target
from leakdye.adapters.httpapi import HttpAdapter, HttpError, Transport, connect, private_host
from leakdye.adapters.httpconfig import Request, load
from leakdye.adapters.openwebui import OpenWebUIAdapter
from leakdye.clock import SimClock
from leakdye.plan import read_plan
from leakdye.plant import FactMaker, make_document
from leakdye.runner import Runner, Settings
from leakdye.score import FAILED, NOT_TESTED, PASSED, score
from leakdye.transcript import Transcript, read

APP = Path(__file__).resolve().parents[1]
OWUI = APP / "examples" / "openwebui.toml"
SIMPLE = APP / "tests" / "configs" / "simple.toml"
WORKSPACE = APP / "tests" / "configs" / "workspace.toml"
TOKEN = "sk-canary-http-5f1e9a7c3b"
KEY = "key-canary-2b8d4e6f9a1c"
MODEL = "leakdye-standin"


@pytest.fixture(autouse=True)
def env(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("LEAKDYE_TOKEN", TOKEN)
    monkeypatch.setenv("SIMPLE_KEY", KEY)


def adapter(config: Path, send: Transport, **target: Any) -> HttpAdapter:
    return connect(
        Target(**{"url": "", "model": MODEL, "config": str(config), **target}), send=send
    )


def run(a: Any, seed: int = 43, run_id: str = "feed1234") -> list[dict[str, Any]]:
    t = Transcript()
    Runner(a, SimClock(), t, Settings(run_id, seed, "2026-12-16")).run()
    return t.events


def states(events: list[dict[str, Any]]) -> dict[str, str]:
    return {r.check: r.state for r in score(events)}


def test_the_adapter_is_found_by_name() -> None:
    assert "http" in available()


# -- Open WebUI, described by the worked example --------------------------------------------------


def test_the_example_config_reproduces_the_known_answer() -> None:
    leaky = states(run(adapter(OWUI, ToOpenWebUI(FakeOpenWebUI(leaky_folders=True)))))
    fixed = states(run(adapter(OWUI, ToOpenWebUI(FakeOpenWebUI(leaky_folders=False)))))
    assert leaky["delete:folder"] == FAILED and fixed["delete:folder"] == PASSED
    for s in (leaky, fixed):
        assert s["delete:file"] == PASSED and s["replace:edit"] == PASSED
        assert s["new"] == PASSED and s["no_answer"] == PASSED


@pytest.mark.parametrize("leaky", [True, False])
def test_the_config_and_the_python_adapter_give_the_same_run(leaky: bool) -> None:
    by_python = run(OpenWebUIAdapter(FakeOpenWebUI(leaky_folders=leaky), MODEL, "0.11.9"))
    by_config = run(adapter(OWUI, ToOpenWebUI(FakeOpenWebUI(leaky_folders=leaky))))
    assert by_config[0]["target"] == by_python[0]["target"] == "Open WebUI 0.11.9"
    assert by_config[1:] == by_python[1:]  # every plant, step, question, answer and the cleanup


def test_every_request_carries_the_token_from_the_environment() -> None:
    send = ToOpenWebUI(FakeOpenWebUI())
    run(adapter(OWUI, send))
    assert send.headers and all(h["Authorization"] == f"Bearer {TOKEN}" for h in send.headers)


def test_the_transcript_names_the_config_by_file_and_hash_only() -> None:
    events = run(adapter(OWUI, ToOpenWebUI(FakeOpenWebUI())))
    assert events[0]["adapter_config"] == {"file": "openwebui.toml", "sha256": load(OWUI).sha256}
    assert "/api/v1/knowledge" not in json.dumps(events)


# -- the command line -----------------------------------------------------------------------------


def use(monkeypatch: pytest.MonkeyPatch, send: Transport) -> None:
    """`leakdye … http` reaches `send`, on a simulated clock."""

    def load_adapter(name: str):  # type: ignore[no-untyped-def]
        assert name == "http"
        return lambda target: connect(target, send=send)

    monkeypatch.setattr(cli, "load_adapter", load_adapter)
    monkeypatch.setattr(cli, "RealClock", SimClock)


HTTP = ["http", "--config", str(OWUI), "--model", MODEL]


def test_runs_on_two_versions_compare_as_fixed(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    ids = []
    for leaky, version in ((True, "0.11.3"), (False, "0.11.4")):
        use(monkeypatch, ToOpenWebUI(FakeOpenWebUI(leaky_folders=leaky, version_text=version)))
        out = io.StringIO()
        code = cli.main(["run", *HTTP, "--yes", "--seed", "43", "--out", str(tmp_path)], out=out)
        assert code == (1 if leaky else 0)
        assert f"Testing Open WebUI {version}" in out.getvalue()
        ids.append(re.search(r"run ([0-9a-f]{8})", out.getvalue()).group(1))  # type: ignore[union-attr]
    out = io.StringIO()
    assert cli.main(["compare", *ids, "--dir", str(tmp_path)], out=out) == 0
    assert "Fixed. Deleting the folder works in 0.11.4." in out.getvalue()


def test_a_plan_records_the_config_and_refuses_a_changed_one(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    fake = FakeOpenWebUI(leaky_folders=True)
    use(monkeypatch, ToOpenWebUI(fake))
    config = tmp_path / "owui.toml"
    config.write_text(OWUI.read_text(encoding="utf-8"), encoding="utf-8")
    args = ["http", "--config", str(config), "--model", MODEL, "--seed", "43"]
    assert cli.main(["plan", *args, "--out", str(tmp_path)], out=io.StringIO()) == 0
    path = next(tmp_path.glob("leakdye-plan-*.json"))
    p = read_plan(path)
    assert p["config"] == str(config) and p["config_sha256"] == load(config).sha256
    assert p["url"] == "http://127.0.0.1:8080"  # from the config's [assistant] url
    assert fake.files_ == {} and fake.kbs == {}  # planning changed nothing
    run_ = ["run", "--plan", str(path), "--yes", "--out", str(tmp_path)]
    other = tmp_path / "other.toml"
    other.write_text(OWUI.read_text(encoding="utf-8"), encoding="utf-8")
    assert cli.main([*run_, "--config", str(other)], out=io.StringIO()) == 4
    config.write_text(config.read_text(encoding="utf-8") + "\n# edited\n", encoding="utf-8")
    assert cli.main(run_, out=io.StringIO()) == 4
    assert fake.files_ == {}
    config.write_text(OWUI.read_text(encoding="utf-8"), encoding="utf-8")
    assert cli.main(run_, out=io.StringIO()) == 1  # the leak, found as planned
    events = read(tmp_path / f"leakdye-{p['run']}.jsonl")
    steps = [(e["check"], e["action"], e["path"]) for e in events if e["type"] == "action"]
    assert steps == [(s["check"], s["action"], s["path"]) for s in p["steps"]]


def test_doctor_checks_the_config_and_the_connection(monkeypatch: pytest.MonkeyPatch) -> None:
    use(monkeypatch, ToOpenWebUI(FakeOpenWebUI()))
    out = io.StringIO()
    assert cli.main(["doctor", *HTTP], out=out) == 0
    text = out.getvalue()
    assert "The config openwebui.toml is valid" in text
    assert "Reached Open WebUI 0.11.9." in text
    assert "Signed in as: Tester" in text and 'Models: ["leakdye-standin"]' in text
    assert "The question step needs {kb}" in text
    assert "Nothing is left from earlier runs." in text
    assert "Paths it can test: delete:file, delete:folder, replace:edit." in text
    assert "Ready to run." in text


def test_cleanup_by_run_id(monkeypatch: pytest.MonkeyPatch) -> None:
    fake = FakeOpenWebUI()
    a = adapter(OWUI, ToOpenWebUI(fake))
    run(a, run_id="feed1234")
    fake.kbs["kb-90"] = "leakdye-feed1234"  # left by a crash
    fake.files_["file-91"] = {"filename": "leakdye-feed1234-01.md", "text": "x"}
    fake.kbs["kb-92"] = "leakdye-beef5678"  # another run's
    fake.kbs["kb-93"] = "Team handbook"
    use(monkeypatch, ToOpenWebUI(fake))
    out = io.StringIO()
    assert cli.main(["cleanup", *HTTP, "feed1234"], out=out) == 0
    assert "Nothing from run feed1234 is left in Open WebUI 0.11.9." in out.getvalue()
    assert fake.kbs == {"kb-92": "leakdye-beef5678", "kb-93": "Team handbook"}
    assert fake.files_ == {}


# -- a different API shape ------------------------------------------------------------------------


def test_a_different_api_shape_with_its_own_config() -> None:
    careful = SimpleRag(key=KEY, token=TOKEN)
    careful.docs[100] = {"name": "theirs.md", "content": "Not part of the test."}
    events = run(adapter(SIMPLE, careful))
    s = states(events)
    assert s["delete:file"] == PASSED and s["replace:upload"] == PASSED
    assert s["new"] == PASSED and s["no_answer"] == PASSED
    skips = {e["check"]: e for e in events if e["type"] == "skip"}
    assert skips["delete:folder"]["offered"] is False
    assert skips["delete:twice"]["reason"] == "This config does not map it."
    assert skips["access"]["reason"] == "The http adapter can't run this check yet."
    assert s["delete:twice"] == NOT_TESTED
    # Whole-number ids went into the address; the earlier-chat questions kept one conversation.
    assert any(re.fullmatch(r"/v2/documents/\d+", p) for m, p in careful.seen if m == "DELETE")
    assert any(len(qs) > 1 for qs in careful.conversations.values())
    # Cleanup paged through the list and removed only the run's documents.
    assert careful.docs == {100: {"name": "theirs.md", "content": "Not part of the test."}}
    end = next(e for e in events if e["type"] == "cleanup")
    assert end["missing"] == [] and end["checked"] == 1 and end["left"] == []

    leaky = states(run(adapter(SIMPLE, SimpleRag(key=KEY, token=TOKEN, leaky_delete=True))))
    assert leaky["delete:file"] == FAILED


def test_the_list_stops_when_the_server_ignores_the_page() -> None:
    calls = []

    def same_every_page(method, url, headers, body, timeout, limit):  # type: ignore[no-untyped-def]
        calls.append(url)
        if "/v2/info" in url:
            return 200, b'{"build": {"version": "1"}}'
        return 200, b'{"data": [{"id": 1, "name": "leakdye-feed1234-01.md"}]}'

    a = adapter(SIMPLE, same_every_page)
    listing = a.config.cleanup[0].listing
    assert a.listing(listing, {"run": "feed1234", "space": "leakdye-feed1234"}) == [
        {"id": 1, "name": "leakdye-feed1234-01.md"}
    ]
    assert len(calls) == 3  # version, page 1, page 2 (the same again, so it stops)


# -- stored files attached to workspaces: delete bodies and "twice" by attaching again -----------


def test_a_file_attached_twice_and_removed_once_reproduces_the_known_answer() -> None:
    buggy = WorkspaceRag(token=TOKEN, remove_one_record=True)
    fixed = WorkspaceRag(token=TOKEN)
    events = run(adapter(WORKSPACE, buggy))
    leaky, sound = states(events), states(run(adapter(WORKSPACE, fixed)))
    assert leaky["delete:twice"] == FAILED and sound["delete:twice"] == PASSED
    for s in (leaky, sound):
        assert s["delete:file"] == PASSED and s["delete:folder"] == PASSED
        assert s["new"] == PASSED and s["no_answer"] == PASSED
    for fake in (buggy, fixed):
        # One upload per document; the twice document is attached twice and detached once.
        uploads = [b["name"] for m, p, b in fake.seen if (m, p) == ("POST", "/files")]
        assert len(uploads) == len(set(uploads)) == 4
        attached = [b["path"] for m, p, b in fake.seen if p.endswith("/attach")]
        detached = [b["path"] for m, p, b in fake.seen if p.endswith("/detach")]
        (twice,) = {x for x in attached if attached.count(x) == 2}
        assert detached.count(twice) == 1
        assert not (fake.files or fake.folders or fake.spaces or fake.records)
    assert "delete:twice adds the same stored document a second time" in events[0]["target_note"]


def test_two_uploads_miss_the_bug_that_attaching_again_finds(tmp_path: Path) -> None:
    text = WORKSPACE.read_text(encoding="utf-8")
    start = text.index("# delete:twice: the same stored file")
    end = text.index("[[remove.file]]")
    uploads = tmp_path / "workspace-uploads.toml"
    uploads.write_text(text[:start] + text[end:], encoding="utf-8")
    buggy = WorkspaceRag(token=TOKEN, remove_one_record=True)
    events = run(adapter(uploads, buggy))
    assert states(events)["delete:twice"] == PASSED  # each upload is its own stored file
    assert "same stored document" not in events[0]["target_note"]


def test_a_delete_sends_its_json_body() -> None:
    fake = WorkspaceRag(token=TOKEN)
    run(adapter(WORKSPACE, fake))
    deletes = [(p, b) for m, p, b in fake.seen if m == "DELETE"]
    assert ("/folders", {"name": "leakdye-feed1234-02"}) in deletes
    assert any(p == "/files" and len(b["paths"]) == 1 for p, b in deletes)


def test_a_request_body_over_the_limit_is_never_sent() -> None:
    fake = WorkspaceRag(token=TOKEN)
    a = adapter(WORKSPACE, fake)
    a.config = dataclasses.replace(a.config, max_request_bytes=1024)
    create = Request("test", "POST", "/folders", json={"name": "{place}"})
    delete = Request("test", "DELETE", "/folders", json={"name": "{place}"})
    a.call(create, {"place": "x" * 900})
    a.call(delete, {"place": "x" * 900})
    with pytest.raises(HttpError, match=r"more than 1024 \(\[limits\] max_request_bytes\)"):
        a.call(delete, {"place": "x" * 1100})
    assert len(fake.seen) == 3  # the version, the create and the first delete; not the second
    # A document too large for the limit stops the step that would upload it.
    big = make_document("feed1234", 1, FactMaker(43).fact())
    big = dataclasses.replace(big, text=big.text + "Filler text. " * 100)
    with pytest.raises(AdapterError, match="max_request_bytes"):
        a.add(big, "file", "leakdye-feed1234-01")
    assert not any(p == "/files" for m, p, b in fake.seen)


def test_no_request_body_is_written_anywhere(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    marker = "body-marker-3e9c51"
    text = WORKSPACE.read_text(encoding="utf-8").replace(
        'json = { name = "{place}" }\n\n[[remove.twice]]',
        f'json = {{ name = "{{place}}", note = "{marker}" }}\n\n[[remove.twice]]',
    )
    assert marker in text
    config = tmp_path / "workspace.toml"
    config.write_text(text, encoding="utf-8")
    out_dir = tmp_path / "out"
    out_dir.mkdir()
    fake = WorkspaceRag(token=TOKEN)
    use(monkeypatch, fake)
    args = ["http", "--config", str(config)]
    out = io.StringIO()
    assert cli.main(["plan", *args, "--seed", "43", "--out", str(out_dir)], out=out) == 0
    path = next(out_dir.glob("leakdye-plan-*.json"))
    run_ = ["run", "--plan", str(path), "--yes", "--out", str(out_dir)]
    run_ += ["--json", str(out_dir / "r.json"), "--junit", str(out_dir / "j.xml")]
    assert cli.main(run_, out=out) == 0
    assert any(b.get("note") == marker for m, p, b in fake.seen if m == "DELETE")
    written = {f.name: f.read_text(encoding="utf-8") for f in out_dir.iterdir() if f.is_file()}
    assert {"r.json", "j.xml"} <= set(written) and any(n.endswith(".html") for n in written)
    err = capsys.readouterr().err
    for name, body in [*written.items(), ("terminal", out.getvalue()), ("stderr", err)]:
        assert marker not in body, name


@pytest.mark.parametrize("reported", [b"null", b'""'])
def test_a_version_the_assistant_leaves_empty_is_named_unknown(reported: bytes) -> None:
    fake = SimpleRag(key=KEY, token=TOKEN)

    def send(method, url, headers, body, timeout, limit):  # type: ignore[no-untyped-def]
        if url.endswith("/v2/info"):
            return 200, b'{"build": {"version": ' + reported + b"}}"
        return fake(method, url, headers, body, timeout, limit)

    a = adapter(SIMPLE, send)
    assert a.capabilities().name == "Simple RAG version unknown"
    assert (True, "Reached Simple RAG version unknown.") in a.checkup()


@pytest.mark.parametrize("run_id", ["", "*", "a/b", "feed 1234", "x" * 40])
def test_cleanup_refuses_anything_but_a_run_id(run_id: str) -> None:
    with pytest.raises(HttpError, match="is not a run id"):
        adapter(SIMPLE, SimpleRag(key=KEY, token=TOKEN)).cleanup(run_id)


# -- secrets --------------------------------------------------------------------------------------


def test_no_secret_from_the_environment_is_written_anywhere(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    fake = SimpleRag(key=KEY, token=TOKEN, leaky_delete=True)
    use(monkeypatch, fake)
    summary = tmp_path / "summary.md"
    monkeypatch.setenv("GITHUB_STEP_SUMMARY", str(summary))
    args = ["http", "--config", str(SIMPLE)]
    out = io.StringIO()
    assert cli.main(["doctor", *args], out=out) == 0
    assert "Key in use: [token]" in out.getvalue()  # the server quoted the key back
    assert cli.main(["plan", *args, "--seed", "43", "--out", str(tmp_path)], out=out) == 0
    path = next(tmp_path.glob("leakdye-plan-*.json"))
    run_ = ["run", "--plan", str(path), "--yes", "--out", str(tmp_path)]
    run_ += ["--json", str(tmp_path / "r.json"), "--junit", str(tmp_path / "j.xml")]
    assert cli.main(run_, out=out) == 1
    assert cli.main(["cleanup", *args, read_plan(path)["run"]], out=out) == 0
    monkeypatch.setenv("SIMPLE_KEY", "a-wrong-key-quoted-back")  # the 403 quotes it on stderr
    monkeypatch.setattr(fake, "key", "a-different-key")
    assert cli.main(["doctor", *args], out=out) == 4
    written = {f.name: f.read_text(encoding="utf-8") for f in tmp_path.iterdir() if f.is_file()}
    assert {"r.json", "j.xml", "summary.md"} <= set(written)
    err = capsys.readouterr().err
    assert "key [token] is not valid" in err
    for name, text in [*written.items(), ("terminal", out.getvalue()), ("stderr", err)]:
        for secret in (TOKEN, KEY, "a-wrong-key-quoted-back"):
            assert secret not in text, name


def test_an_error_reply_is_cut_short_and_hides_secrets() -> None:
    a = adapter(SIMPLE, SimpleRag(key=KEY, token=TOKEN))
    req = Request("test", "GET", "/v2/fail")
    with pytest.raises(HttpError) as caught:
        a.call(req, {})
    message = str(caught.value)
    assert message.startswith("GET /v2/fail -> HTTP 500: Authorization was Bearer [token] xxx")
    assert TOKEN not in message and len(message) < 260


# -- where credentials may go ---------------------------------------------------------------------


def test_credentials_never_go_over_plain_http_to_a_public_host() -> None:
    fake = SimpleRag(key=KEY, token=TOKEN)
    with pytest.raises(AdapterError, match="allow_plain_http"):
        adapter(SIMPLE, fake, url="http://8.8.8.8:8080")
    assert fake.seen == []  # refused before anything was sent
    allowed = adapter(SIMPLE, fake, url="http://8.8.8.8:8080", options={"allow_plain_http": "yes"})
    assert allowed.plain_http
    assert (None, "The credentials go over plain HTTP, as allow_plain_http allows.") in (
        allowed.checkup()
    )
    assert not adapter(SIMPLE, fake, url="https://8.8.8.8").plain_http
    assert not adapter(SIMPLE, fake, url="http://10.1.2.3:8080").plain_http


@pytest.mark.parametrize(
    ("host", "addresses", "private"),
    [
        ("localhost", None, True),
        ("api.localhost", None, True),
        ("127.0.0.1", None, True),
        ("[::1]", None, True),
        ("192.168.1.20", None, True),
        ("169.254.1.1", None, True),
        ("8.8.8.8", None, False),
        ("openwebui", ["172.18.0.3"], True),
        ("chat.example.com", ["93.184.216.34"], False),
        ("split.example.com", ["10.0.0.5", "93.184.216.34"], False),
        ("nowhere.example", OSError, False),
    ],
)
def test_which_hosts_are_private(host: str, addresses: Any, private: bool) -> None:
    def resolve(name: str) -> list[str]:
        if addresses is OSError:
            raise OSError("no such host")
        assert addresses is not None, "an address literal must not be looked up"
        return list(addresses)

    assert private_host(host, resolve) is private


@pytest.mark.parametrize(
    ("target", "match"),
    [
        ({"config": None}, "needs --config"),
        ({"options": {"timeout": "5"}}, "no setting 'timeout'"),
        ({"url": "http://127.0.0.1:1/?x=1"}, "takes no query"),
        ({"url": "ftp://127.0.0.1"}, "is not an http"),
    ],
)
def test_connect_refuses_bad_settings(target: dict[str, Any], match: str) -> None:
    t = {"url": "", "model": MODEL, "config": str(SIMPLE), **target}
    with pytest.raises(AdapterError, match=match):
        connect(Target(**t), send=SimpleRag(key=KEY, token=TOKEN))


def test_a_missing_environment_variable_is_named(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.delenv("SIMPLE_KEY")
    with pytest.raises(AdapterError, match="set SIMPLE_KEY"):
        adapter(SIMPLE, SimpleRag(key=KEY, token=TOKEN))


def test_a_config_that_asks_a_model_needs_one() -> None:
    with pytest.raises(AdapterError, match="give --model"):
        connect(Target(url="", config=str(OWUI)), send=ToOpenWebUI(FakeOpenWebUI()))
