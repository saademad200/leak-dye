"""The `http` adapter: any assistant with an HTTP API, described by a config file.

The config (see `docs/adapters/http.md` and `httpconfig.py`) lists the requests for each step the
kit takes. This module sends them, keeps the values each reply hands back for later requests, and
turns replies into answers and source lists. Standard library only.

Credentials come only from environment variables named in the config's `[auth]`, go only to the
one address the config or `--url` gives, and are hidden in every message this module raises.
"""

from __future__ import annotations

import ipaddress
import json
import os
import re
import secrets
import socket
import time
import urllib.error
import urllib.parse
import urllib.request
from collections.abc import Callable, Mapping
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Protocol

from ..jsonpath import PathError
from ..plant import TestDocument
from ..transcript import scrub
from .base import AdapterError, Capabilities, Reply, Target
from .httpconfig import (
    CHANGE_PATHS,
    CHECK_IDS,
    REMOVE_PATHS,
    Config,
    Listing,
    MissingVariable,
    Request,
    load,
    names_in,
    render,
)
from .openwebui import StandinLog

OPTIONS = ("allow_plain_http",)
EXCERPT = 200
_RUN_ID = re.compile(r"[A-Za-z0-9]{4,32}")
_RUN_CHECKS = {f"delete:{p}" for p in REMOVE_PATHS} | {f"replace:{p}" for p in CHANGE_PATHS}
DOCTOR_QUESTION = "Reply with the word ready."


class HttpError(AdapterError):
    pass


# -- sending --------------------------------------------------------------------------------------


class Transport(Protocol):
    def __call__(
        self,
        method: str,
        url: str,
        headers: Mapping[str, str],
        body: bytes | None,
        timeout: float,
        limit: int,
    ) -> tuple[int, bytes]:
        """Send one request; return the status and at most `limit` bytes of the body."""
        ...


def _origin(url: str) -> tuple[str, str, int | None]:
    parts = urllib.parse.urlsplit(url)
    port = parts.port or {"http": 80, "https": 443}.get(parts.scheme)
    return parts.scheme, (parts.hostname or "").lower(), port


class _SameOriginRedirects(urllib.request.HTTPRedirectHandler):
    """Follows a redirect only to the same scheme, host and port, so the credentials never go to
    another address."""

    def __init__(self, origin: tuple[str, str, int | None]) -> None:
        self.origin = origin

    def redirect_request(  # type: ignore[no-untyped-def]
        self, req, fp, code, msg, headers, newurl
    ):
        if _origin(newurl) != self.origin:
            where = urllib.parse.urlsplit(newurl).hostname or newurl
            raise HttpError(
                f"the reply redirected to another address ({where}); the kit does not follow it, "
                "so the credentials stay with the assistant"
            )
        return super().redirect_request(req, fp, code, msg, headers, newurl)


@dataclass(frozen=True)
class UrllibTransport:
    origin: tuple[str, str, int | None]

    def __call__(
        self,
        method: str,
        url: str,
        headers: Mapping[str, str],
        body: bytes | None,
        timeout: float,
        limit: int,
    ) -> tuple[int, bytes]:
        opener = urllib.request.build_opener(_SameOriginRedirects(self.origin))
        req = urllib.request.Request(url, data=body, method=method, headers=dict(headers))
        start = time.monotonic()
        late = f"no reply within {timeout:g} s ([limits] timeout_s)"
        try:
            with opener.open(req, timeout=timeout) as resp:
                return int(resp.status), _read(resp, start, timeout, limit, late)
        except urllib.error.HTTPError as exc:
            return int(exc.code), exc.read(4 * EXCERPT)
        except TimeoutError as exc:
            raise HttpError(late) from exc
        except urllib.error.URLError as exc:
            if isinstance(exc.reason, TimeoutError):
                raise HttpError(late) from exc
            raise HttpError(str(exc.reason)) from exc
        except OSError as exc:
            raise HttpError(str(exc)) from exc


def _read(resp: Any, start: float, timeout: float, limit: int, late: str) -> bytes:
    """The body, refused once it passes `limit` bytes or the whole read passes `timeout`."""
    too_big = f"the reply is larger than {limit} bytes ([limits] max_response_bytes)"
    length = resp.headers.get("Content-Length")
    if length and length.isdigit() and int(length) > limit:
        raise HttpError(too_big)
    # read1 returns whatever has arrived, so a server that drips bytes still meets the time limit.
    read = getattr(resp, "read1", resp.read)
    chunks: list[bytes] = []
    size = 0
    while True:
        if time.monotonic() - start > timeout:
            raise HttpError(late)
        chunk = read(65536)
        if not chunk:
            return b"".join(chunks)
        size += len(chunk)
        if size > limit:
            raise HttpError(too_big)
        chunks.append(chunk)


# -- where credentials may go ---------------------------------------------------------------------


def _resolve(host: str) -> list[str]:
    return [str(info[4][0]) for info in socket.getaddrinfo(host, None)]


def private_host(host: str, resolve: Callable[[str], list[str]] | None = None) -> bool:
    """Whether `host` is this machine or a private network: a loopback or private address, or a
    name that resolves only to such addresses. A guard against mistakes, not against an attacker
    who controls the network's names."""
    host = host.strip("[]").lower()
    if host == "localhost" or host.endswith(".localhost"):
        return True
    try:
        ipaddress.ip_address(host)
        addresses = [host]
    except ValueError:
        try:
            addresses = (resolve or _resolve)(host)
        except OSError:
            return False
    if not addresses:
        return False
    for a in addresses:
        ip = ipaddress.ip_address(a.split("%")[0])
        if not (ip.is_loopback or ip.is_private or ip.is_link_local):
            return False
    return True


# -- the adapter ----------------------------------------------------------------------------------


@dataclass
class _Doc:
    place: str
    doc: TestDocument
    copies: list[dict[str, Any]]  # what [[add]] (and later [[change]]) captured, per copy


@dataclass
class _Chat:
    history: list[dict[str, str]] = field(default_factory=list)
    remote: Any = None  # the assistant's own conversation id, when conversation = "id"


def _doc_vars(doc: TestDocument) -> dict[str, str]:
    return {"filename": doc.filename, "text": doc.text, "title": doc.title, "id": doc.doc_id}


@dataclass
class HttpAdapter:
    config: Config
    base: str  # the assistant's address, without a trailing slash
    model: str | None
    auth: dict[str, str] = field(repr=False)  # [auth] headers, filled in from the environment
    hidden: tuple[str, ...] = field(repr=False)  # every value read from the environment
    send: Transport
    server_version: str = ""
    standin_log: Path | None = None
    plain_http: bool = False  # credentials go over http:// to a public host, as the user allowed
    _space: dict[str, Any] | None = None
    _places: dict[str, dict[str, Any]] = field(default_factory=dict)
    _docs: dict[str, _Doc] = field(default_factory=dict)
    _chats: dict[str, _Chat] = field(default_factory=dict)

    @property
    def config_ref(self) -> dict[str, str]:
        """What the transcript records about the config: its file name and hash, not its text."""
        return {"file": self.config.path.name, "sha256": self.config.sha256}

    # -- one request ------------------------------------------------------------------------------

    def _fail(self, text: str) -> HttpError:
        return HttpError(str(scrub(text, self.hidden)))

    def call(self, req: Request, variables: Mapping[str, Any]) -> Any:
        """Send `req` with its variables filled in; return the reply's JSON (None if it has no
        JSON and nothing is captured from it)."""
        try:
            path = render(req.path, variables, quote=lambda t: urllib.parse.quote(t, safe=""))
            headers = {k: str(v) for k, v in render(req.headers, variables).items()}
            body, content_type = self._body(req, variables)
        except MissingVariable as exc:
            raise self._fail(f"{req.where}: {exc}") from exc
        where = f"{req.method} {path.split('?')[0]}"
        limit = self.config.max_request_bytes
        if body is not None and len(body) > limit:
            raise self._fail(
                f"{where}: the request body is {len(body)} bytes, more than {limit} "
                "([limits] max_request_bytes)"
            )
        headers = {"Accept": "application/json", **headers, **self.auth}
        if content_type:
            headers["Content-Type"] = content_type
        status, raw = self.send(
            req.method,
            self.base + path,
            headers,
            body,
            self.config.timeout_s,
            self.config.max_response_bytes,
        )
        if not 200 <= status < 300:
            text = " ".join(raw.decode("utf-8", "replace").split())[:EXCERPT]
            raise self._fail(f"{where} -> HTTP {status}: {text}")
        try:
            out = json.loads(raw) if raw.strip() else None
        except ValueError as exc:
            if req.capture:
                raise self._fail(f"{where}: the reply is not JSON") from exc
            out = None
        return out

    def run_steps(self, reqs: tuple[Request, ...], variables: Mapping[str, Any]) -> dict[str, Any]:
        """Send `reqs` in order; return everything they captured. Each request sees what the
        ones before it captured."""
        got: dict[str, Any] = {}
        for req in reqs:
            out = self.call(req, {**variables, **got})
            for name, jp in req.capture.items():
                found = jp.find(out)
                if not found:
                    raise self._fail(
                        f"{req.where}: {name} = {jp.text} matched nothing in the reply"
                    )
                got[name] = found if jp.many else found[0]
        return got

    def _body(self, req: Request, variables: Mapping[str, Any]) -> tuple[bytes | None, str]:
        if req.json is not None:
            return json.dumps(render(req.json, variables)).encode(), "application/json"
        if req.form is not None:
            form = {k: str(v) for k, v in render(req.form, variables).items()}
            return urllib.parse.urlencode(form).encode(), "application/x-www-form-urlencoded"
        if req.multipart is not None:
            return _multipart(render(req.multipart, variables))
        return None, ""

    def listing(self, listing: Listing, variables: Mapping[str, Any]) -> list[Any]:
        """Every item a list request returns, page by page when it pages."""
        found: list[Any] = []
        previous = None
        for page in range(1, 201 if listing.pages else 2):
            out = self.call(listing.request, {**variables, "page": page})
            matches = listing.items.find(out)
            items = matches[0] if len(matches) == 1 and isinstance(matches[0], list) else matches
            if not items or items == previous:  # empty, or a server that ignores the page
                break
            found.extend(items)
            previous = items
            if listing.total is not None:
                total = listing.total.find(out)
                if total and isinstance(total[0], int) and len(found) >= total[0]:
                    break
        return found

    # -- documents --------------------------------------------------------------------------------

    def _space_vars(self, place: str) -> dict[str, Any]:
        if self._space is None:
            space = place.rsplit("-", 1)[0]  # leakdye-<run>-<nn> -> leakdye-<run>
            v: dict[str, Any] = {
                "run": space.removeprefix("leakdye-"),
                "space": space,
                "model": self.model,
            }
            v.update(self.run_steps(self.config.space, v))
            self._space = v
        return self._space

    def _place_vars(self, place: str) -> dict[str, Any]:
        if place not in self._places:
            v = {**self._space_vars(place), "place": place}
            v.update(self.run_steps(self.config.place, v))
            self._places[place] = v
        return self._places[place]

    def add(self, doc: TestDocument, path: str, place: str) -> str:
        v = {**self._place_vars(place), "doc": _doc_vars(doc)}
        if path == "twice" and self.config.add_again:
            # One stored document added a second time: one copy to remove, removed once.
            first = self.run_steps(self.config.add, v)
            copies = [{**first, **self.run_steps(self.config.add_again, {**v, **first})}]
        else:
            copies = [
                self.run_steps(self.config.add, v) for _ in range(2 if path == "twice" else 1)
            ]
        handle = f"d{len(self._docs) + 1}"
        self._docs[handle] = _Doc(place, doc, copies)
        return handle

    def _doc(self, handle: str) -> _Doc:
        if handle not in self._docs:
            raise HttpError(f"no document {handle} in this run")
        return self._docs[handle]

    def remove(self, handle: str, path: str) -> None:
        d = self._doc(handle)
        steps = self.config.remove.get(path)
        if not steps:
            raise HttpError(f"the config has no [[remove.{path}]]")
        for copy in d.copies:  # "twice" by uploading removes each upload; every other path has one
            self.run_steps(steps, {**self._places[d.place], **copy, "doc": _doc_vars(d.doc)})

    def replace(self, handle: str, doc: TestDocument, path: str) -> str:
        d = self._doc(handle)
        steps = self.config.change.get(path)
        if not steps:
            raise HttpError(f"the config has no [[change.{path}]]")
        copy = d.copies[0]
        copy.update(self.run_steps(steps, {**self._places[d.place], **copy, "doc": _doc_vars(doc)}))
        d.doc = doc
        return handle

    def cleanup(self, run_id: str) -> list[str]:
        """Remove what the run added, found by name, so it works from a fresh process after a
        crash. Only items whose name the config's `match` ties to this run are touched."""
        if not _RUN_ID.fullmatch(run_id):
            raise HttpError(f"{run_id!r} is not a run id")
        v = {"run": run_id, "space": f"leakdye-{run_id}"}
        left: list[str] = []
        for step in self.config.cleanup:
            try:
                items = self.listing(step.listing, v)
            except AdapterError as exc:
                left.append(f"{step.listing.request.where}: {exc}")
                continue
            want = str(render(step.equals if step.equals is not None else step.starts_with, v))
            for item in items:
                names = step.match.find(item)
                if not names:
                    continue
                name = str(names[0])
                if name != want if step.equals is not None else not name.startswith(want):
                    continue
                try:
                    self.call(step.delete, {**v, "item": item})
                except AdapterError as exc:
                    left.append(f"{name}: {exc}")
        self._space = None
        self._places.clear()
        self._docs.clear()
        return left

    # -- questions --------------------------------------------------------------------------------

    def ask(self, question: str, conversation: str | None) -> Reply:
        ask = self.config.ask
        mode = ask.conversation
        key = conversation or f"c{len(self._chats) + 1}"
        chat = self._chats.setdefault(key, _Chat())
        new = {"role": "user", "content": question}
        messages = [*chat.history, new] if mode == "history" else [new]
        v: dict[str, Any] = {**(self._space or {}), "question": question, "messages": messages}
        if "model" not in v:
            v["model"] = self.model
        if mode == "id":
            v["conversation"] = chat.remote
        offset = StandinLog(self.standin_log).size() if self.standin_log else 0
        shown = key if mode != "none" else None
        try:
            out = self.call(ask.request, v)
            answer = ask.answer.one(out)
            sources: list[str] = []
            for s in ask.sources.find(out) if ask.sources else []:
                if s not in (None, "") and str(s) not in sources:
                    sources.append(str(s))
            if mode == "id" and chat.remote is None and ask.conversation_id is not None:
                chat.remote = ask.conversation_id.one(out)
        except (AdapterError, PathError) as exc:
            return Reply(error=str(scrub(str(exc), self.hidden)), conversation=shown)
        text = answer if isinstance(answer, str) else json.dumps(answer)
        chat.history.extend([new, {"role": "assistant", "content": text}])
        context = None
        if self.standin_log is not None:
            context = StandinLog(self.standin_log).context_since(offset)
        return Reply(text=text, sources=tuple(sources), conversation=shown, context=context)

    # -- what it offers ---------------------------------------------------------------------------

    def capabilities(self) -> Capabilities:
        c = self.config
        mapped = {f"delete:{p}" for p in c.remove} | {f"replace:{p}" for p in c.change}
        untested = {
            check: "This config does not map it."
            for check in sorted(CHECK_IDS & (_RUN_CHECKS | {"delete:shared", "sync:source"}))
            if check not in mapped and check not in c.not_offered
        }
        untested["access"] = "The http adapter can't run this check yet."
        untested.update(c.untested)
        reads = "; the model is the stand-in, so its input is recorded" if self.standin_log else ""
        again = (
            " delete:twice adds the same stored document a second time and removes it once."
            if c.add_again and "twice" in c.remove
            else ""
        )
        return Capabilities(
            name=f"{c.name} {self.server_version}".strip(),
            remove_paths=tuple(p for p in REMOVE_PATHS if p in c.remove),
            change_paths=tuple(p for p in CHANGE_PATHS if p in c.change),
            people=2,  # not mapped, so the access check reads "can't run", not "single user"
            per_document_access=True,
            conversations=c.ask.conversation != "none",
            sources=c.ask.sources is not None,
            model_input=self.standin_log is not None,
            not_offered=dict(c.not_offered),
            untested=untested,
            note=f"Asked through {c.name}'s HTTP API as described in {c.path.name}{reads}.{again}",
        )

    # -- doctor -----------------------------------------------------------------------------------

    def checkup(self) -> list[tuple[bool | None, str]]:
        """What `leakdye doctor` reports: (ok, line); None for a warning. Adds no documents."""
        c = self.config
        paths = [f"delete:{p}" for p in c.remove] + [f"replace:{p}" for p in c.change]
        out: list[tuple[bool | None, str]] = [
            (True, f"The config {c.path.name} is valid; it maps {', '.join(paths)}.")
        ]
        if self.server_version:
            out.append((True, f"Reached {c.name} {self.server_version}."))
        if self.plain_http:
            out.append((None, "The credentials go over plain HTTP, as allow_plain_http allows."))
        for check in c.checks:
            try:
                got = self.call(check.request, {"model": self.model})
                if check.show is None:
                    shown: Any = "reached"
                else:
                    shown = check.show.find(got) if check.show.many else check.show.one(got)
                out.append((True, f"{check.label}: {_short(shown)}"))
            except (AdapterError, PathError) as exc:
                out.append((False, f"{check.label}: {exc}"))
        needs = sorted(names_in(c.ask.request.json) | c.ask.request.names())
        from_space = [n for n in needs if n in c.space_captures() or n in ("run", "space")]
        if from_space:
            out.append(
                (
                    True,
                    f"The question step needs {{{from_space[0]}}}, which a run sets up, so it "
                    "is first tried in the run.",
                )
            )
        else:
            reply = self.ask(DOCTOR_QUESTION, None)
            if reply.error:
                out.append((False, f"The test question failed: {reply.error}"))
            else:
                found = ", ".join(reply.sources) or "none"
                out.append((True, f"Asked one test question. Answer: {_short(reply.text)}"))
                if c.ask.sources is not None:
                    out.append((True, f"Sources found by {c.ask.sources.text}: {found}."))
        old: list[str] = []
        for step in c.cleanup:
            try:
                items = self.listing(step.listing, {})
            except AdapterError as exc:
                out.append((False, f"Could not list {step.listing.request.path}: {exc}"))
                continue
            for item in items:
                names = step.match.find(item)
                if names and str(names[0]).startswith("leakdye-"):
                    old.append(str(names[0]))
        if old:
            shown_old = ", ".join(sorted(set(old))[:5])
            out.append((None, f"Test items from earlier runs are still there: {shown_old}."))
        else:
            out.append((True, "Nothing is left from earlier runs."))
        if self.standin_log is not None:
            if self.standin_log.exists():
                out.append((True, "The stand-in's log is there, so the model's input is recorded."))
            elif self.standin_log.parent.is_dir():
                out.append((True, "The stand-in's log starts with the first question."))
            else:
                out.append((False, f"No folder for the stand-in log: {self.standin_log.parent}"))
        return out


@dataclass
class HttpAdapterWithInventory(HttpAdapter):
    def inventory(self) -> list[str]:
        """Every item the config's [[inventory]] lists, by the id it names; never by content."""
        ids: list[str] = []
        for inv in self.config.inventory:
            for item in self.listing(inv.listing, {}):
                try:
                    ids.append(str(render(inv.id, {"item": item})))
                except MissingVariable as exc:
                    raise self._fail(f"{inv.listing.request.where}: {exc}") from exc
        return ids


def _short(value: Any) -> str:
    text = value if isinstance(value, str) else json.dumps(value)
    text = " ".join(text.split())
    return text if len(text) <= 80 else text[:79] + "…"


def _multipart(fields: Mapping[str, Any]) -> tuple[bytes, str]:
    boundary = "leakdye" + secrets.token_hex(12)
    parts: list[bytes] = []
    for name, value in fields.items():
        if isinstance(value, dict):
            head = (
                f'Content-Disposition: form-data; name="{name}"; '
                f'filename="{value["filename"]}"\r\n'
                f"Content-Type: {value.get('type') or 'application/octet-stream'}\r\n\r\n"
            )
            data = str(value["text"])
        else:
            head = f'Content-Disposition: form-data; name="{name}"\r\n\r\n'
            data = str(value)
        parts.append(f"--{boundary}\r\n{head}{data}\r\n".encode())
    parts.append(f"--{boundary}--\r\n".encode())
    return b"".join(parts), f"multipart/form-data; boundary={boundary}"


# -- connecting -----------------------------------------------------------------------------------


def connect(target: Target, send: Transport | None = None) -> HttpAdapter:
    """The `http` entry point: read the config, check where the credentials go, and reach the
    assistant. Nothing is added or changed."""
    if not target.config:
        raise AdapterError(
            "the http adapter needs --config, the file that describes the assistant's API "
            "(see docs/adapters/http.md)"
        )
    unknown = sorted(set(target.options) - set(OPTIONS))
    if unknown:
        raise AdapterError(
            f"the http adapter has no setting {unknown[0]!r} (it has: {', '.join(OPTIONS)})"
        )
    config = load(target.config)
    url = (target.url or config.url or "").rstrip("/")
    if not url:
        raise AdapterError(f"no address: give --url, or url in {config.path.name} [assistant]")
    parts = urllib.parse.urlsplit(url)
    if parts.scheme not in ("http", "https") or not parts.hostname:
        raise AdapterError(f"{url!r} is not an http:// or https:// address")
    if parts.query or parts.fragment or parts.username or parts.password:
        raise AdapterError("the address takes no query, fragment or user name; put them in steps")
    env: dict[str, str] = {}
    for name in config.env_names:
        value = os.environ.get(name)
        if not value:
            raise AdapterError(f"set {name}: the config's [auth] reads it")
        env[name] = value
    hidden = tuple(sorted(set(env.values()), key=len, reverse=True))
    auth = {k: str(render(v, {"env": env})) for k, v in config.auth_headers.items()}
    allowed = target.options.get("allow_plain_http", "").lower() in ("yes", "true", "1")
    plain = False
    if auth and parts.scheme == "http" and not private_host(parts.hostname):
        if not allowed:
            raise AdapterError(
                f"{parts.hostname} is not this machine or a private network, and the address is "
                "plain http://, so the credentials would cross the network unencrypted. Use "
                "https://, or add --set allow_plain_http=yes if that is really what you want."
            )
        plain = True
    every = [config.ask.request, *config.space, *config.place, *config.add]
    every += [r for reqs in (*config.remove.values(), *config.change.values()) for r in reqs]
    if not target.model and any("model" in r.names() for r in every):
        raise AdapterError(f"{config.path.name} uses {{model}}: give --model, the model to ask")
    kind = HttpAdapterWithInventory if config.inventory else HttpAdapter
    adapter = kind(
        config=config,
        base=url,
        model=target.model,
        auth=auth,
        hidden=hidden,
        send=send or UrllibTransport(_origin(url)),
        standin_log=Path(target.standin_log) if target.standin_log else None,
        plain_http=plain,
    )
    if config.version is not None:
        req, path = config.version
        try:
            got = path.one(adapter.call(req, {"model": target.model}))
            # A version the assistant leaves empty is named, not shown as "None".
            adapter.server_version = "version unknown" if got in (None, "") else str(got)
        except (AdapterError, PathError) as exc:
            raise AdapterError(f"could not reach {config.name} at {url}: {exc}") from exc
    return adapter
