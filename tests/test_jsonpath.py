"""The JSON-path subset used by http adapter configs: a parser, never eval."""

from __future__ import annotations

import pytest

from leakdye.jsonpath import MAX_LENGTH, PathError, parse

DOC = {
    "id": 7,
    "choices": [{"message": {"content": "Hello"}}, {"message": {"content": "Again"}}],
    "sources": [
        {"metadata": [{"name": "a.md"}, {"name": "b.md"}]},
        {"metadata": [{"name": "c.md"}]},
    ],
    "key with spaces": {"x-y": 1},
    "odd]key.'\"": 2,
    "map": {"one": 1, "two": 2},
}


@pytest.mark.parametrize(
    ("path", "found"),
    [
        ("$", [DOC]),
        ("$.id", [7]),
        ("$.choices[0].message.content", ["Hello"]),
        ("$.choices[-1].message.content", ["Again"]),
        ("$.choices[*].message.content", ["Hello", "Again"]),
        ("$.sources[*].metadata[*].name", ["a.md", "b.md", "c.md"]),
        ('$["key with spaces"]["x-y"]', [1]),
        ("$['key with spaces'].x-y", [1]),
        ("$['odd]key.\\'\"']", [2]),
        ("$.map[*]", [1, 2]),
    ],
)
def test_paths_find_what_they_name(path: str, found: list[object]) -> None:
    assert parse(path).find(DOC) == found


@pytest.mark.parametrize(
    "path",
    [
        "$.nope",
        "$.choices[5].message",
        "$.choices[-3]",
        "$.id.deeper",
        "$.id[0]",
        "$.choices.message",
        "$.map[0]",
        "$.sources[*].missing[*]",
    ],
)
def test_a_path_that_matches_nothing_gives_nothing(path: str) -> None:
    p = parse(path)
    assert p.find(DOC) == []
    with pytest.raises(PathError, match="matched nothing"):
        p.one(DOC)


@pytest.mark.parametrize(
    "path",
    [
        "",
        "id",
        "a.b",
        "$.",
        "$..id",
        "$.1abc",
        "$[",
        "$[1",
        "$[a]",
        "$[]",
        "$[*",
        "$['x",
        "$['x'",
        "$['x'.y",
        "$.a b",
        "$.a[0]x",
        "$ .a",
        "$.__import__('os')",
        "$[1+1]",
        "$[10000000000]",
    ],
)
def test_malformed_paths_are_refused(path: str) -> None:
    with pytest.raises(PathError):
        parse(path)


@pytest.mark.parametrize("value", [None, 1, ["$.a"], {"$": 1}])
def test_a_path_must_be_text(value: object) -> None:
    with pytest.raises(PathError, match="must be text"):
        parse(value)


def test_a_very_long_path_is_refused() -> None:
    with pytest.raises(PathError, match="at most"):
        parse("$" + ".a" * MAX_LENGTH)


def test_many_says_whether_a_path_can_match_several_values() -> None:
    assert parse("$.a[*].b").many
    assert not parse("$.a[0].b").many
