"""The http adapter's own sender, against a small server on 127.0.0.1 (this machine only):
redirects never take the credentials to another address, and a reply that is too big or too
slow is an error, never a pass."""

from __future__ import annotations

import json
import threading
import time
from collections.abc import Iterator
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

import pytest

from leakdye.adapters.httpapi import HttpError, UrllibTransport, _origin


class Handler(BaseHTTPRequestHandler):
    def log_message(self, *args: object) -> None:  # keep test output quiet
        pass

    def send(self, code: int, body: bytes, length: bool = True, **headers: str) -> None:
        self.send_response(code)
        for k, v in headers.items():
            self.send_header(k.replace("_", "-"), v)
        if length:
            self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def do_GET(self) -> None:
        port = self.server.server_port  # type: ignore[attr-defined]
        path = self.path
        if path == "/ok":
            auth = self.headers.get("Authorization", "")
            self.send(200, json.dumps({"ok": True, "auth": auth}).encode())
        elif path == "/same":
            self.send(302, b"", Location="/ok")
        elif path == "/away":
            self.send(302, b"", Location=f"http://127.0.0.2:{port}/ok")
        elif path == "/scheme":
            self.send(302, b"", Location=f"https://127.0.0.1:{port}/ok")
        elif path == "/big":
            self.send(200, b"x" * 5000)
        elif path == "/big-stream":
            self.send(200, b"x" * 5000, length=False)
        elif path == "/slow":
            time.sleep(1.0)
            self.send(200, b"{}")
        elif path == "/drip":
            self.send_response(200)
            self.send_header("Content-Length", "20")
            self.end_headers()
            for _ in range(20):
                self.wfile.write(b"x")
                self.wfile.flush()
                time.sleep(0.1)
        elif path == "/busy":
            self.send(503, b"busy " * 400)
        else:
            self.send(404, b"{}")


@pytest.fixture(scope="module")
def base() -> Iterator[str]:
    server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
    server.daemon_threads = True
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    yield f"http://127.0.0.1:{server.server_address[1]}"
    server.shutdown()
    server.server_close()


def get(base: str, path: str, timeout: float = 5.0, limit: int = 100_000) -> tuple[int, bytes]:
    send = UrllibTransport(_origin(base))
    return send("GET", base + path, {"Authorization": "Bearer t0k3n"}, None, timeout, limit)


def test_a_plain_reply(base: str) -> None:
    status, body = get(base, "/ok")
    assert status == 200 and json.loads(body) == {"ok": True, "auth": "Bearer t0k3n"}


def test_a_redirect_on_the_same_address_is_followed(base: str) -> None:
    status, body = get(base, "/same")
    assert status == 200 and json.loads(body)["auth"] == "Bearer t0k3n"


@pytest.mark.parametrize("path", ["/away", "/scheme"])
def test_a_redirect_to_another_address_is_refused(base: str, path: str) -> None:
    with pytest.raises(HttpError, match="redirected to another address"):
        get(base, path)


@pytest.mark.parametrize("path", ["/big", "/big-stream"])
def test_a_reply_over_the_size_limit_is_an_error(base: str, path: str) -> None:
    with pytest.raises(HttpError, match="larger than 1024 bytes"):
        get(base, path, limit=1024)
    assert len(get(base, path, limit=5000)[1]) == 5000


def test_a_slow_reply_is_an_error(base: str) -> None:
    with pytest.raises(HttpError, match=r"no reply within 0.3 s"):
        get(base, "/slow", timeout=0.3)


def test_a_reply_that_drips_past_the_limit_is_an_error(base: str) -> None:
    start = time.monotonic()
    with pytest.raises(HttpError, match="no reply within"):
        get(base, "/drip", timeout=0.35)
    assert time.monotonic() - start < 1.5  # stopped near the limit, not after all 2 s


def test_an_error_status_is_returned_with_a_short_body(base: str) -> None:
    status, body = get(base, "/busy")
    assert status == 503 and 0 < len(body) <= 800


def test_nothing_listening_is_an_error(base: str) -> None:
    import socket

    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        port = s.getsockname()[1]
    closed = f"http://127.0.0.1:{port}"
    with pytest.raises(HttpError):
        get(closed, "/ok", timeout=2)
