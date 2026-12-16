"""Loading and checking http adapter configs: every safety rule refuses its bad case before
anything is sent, and variables are filled in with their types kept."""

from __future__ import annotations

import textwrap
from pathlib import Path

import pytest

from leakdye.adapters.httpconfig import (
    DEFAULT_MAX_BYTES,
    DEFAULT_MAX_REQUEST_BYTES,
    DEFAULT_TIMEOUT_S,
    ConfigError,
    MissingVariable,
    load,
    render,
    secret_values,
)

APP = Path(__file__).resolve().parents[1]

# The smallest useful config. Each test changes one part of it.
BASE = """
[assistant]
name = "Tiny"
url = "http://127.0.0.1:9000"

[auth]
headers = { Authorization = "Bearer {env.TINY_TOKEN}" }

[[add]]
post = "/docs"
json = { name = "{doc.filename}", text = "{doc.text}" }
capture = { id = "$.id" }

[[remove.file]]
delete = "/docs/{id}"

[ask]
post = "/ask"
json = { q = "{question}" }
answer = "$.answer"

[[cleanup]]
list = { get = "/docs?page={page}", items = "$.items", pages = true }
match = { name = "$.name", starts_with = "{space}-" }
delete = "/docs/{item.id}"
"""


def write(tmp_path: Path, text: str, name: str = "c.toml") -> Path:
    path = tmp_path / name
    path.write_text(textwrap.dedent(text), encoding="utf-8")
    return path


def refused(tmp_path: Path, text: str, match: str) -> None:
    with pytest.raises(ConfigError, match=match):
        load(write(tmp_path, text))


def test_the_base_config_loads_with_safe_defaults(tmp_path: Path) -> None:
    c = load(write(tmp_path, BASE))
    assert c.name == "Tiny" and c.url == "http://127.0.0.1:9000"
    assert set(c.remove) == {"file"} and not c.change
    assert c.env_names == ["TINY_TOKEN"]
    assert c.timeout_s == DEFAULT_TIMEOUT_S and c.max_response_bytes == DEFAULT_MAX_BYTES
    assert c.max_request_bytes == DEFAULT_MAX_REQUEST_BYTES
    assert c.ask.conversation == "history" and c.ask.sources is None
    assert len(c.sha256) == 64


def test_the_worked_examples_load() -> None:
    owui = load(APP / "examples" / "openwebui.toml")
    assert set(owui.remove) == {"file", "folder"} and set(owui.change) == {"edit"}
    assert owui.env_names == ["LEAKDYE_TOKEN"] and len(owui.inventory) == 2
    simple = load(APP / "tests" / "configs" / "simple.toml")
    assert simple.ask.conversation == "id"
    assert simple.env_names == ["LEAKDYE_TOKEN", "SIMPLE_KEY"]
    twice = load(APP / "evidence" / "anythingllm-http" / "anythingllm-twice.toml")
    assert set(twice.remove) == {"twice"} and len(twice.add_again) == 1 and not twice.change


# -- secrets --------------------------------------------------------------------------------------


def test_a_literal_credential_in_auth_is_refused(tmp_path: Path) -> None:
    text = BASE.replace("Bearer {env.TINY_TOKEN}", "Bearer sk-live-123456")
    refused(tmp_path, text, "must come from an environment variable")


def test_auth_may_use_only_environment_variables(tmp_path: Path) -> None:
    text = BASE.replace("Bearer {env.TINY_TOKEN}", "Bearer {env.TINY_TOKEN}{run}")
    refused(tmp_path, text, r"only \{env.NAME\}")


@pytest.mark.parametrize("header", ["Authorization", "Cookie", "X-Api-Key", "api-key", "X-Token"])
def test_a_credential_header_outside_auth_is_refused(tmp_path: Path, header: str) -> None:
    text = BASE.replace('post = "/ask"', f'post = "/ask"\nheaders = {{ "{header}" = "abc" }}')
    refused(tmp_path, text, "carries credentials")


@pytest.mark.parametrize(
    "where",
    [
        ('q = "{question}"', 'q = "{env.TINY_TOKEN}"'),
        ('delete = "/docs/{id}"', 'delete = "/docs/{env.HOME}"'),
        ('post = "/ask"', 'post = "/ask"\nheaders = { X-Trace = "{env.TINY_TOKEN}" }'),
    ],
)
def test_environment_variables_outside_auth_are_refused(
    tmp_path: Path, where: tuple[str, str]
) -> None:
    refused(tmp_path, BASE.replace(*where), "only be used in")


def test_secret_values_reads_only_what_auth_names(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("TINY_TOKEN", "tiny-secret-value")
    monkeypatch.setenv("OTHER", "not-named")
    assert secret_values(write(tmp_path, BASE)) == ("tiny-secret-value",)
    assert secret_values(tmp_path / "missing.toml") == ()


# -- where requests go ----------------------------------------------------------------------------


@pytest.mark.parametrize(
    "path", ["https://evil.example/x", "//evil.example/x", "docs", "http:/x", "/x?u=https://e.x"]
)
def test_a_step_must_be_a_path_on_the_one_address(tmp_path: Path, path: str) -> None:
    refused(tmp_path, BASE.replace('post = "/ask"', f'post = "{path}"'), "must be a path")


def test_the_address_must_be_http_or_https(tmp_path: Path) -> None:
    refused(tmp_path, BASE.replace("http://127.0.0.1:9000", "ftp://x"), "http:// or https://")


# -- cleanup touches only the run -----------------------------------------------------------------


@pytest.mark.parametrize("match", ['starts_with = ""', 'starts_with = "leakdye-"', 'equals = "x"'])
def test_cleanup_must_match_on_the_run(tmp_path: Path, match: str) -> None:
    text = BASE.replace('starts_with = "{space}-"', match)
    refused(tmp_path, text, r"must include \{space\} or \{run\}")


def test_cleanup_needs_one_way_to_match(tmp_path: Path) -> None:
    text = BASE.replace('starts_with = "{space}-"', 'starts_with = "{space}-", equals = "{space}"')
    refused(tmp_path, text, "one of equals or starts_with")


def test_paging_needs_the_page_variable(tmp_path: Path) -> None:
    refused(tmp_path, BASE.replace("/docs?page={page}", "/docs"), r"needs \{page\}")


def test_a_list_may_only_read(tmp_path: Path) -> None:
    text = BASE.replace('{ get = "/docs?page={page}"', '{ post = "/docs?page={page}"')
    refused(tmp_path, text, "unknown key 'post'")


# -- structure ------------------------------------------------------------------------------------


@pytest.mark.parametrize(
    ("change", "match"),
    [
        (('[ask]\npost = "/ask"', '[ask]\npost = "/ask"\nstream = true'), "unknown key 'stream'"),
        (("[assistant]\n", "[assistant]\ncolour = 1\n"), "unknown key 'colour'"),
        (("[[remove.file]]", "[[remove.shared]]"), "unknown key 'shared'"),
        (("[[add]]\npost", "[[add]]\nget = '/x'\npost"), "exactly one of"),
        (('delete = "/docs/{id}"', 'get = "/docs/{id}"\njson = { a = 1 }'), "takes no body"),
        (('json = { q = "{question}" }', 'json = { q = 1 }\nform = { a = "b" }'), "one body"),
        (("capture = { id", "capture = { run"), "cannot be a capture name"),
        (('capture = { id = "$.id" }', 'capture = { id = "$..id" }'), "a name must follow"),
        (('answer = "$.answer"', 'answer = "answer"'), "starts with"),
    ],
)
def test_structure_mistakes_are_refused(
    tmp_path: Path, change: tuple[str, str], match: str
) -> None:
    refused(tmp_path, BASE.replace(*change, 1), match)


def test_a_delete_may_carry_a_json_body(tmp_path: Path) -> None:
    text = BASE.replace(
        '[[remove.file]]\ndelete = "/docs/{id}"',
        '[[remove.file]]\ndelete = "/docs"\njson = { ids = ["{id}"], doc = "{doc.filename}" }',
    ).replace(
        'delete = "/docs/{item.id}"',
        'delete = { delete = "/docs", json = { ids = ["{item.id}"], run = "{run}" } }',
    )
    c = load(write(tmp_path, text))
    (remove,) = c.remove["file"]
    assert remove.method == "DELETE" and remove.json == {"ids": ["{id}"], "doc": "{doc.filename}"}
    assert c.cleanup[0].delete.json == {"ids": ["{item.id}"], "run": "{run}"}


@pytest.mark.parametrize(
    "body", ['form = { id = "{id}" }', 'multipart = { file = { filename = "a", text = "b" } }']
)
def test_a_delete_body_must_be_json(tmp_path: Path, body: str) -> None:
    text = BASE.replace(
        '[[remove.file]]\ndelete = "/docs/{id}"', f'[[remove.file]]\ndelete = "/docs"\n{body}'
    )
    refused(tmp_path, text, "a delete request takes only a json body")


def test_a_delete_body_uses_only_known_variables(tmp_path: Path) -> None:
    text = BASE.replace(
        '[[remove.file]]\ndelete = "/docs/{id}"',
        '[[remove.file]]\ndelete = "/docs"\njson = { ids = ["{nope}"] }',
    )
    refused(tmp_path, text, r"remove.file\[1\]: \{nope\} has no value")
    secret = text.replace('"{nope}"', '"{env.TINY_TOKEN}"')
    refused(tmp_path, secret, "only be used in \\[auth\\]")


AGAIN = """
[[add_again]]
post = "/attach"
json = { id = "{id}", doc = "{doc.filename}" }
capture = { link = "$.link" }

[[remove.twice]]
delete = "/links/{link}"
json = { id = "{id}" }
"""


def test_twice_may_add_the_same_document_again(tmp_path: Path) -> None:
    c = load(write(tmp_path, BASE.replace("[ask]", AGAIN + "\n[ask]")))
    (again,) = c.add_again
    assert again.json == {"id": "{id}", "doc": "{doc.filename}"} and set(c.remove) == {
        "file",
        "twice",
    }
    assert load(write(tmp_path, BASE, "plain.toml")).add_again == ()


def test_adding_again_needs_the_twice_path(tmp_path: Path) -> None:
    no_twice = AGAIN.split("[[remove.twice]]")[0]
    refused(tmp_path, BASE.replace("[ask]", no_twice + "\n[ask]"), r"needs \[\[remove.twice\]\]")


@pytest.mark.parametrize(
    ("change", "match"),
    [
        (('id = "{id}", doc', 'id = "{nope}", doc'), r"add_again\[1\]: \{nope\} has no value"),
        (('json = { q = "{question}" }', 'json = { q = "{link}" }'), r"\{link\} has no value"),
    ],
)
def test_what_adding_again_may_use_and_who_sees_its_captures(
    tmp_path: Path, change: tuple[str, str], match: str
) -> None:
    refused(tmp_path, BASE.replace("[ask]", AGAIN + "\n[ask]").replace(*change, 1), match)
    file_link = BASE.replace('delete = "/docs/{id}"', 'delete = "/docs/{link}"', 1)
    refused(tmp_path, file_link.replace("[ask]", AGAIN + "\n[ask]"), r"\{link\} has no value")


def test_required_steps(tmp_path: Path) -> None:
    refused(tmp_path, BASE.split("[[add]]")[0], r"\[\[add\]\]: is required")
    no_ask = BASE.split("[ask]")[0] + "[[cleanup]]" + BASE.split("[[cleanup]]")[1]
    refused(tmp_path, no_ask, r"\[ask\]: is required")
    refused(tmp_path, BASE.split("[[cleanup]]")[0], r"\[\[cleanup\]\]: is required")
    no_paths = BASE.replace('[[remove.file]]\ndelete = "/docs/{id}"\n', "")
    refused(tmp_path, no_paths, "at least one")


def test_bad_toml_is_a_config_error(tmp_path: Path) -> None:
    refused(tmp_path, "[assistant\nname = 1", "not valid TOML")


# -- variables ------------------------------------------------------------------------------------


@pytest.mark.parametrize(
    ("change", "match"),
    [
        (('"{doc.text}"', '"{nope}"'), r"\{nope\} has no value"),
        (('q = "{question}"', 'q = "{id}"'), r"\{id\} has no value"),
        (('"/docs/{id}"', '"/docs/{item.id}"'), r"\{item.id\} has no value"),
        (('"/docs/{item.id}"', '"/docs/{id}"'), r"\{id\} has no value"),
        (('q = "{question}"', 'q = "{conversation}"'), r"\{conversation\} has no value"),
    ],
)
def test_unknown_variables_are_refused(tmp_path: Path, change: tuple[str, str], match: str) -> None:
    refused(tmp_path, BASE.replace(*change, 1), match)


def test_a_capture_is_known_only_after_the_step_that_takes_it(tmp_path: Path) -> None:
    text = BASE.replace(
        "[[add]]",
        '[[space]]\npost = "/spaces/{kb}"\ncapture = { kb = "$.id" }\n\n[[add]]',
    )
    refused(tmp_path, text, r"space\[1\]: \{kb\} has no value")


def test_conversation_id_mode_needs_its_path(tmp_path: Path) -> None:
    text = BASE.replace('answer = "$.answer"', 'answer = "$.answer"\nconversation = "id"')
    refused(tmp_path, text, "needs conversation_id")


# -- limits and paths -----------------------------------------------------------------------------


@pytest.mark.parametrize(
    ("limits", "match"),
    [
        ("timeout_s = 0", "more than 0"),
        ("timeout_s = 601", "at most 600"),
        ('timeout_s = "60"', "number of seconds"),
        ("max_response_bytes = 10", "whole number"),
        ("max_response_bytes = 1e9", "whole number"),
        ("max_request_bytes = 10", r"max_request_bytes: must be a whole number"),
        ("max_request_bytes = true", r"max_request_bytes: must be a whole number"),
        ("max_request_bytes = 200_000_000", r"max_request_bytes: must be a whole number"),
    ],
)
def test_limits_are_bounded(tmp_path: Path, limits: str, match: str) -> None:
    refused(tmp_path, BASE + f"\n[limits]\n{limits}\n", match)


def test_limits_can_be_set(tmp_path: Path) -> None:
    limits = "\n[limits]\ntimeout_s = 5\nmax_response_bytes = 2048\nmax_request_bytes = 4096\n"
    c = load(write(tmp_path, BASE + limits))
    assert c.timeout_s == 5.0 and c.max_response_bytes == 2048 and c.max_request_bytes == 4096


@pytest.mark.parametrize(
    ("paths", "match"),
    [
        ('not_offered = { "delete:everything" = "x" }', "is not a check id"),
        ('not_offered = { "delete:twice" = "" }', "non-empty text"),
        (
            'not_offered = { "delete:twice" = "a" }\nuntested = { "delete:twice" = "b" }',
            "both not_offered and untested",
        ),
        ('untested = { "delete:file" = "b" }', "mapped by a step"),
    ],
)
def test_path_reasons_are_checked(tmp_path: Path, paths: str, match: str) -> None:
    refused(tmp_path, BASE + f"\n[paths]\n{paths}\n", match)


# -- render ---------------------------------------------------------------------------------------


def test_a_whole_value_variable_keeps_its_type() -> None:
    v = {"messages": [{"role": "user", "content": "hi"}], "n": 3, "none": None}
    assert render("{messages}", v) == v["messages"]
    assert render("{n}", v) == 3
    assert render("{none}", v) is None
    body = {"m": "{messages}", "files": [{"id": "{n}"}], "flag": True}
    assert render(body, v) == {"m": v["messages"], "files": [{"id": 3}], "flag": True}


def test_a_variable_inside_text_is_put_in_as_text() -> None:
    v = {"n": 3, "l": [1, 2], "none": None, "doc": {"filename": "a b.md"}}
    assert render("page {n} of {l}", v) == "page 3 of [1, 2]"
    assert render("[{none}]", v) == "[]"
    assert render("{{literal}} {n}", v) == "{literal} 3"
    assert render("/files/{doc.filename}", v, quote=lambda t: t.replace(" ", "%20")) == (
        "/files/a%20b.md"
    )


def test_a_missing_variable_is_an_error_naming_it() -> None:
    with pytest.raises(MissingVariable, match=r"\{kb\}"):
        render("/k/{kb}", {})
    with pytest.raises(MissingVariable, match="no 'id' in item"):
        render("{item.id}", {"item": {"name": "x"}})
