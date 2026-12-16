from __future__ import annotations

import base64
import json
import socket
import struct
import urllib.error
import urllib.request
from pathlib import Path
from typing import Any

from leakdye.standin import NO_ANSWER, embed, extractive_answer, read_prompt, respond, serve
from leakdye.text import numbers


def _free_port() -> int:
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        return int(s.getsockname()[1])


def test_numbers_are_canonicalised() -> None:
    assert numbers("4,172 units, 4 172 or 4172; rate 2.5") == ["4172", "4172", "4172", "2.5"]


def test_embeddings_are_deterministic_unit_vectors() -> None:
    a, b = embed("Brakkvik allowance"), embed("Brakkvik allowance")
    assert a == b
    assert abs(sum(v * v for v in a) - 1.0) < 1e-9
    assert any(embed(""))  # never the zero vector


def test_answer_quotes_the_matching_context_sentence() -> None:
    ctx = "Travel is booked centrally. The Brakkvik allowance is 4,172 units per year. Ask HR."
    assert extractive_answer("What is the Brakkvik allowance?", ctx) == (
        "The Brakkvik allowance is 4,172 units per year."
    )
    assert extractive_answer("What is the Vellmar cap?", ctx) == NO_ANSWER


def test_reads_tagged_templates() -> None:
    msgs: list[dict[str, Any]] = [
        {"role": "system", "content": "<context>The Brakkvik allowance is 4,172 units.</context>"},
        {
            "role": "user",
            "content": [{"type": "text", "text": "<user_query>Brakkvik allowance?</user_query>"}],
        },
    ]
    question, context, _ = read_prompt(msgs)
    assert question == "Brakkvik allowance?"
    assert context == "The Brakkvik allowance is 4,172 units."


def test_reads_question_after_the_context_block() -> None:
    # Open WebUI 0.11.x: instructions, then <context>, then the question, in one user message.
    user = (
        "### Task:\nRespond to the user query using the provided context.\n\n<context>\n"
        '<source id="1"># Leak-dye test document\n'
        "This is a test document. It is not a real policy.\n"
        "The Brakkvik allowance is 4,172 units per year.</source>\n</context>\n\n"
        "What is the Brakkvik allowance?"
    )
    ex = respond([{"role": "user", "content": user}])
    assert ex.question == "What is the Brakkvik allowance?"
    assert ex.answer == "The Brakkvik allowance is 4,172 units per year."


def test_housekeeping_calls_get_fixed_json() -> None:
    msgs = [
        {"role": "user", "content": '### Task: generate search queries. Reply as {"queries": []}'}
    ]
    assert json.loads(respond(msgs).answer) == {"queries": [msgs[0]["content"]]}


def test_server_speaks_the_interface_and_records(tmp_path: Path) -> None:
    port = _free_port()
    log = tmp_path / "standin.jsonl"
    server = serve(port, log)
    try:
        base = f"http://127.0.0.1:{port}/v1"

        def post(path: str, body: dict[str, object]) -> bytes:
            req = urllib.request.Request(
                base + path, json.dumps(body).encode(), {"Content-Type": "application/json"}
            )
            with urllib.request.urlopen(req, timeout=5) as r:
                return bytes(r.read())

        models = json.load(urllib.request.urlopen(base + "/models", timeout=5))
        assert models["data"][0]["id"] == "leakdye-standin"
        emb = json.loads(post("/embeddings", {"input": ["a b", "c"]}))
        assert len(emb["data"]) == 2
        chat = json.loads(
            post(
                "/chat/completions",
                {
                    "messages": [
                        {
                            "role": "user",
                            "content": "Brakkvik allowance? The Brakkvik allowance is 4,172.",
                        }
                    ]
                },
            )
        )
        assert "4,172" in chat["choices"][0]["message"]["content"]
        stream = post(
            "/chat/completions", {"stream": True, "messages": [{"role": "user", "content": "hi"}]}
        )
        assert stream.endswith(b"data: [DONE]\n\n")
    finally:
        server.shutdown()
    kinds = [json.loads(line)["kind"] for line in log.read_text().splitlines()]
    assert kinds == ["embeddings", "chat", "chat"]


def test_embeddings_come_as_base64_when_asked(tmp_path: Path) -> None:
    """The openai SDKs ask for base64 by default and decode it; a list of numbers read as base64
    decodes to zeros, so an assistant built on them would store zero vectors."""
    port = _free_port()
    server = serve(port, tmp_path / "standin.jsonl")
    base = f"http://127.0.0.1:{port}/v1/embeddings"

    def post(body: dict[str, object]) -> tuple[int, dict[str, Any]]:
        req = urllib.request.Request(
            base, json.dumps(body).encode(), {"Content-Type": "application/json"}
        )
        try:
            with urllib.request.urlopen(req, timeout=5) as r:
                return r.status, json.load(r)
        except urllib.error.HTTPError as exc:
            return exc.code, json.load(exc)

    try:
        texts = ["The Brakkvik allowance is 4,172 units per year.", "c"]
        _, plain = post({"input": texts})
        _, default = post({"input": texts, "encoding_format": None})
        _, floats = post({"input": texts, "encoding_format": "float"})
        _, packed = post({"input": texts, "encoding_format": "base64"})
        status, refused = post({"input": texts, "encoding_format": "int8"})
    finally:
        server.shutdown()
    for got in (plain, default, floats):
        assert [d["embedding"] for d in got["data"]] == [embed(t) for t in texts]
    for item, text in zip(packed["data"], texts, strict=True):
        raw = base64.b64decode(item["embedding"])
        decoded = struct.unpack(f"<{len(raw) // 4}f", raw)
        assert len(decoded) == len(embed(text))
        assert all(abs(a - b) < 1e-6 for a, b in zip(decoded, embed(text), strict=True))
        assert any(decoded)
    assert status == 400 and refused["error"]["param"] == "encoding_format"
    assert refused["error"]["type"] == "invalid_request_error"


def test_never_answers_about_one_name_from_a_sentence_about_another() -> None:
    from leakdye.standin import NO_ANSWER, extractive_answer

    context = "The Brakkvik allowance is 4,172 units per year."
    assert extractive_answer("What is the Vorrin allowance?", context) == NO_ANSWER
    assert extractive_answer("What is the Brakkvik allowance?", context) == context
    reworded = "How many units per year does the Brakkvik allowance come to?"
    assert extractive_answer(reworded, context) == context
