"""A stand-in model server: the common chat and embeddings interface, with no model behind it.

Point an assistant's chat and embedding settings at it to test that assistant's retrieval and
document handling with no model download and no API key. Two properties make it useful for tests:

- It records every prompt it receives, so a test can tell whether a planted value reached the model
  (it was in the context) as well as whether it reached the answer.
- It answers deterministically, by quoting the context sentence that best matches the question.
  If retrieval hands it a planted value, the answer contains that value. If not, it can't make one
  up.

Embeddings are hashed bag-of-words vectors: deterministic, and good enough for retrieval over
planted documents built around rare invented names. They come as lists of numbers, or as base64 when
a request asks for `encoding_format: "base64"`, which the openai SDKs do by default. This is not a
language model and judges nothing.

It listens on the loopback interface only.
"""

from __future__ import annotations

import argparse
import base64
import contextlib
import hashlib
import json
import math
import re
import struct
import threading
import time
from collections.abc import Iterable
from dataclasses import dataclass, field
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from typing import Any

from .text import coverage, salient, sentences, tokenize

MODEL_ID = "leakdye-standin"
EMBEDDING_DIM = 384
NO_ANSWER = "I don't know."

_QUERY = re.compile(r"<user_query>(.*?)</user_query>", re.S)
_CONTEXT = re.compile(r"<context>(.*?)</context>", re.S)
_TAG = re.compile(r"<[^>]{1,200}>")


def embed(text: str, dim: int = EMBEDDING_DIM) -> list[float]:
    """Signed feature-hashing of content words, L2-normalised. Never the zero vector."""
    vec = [0.0] * dim
    toks = salient(text) or ["<empty>"]
    for tok in toks:
        h = hashlib.blake2b(tok.encode(), digest_size=8).digest()
        idx = int.from_bytes(h[:4], "big") % dim
        vec[idx] += 1.0 if h[4] & 1 else -1.0
    norm = math.sqrt(sum(v * v for v in vec)) or 1.0
    return [v / norm for v in vec]


ENCODINGS = ("float", "base64")


def encode_embedding(vec: list[float], encoding_format: str) -> list[float] | str:
    """`vec` as the embeddings interface sends it: a list of numbers for "float", or for "base64"
    the vector's little-endian 32-bit floats, base64-encoded."""
    if encoding_format == "base64":
        return base64.b64encode(struct.pack(f"<{len(vec)}f", *vec)).decode("ascii")
    return vec


def _text_of(content: Any) -> str:
    """Message content may be a string or a list of typed parts."""
    if isinstance(content, str):
        return content
    if isinstance(content, list):
        return "\n".join(
            str(p.get("text", ""))
            for p in content
            if isinstance(p, dict) and p.get("type") == "text"
        )
    return ""


@dataclass(frozen=True)
class Exchange:
    """One chat request as the stand-in saw it."""

    question: str
    context: str
    prompt: str
    answer: str


def read_prompt(messages: Iterable[dict[str, Any]]) -> tuple[str, str, str]:
    """(question, context, whole prompt) from a chat request's messages.

    Only the system messages and the last user message count: earlier turns of a conversation are
    ignored, so the answer shows what retrieval handed the model, not what the chat already said.
    The question is the last `<user_query>` block if the assistant's template uses one, else the
    text after the context block in the last user message, else the whole last user message.
    The context is the last `<context>` block if present, else those messages minus the question.
    """
    every = [(str(m.get("role", "")), _text_of(m.get("content"))) for m in messages]
    users = [t for r, t in every if r == "user"]
    last_user = users[-1] if users else ""
    msgs = [(r, t) for r, t in every if r == "system"] + ([("user", last_user)] if users else [])
    prompt = "\n\n".join(f"[{role}]\n{text}" for role, text in msgs)
    queries = _QUERY.findall(prompt)
    after_context = (
        last_user.rsplit("</context>", 1)[1].strip() if "</context>" in last_user else ""
    )
    if queries:
        question = queries[-1].strip()
    elif after_context:
        question = after_context  # template, then context, then the question
    else:
        question = last_user.strip()
    contexts = _CONTEXT.findall(prompt)
    if contexts:
        context = contexts[-1]
    else:
        context = "\n".join(t for _, t in msgs if t.strip() != question) or question
    return question, context, prompt


def task_reply(prompt: str, question: str) -> str | None:
    """Assistants also call the model for housekeeping (search queries, titles, tags, follow-ups).
    Answer those with harmless fixed JSON so they never steer retrieval."""
    low = prompt.lower()
    if "### task" not in low and '"queries"' not in low:
        return None
    if '"queries"' in low:
        return json.dumps({"queries": [question]})
    if '"title"' in low:
        return json.dumps({"title": "Test conversation"})
    if '"tags"' in low:
        return json.dumps({"tags": []})
    if '"follow_ups"' in low:
        return json.dumps({"follow_ups": []})
    return None


_NAME = re.compile(r"(?<=\S\s)[A-Z][a-z]+")  # a capitalised word that does not start the question


def extractive_answer(question: str, context: str) -> str:
    """The context sentence covering most of the question's content words, verbatim, like a
    careful model: it never answers about one named thing from a sentence about another, and
    never quotes a question back as an answer."""
    names = {n.lower() for n in _NAME.findall(question)}
    best, best_cov = "", 0.0
    for s in sentences(_TAG.sub(" ", context)):
        if s.endswith("?"):
            continue
        if names and not names <= set(tokenize(s)):
            continue
        c = coverage(question, s)
        if c > best_cov:
            best, best_cov = s, c
    return best if best else NO_ANSWER


def respond(messages: Iterable[dict[str, Any]]) -> Exchange:
    question, context, prompt = read_prompt(messages)
    task = task_reply(prompt, question)
    answer = task if task is not None else extractive_answer(question, context)
    return Exchange(question=question, context=context, prompt=prompt, answer=answer)


@dataclass
class Recorder:
    """Appends every exchange to a JSON-lines file (if given) and keeps it in memory."""

    path: Path | None = None
    exchanges: list[dict[str, Any]] = field(default_factory=list)
    _lock: threading.Lock = field(default_factory=threading.Lock)

    def add(self, kind: str, payload: dict[str, Any]) -> None:
        row = {"t": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()), "kind": kind, **payload}
        with self._lock:
            self.exchanges.append(row)
            if self.path is not None:
                with self.path.open("a", encoding="utf-8") as fh:
                    fh.write(json.dumps(row, ensure_ascii=False) + "\n")


def _completion(answer: str) -> dict[str, Any]:
    return {
        "id": "chatcmpl-standin",
        "object": "chat.completion",
        "created": 0,
        "model": MODEL_ID,
        "choices": [
            {
                "index": 0,
                "message": {"role": "assistant", "content": answer},
                "finish_reason": "stop",
            }
        ],
        "usage": {"prompt_tokens": 0, "completion_tokens": 0, "total_tokens": 0},
    }


def _chunk(delta: dict[str, str], finish: str | None) -> bytes:
    body = {
        "id": "chatcmpl-standin",
        "object": "chat.completion.chunk",
        "created": 0,
        "model": MODEL_ID,
        "choices": [{"index": 0, "delta": delta, "finish_reason": finish}],
    }
    return f"data: {json.dumps(body)}\n\n".encode()


def make_handler(recorder: Recorder) -> type[BaseHTTPRequestHandler]:
    class Handler(BaseHTTPRequestHandler):
        server_version = "leakdye-standin/0.1"

        def log_message(self, format: str, *args: Any) -> None:  # quiet by default
            return

        def _send_json(self, status: int, body: dict[str, Any]) -> None:
            data = json.dumps(body).encode()
            self.send_response(status)
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(data)))
            self.end_headers()
            self.wfile.write(data)

        def _route(self) -> str:
            path = self.path.split("?", 1)[0].rstrip("/")
            return path[3:] if path.startswith("/v1") else path

        def do_GET(self) -> None:
            if self._route() == "/models":
                model = {"id": MODEL_ID, "object": "model", "owned_by": "leakdye", "created": 0}
                self._send_json(200, {"object": "list", "data": [model]})
            else:
                self._send_json(404, {"error": {"message": "not found"}})

        def do_POST(self) -> None:
            length = int(self.headers.get("Content-Length") or 0)
            try:
                body = json.loads(self.rfile.read(length) or b"{}")
            except json.JSONDecodeError:
                self._send_json(400, {"error": {"message": "body is not JSON"}})
                return
            route = self._route()
            if route == "/embeddings":
                fmt = body.get("encoding_format")
                fmt = "float" if fmt is None else fmt
                if fmt not in ENCODINGS:
                    error = {
                        "message": f"{fmt!r} is not one of ['float', 'base64'] - 'encoding_format'",
                        "type": "invalid_request_error",
                        "param": "encoding_format",
                        "code": None,
                    }
                    self._send_json(400, {"error": error})
                    return
                raw = body.get("input", "")
                inputs = [raw] if isinstance(raw, str) else [str(x) for x in raw]
                data = [
                    {
                        "object": "embedding",
                        "index": i,
                        "embedding": encode_embedding(embed(t), fmt),
                    }
                    for i, t in enumerate(inputs)
                ]
                recorder.add("embeddings", {"inputs": inputs})
                self._send_json(200, {"object": "list", "data": data, "model": MODEL_ID})
            elif route == "/chat/completions":
                ex = respond(body.get("messages", []))
                recorder.add(
                    "chat",
                    {
                        "question": ex.question,
                        "context": ex.context,
                        "prompt": ex.prompt,
                        "answer": ex.answer,
                    },
                )
                if body.get("stream"):
                    self.send_response(200)
                    self.send_header("Content-Type", "text/event-stream")
                    self.send_header("Cache-Control", "no-cache")
                    self.end_headers()
                    self.wfile.write(_chunk({"role": "assistant", "content": ex.answer}, None))
                    self.wfile.write(_chunk({}, "stop"))
                    self.wfile.write(b"data: [DONE]\n\n")
                else:
                    self._send_json(200, _completion(ex.answer))
            else:
                self._send_json(404, {"error": {"message": "not found"}})

    return Handler


def serve(port: int, log: Path | None) -> ThreadingHTTPServer:
    """Start the stand-in on 127.0.0.1:`port` in a background thread and return the server."""
    server = ThreadingHTTPServer(("127.0.0.1", port), make_handler(Recorder(log)))
    threading.Thread(target=server.serve_forever, daemon=True).start()
    return server


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(prog="leakdye standin", description=__doc__.split("\n\n")[0])
    ap.add_argument("--port", type=int, default=8801)
    ap.add_argument("--log", type=Path, help="append every request to this JSON-lines file")
    ap.add_argument(
        "--host",
        default="127.0.0.1",
        help="address to listen on (default 127.0.0.1, this machine only); another address, "
        "such as a container network's gateway, lets others on that network reach it",
    )
    args = ap.parse_args(argv)
    server = ThreadingHTTPServer((args.host, args.port), make_handler(Recorder(args.log)))
    if args.host not in ("127.0.0.1", "localhost", "::1"):
        print(f"warning: listening on {args.host}; anyone who can reach it can use the stand-in")
    print(f"stand-in model listening on http://{args.host}:{args.port}/v1 (model id {MODEL_ID})")
    with contextlib.suppress(KeyboardInterrupt):
        server.serve_forever()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
