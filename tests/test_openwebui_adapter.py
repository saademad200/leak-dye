"""The Open WebUI client against a fake server on loopback: request shapes and reply parsing."""

from __future__ import annotations

import json
import threading
from collections.abc import Iterator
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from typing import Any

import pytest

from leakdye.adapters.base import AdapterError
from leakdye.adapters.openwebui import OpenWebUI, OpenWebUIError

Seen = list[tuple[str, str, dict[str, str], bytes]]


def _fake(seen: Seen) -> type[BaseHTTPRequestHandler]:
    class Handler(BaseHTTPRequestHandler):
        def log_message(self, *args: Any) -> None:
            pass

        def _handle(self) -> None:
            n = int(self.headers.get("Content-Length") or 0)
            body = self.rfile.read(n) if n else b""
            seen.append((self.command, self.path, dict(self.headers), body))
            path = self.path.split("?")[0]
            out: Any
            if path == "/api/v1/auths/signup":
                out = {"token": "tok-1"}
            elif path == "/api/v1/files/":
                out = {"id": "file-1"}
            elif path == "/api/v1/knowledge/create":
                out = {"id": "kb-1"}
            elif path == "/api/v1/knowledge/kb-1/dirs/create":
                out = {"id": "dir-1"}
            elif path == "/api/chat/completions":
                question = json.loads(body)["messages"][0]["content"]
                if question == "boom":
                    self.send_response(500)
                    self.end_headers()
                    self.wfile.write(b'{"detail": "model unavailable"}')
                    return
                out = {
                    "choices": [{"message": {"content": "The Brakkvik allowance is 4,172."}}],
                    "sources": [
                        {"metadata": [{"name": "a.md"}, {"name": "a.md"}]},
                        {"metadata": [{"source": "b.md"}]},
                    ],
                }
            else:
                out = {"status": True}
            data = json.dumps(out).encode()
            self.send_response(200)
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(data)))
            self.end_headers()
            self.wfile.write(data)

        do_GET = do_POST = do_DELETE = _handle

    return Handler


@pytest.fixture
def server() -> Iterator[tuple[OpenWebUI, Seen]]:
    seen: Seen = []
    httpd = ThreadingHTTPServer(("127.0.0.1", 0), _fake(seen))
    thread = threading.Thread(target=httpd.serve_forever, daemon=True)
    thread.start()
    try:
        yield OpenWebUI(f"http://127.0.0.1:{httpd.server_address[1]}", timeout=5), seen
    finally:
        httpd.shutdown()
        httpd.server_close()


def test_sign_up_keeps_the_token_and_sends_it(server: tuple[OpenWebUI, Seen]) -> None:
    client, seen = server
    client.sign_up("Tester", "tester@example.com", "pw")
    client.create_knowledge("kb", "test")
    assert seen[-1][2].get("Authorization") == "Bearer tok-1"


def test_upload_is_multipart_and_waits_for_processing(server: tuple[OpenWebUI, Seen]) -> None:
    client, seen = server
    assert client.upload("leakdye-x-01.md", "# Title\nThe value is 4,172.") == "file-1"
    method, path, headers, body = seen[-1]
    assert method == "POST"
    assert "process_in_background=false" in path
    assert headers["Content-Type"].startswith("multipart/form-data; boundary=")
    assert b'filename="leakdye-x-01.md"' in body and b"The value is 4,172." in body


def test_folder_delete_also_deletes_its_files(server: tuple[OpenWebUI, Seen]) -> None:
    client, seen = server
    client.delete_folder("kb-1", "dir-1")
    method, path, _, _ = seen[-1]
    assert (method, path) == ("DELETE", "/api/v1/knowledge/kb-1/dirs/dir-1/delete?move_files=false")


def test_add_file_into_a_folder(server: tuple[OpenWebUI, Seen]) -> None:
    client, seen = server
    client.add_file("kb-1", "file-1", "dir-1")
    assert json.loads(seen[-1][3]) == {"file_id": "file-1", "directory_id": "dir-1"}


def test_ask_attaches_the_collection_and_lists_sources_once(
    server: tuple[OpenWebUI, Seen],
) -> None:
    client, seen = server
    reply = client.ask("leakdye-standin", "What is the Brakkvik allowance?", "kb-1")
    sent = json.loads(seen[-1][3])
    assert sent["files"] == [{"type": "collection", "id": "kb-1"}]
    assert sent["stream"] is False
    assert reply.text == "The Brakkvik allowance is 4,172."
    assert reply.sources == ("a.md", "b.md")
    assert reply.error is None


def test_ask_turns_a_server_error_into_an_error_reply(server: tuple[OpenWebUI, Seen]) -> None:
    client, _ = server
    reply = client.ask("leakdye-standin", "boom", "kb-1")
    assert reply.text == "" and reply.sources == ()
    assert reply.error is not None and "HTTP 500" in reply.error


def test_other_calls_raise_on_server_errors() -> None:
    client = OpenWebUI("http://127.0.0.1:9", timeout=1)  # discard port: nothing listens
    with pytest.raises(OpenWebUIError, match="POST /api/v1/knowledge/create"):
        client.create_knowledge("kb", "test")
    assert issubclass(OpenWebUIError, AdapterError)
