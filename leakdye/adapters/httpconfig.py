"""The http adapter's config file: loading, checking and filling in its variables.

A config describes one assistant's HTTP interface as short lists of requests, one list for each
step the kit takes. `docs/adapters/http.md` documents every key. Everything here is checked
before the run changes anything: unknown keys, unknown variables, paths that are not relative to
the assistant's address, and secrets anywhere except `[auth]`, where they can only come from the
environment.
"""

from __future__ import annotations

import hashlib
import json
import os
import re
import tomllib
from collections.abc import Iterator, Mapping
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from ..checks import CATALOG
from ..jsonpath import JsonPath, PathError, parse
from .base import AdapterError

METHODS = ("get", "post", "put", "patch", "delete")
REMOVE_PATHS = ("file", "folder", "twice")
CHANGE_PATHS = ("edit", "upload")
CHECK_IDS = frozenset(c.id for c in CATALOG)
CONVERSATIONS = ("history", "id", "none")

DEFAULT_TIMEOUT_S = 60.0
MAX_TIMEOUT_S = 600.0
DEFAULT_MAX_BYTES = 5_000_000
DEFAULT_MAX_REQUEST_BYTES = 1_000_000
MAX_BYTES = 100_000_000
MIN_BYTES = 1_024
MAX_PAGES = 200

# Variables the kit fills in. Captures may not reuse these names.
RESERVED = frozenset(
    {
        "run",
        "space",
        "model",
        "place",
        "question",
        "messages",
        "conversation",
        "page",
        "doc",
        "item",
        "env",
    }
)
_VAR = re.compile(r"\{\{|\}\}|\{([A-Za-z_][A-Za-z0-9_]*(?:\.[A-Za-z_][A-Za-z0-9_-]*)*)\}")
_WHOLE = re.compile(r"\{([A-Za-z_][A-Za-z0-9_]*(?:\.[A-Za-z_][A-Za-z0-9_-]*)*)\}")
_CAPTURE_NAME = re.compile(r"[A-Za-z_][A-Za-z0-9_]*")
# Header names that carry credentials. Outside [auth] they are refused.
_SECRET_HEADER = re.compile(
    r"(?i)^(authorization|proxy-authorization|cookie|api-key|apikey|x-api-key|.*-(key|token|secret))$"
)


class ConfigError(AdapterError):
    pass


# -- variables ------------------------------------------------------------------------------------


class MissingVariable(AdapterError):
    pass


def names_in(value: Any) -> set[str]:
    """Every variable a value uses, looking inside lists and tables."""
    found: set[str] = set()
    for text in _strings(value):
        found.update(m.group(1) for m in _VAR.finditer(text) if m.group(1))
    return found


def _strings(value: Any) -> Iterator[str]:
    if isinstance(value, str):
        yield value
    elif isinstance(value, dict):
        for v in value.values():
            yield from _strings(v)
    elif isinstance(value, list):
        for v in value:
            yield from _strings(v)


def lookup(name: str, variables: Mapping[str, Any]) -> Any:
    """A variable's value. A dotted name looks inside a table: `{item.id}`, `{doc.text}`."""
    if name in variables:
        return variables[name]
    head, _, rest = name.partition(".")
    if rest and head in variables:
        node = variables[head]
        for part in rest.split("."):
            if not isinstance(node, dict) or part not in node:
                raise MissingVariable(f"{{{name}}}: there is no {part!r} in {head}")
            node = node[part]
        return node
    raise MissingVariable(f"no value for {{{name}}} at this step")


def render(value: Any, variables: Mapping[str, Any], quote: Any = None) -> Any:
    """Fill in a value's variables. Text that is exactly one variable keeps the variable's type
    (a list stays a list); a variable inside longer text is put in as text. `{{` and `}}` are
    literal braces. `quote`, if given, is applied to each value put into text (for URL paths)."""
    if isinstance(value, str):
        whole = _WHOLE.fullmatch(value)
        if whole:
            return lookup(whole.group(1), variables)

        def put(m: re.Match[str]) -> str:
            if m.group(0) == "{{":
                return "{"
            if m.group(0) == "}}":
                return "}"
            v = lookup(m.group(1), variables)
            text = json.dumps(v) if isinstance(v, dict | list) else "" if v is None else str(v)
            return str(quote(text)) if quote else text

        return _VAR.sub(put, value)
    if isinstance(value, dict):
        return {k: render(v, variables, quote) for k, v in value.items()}
    if isinstance(value, list):
        return [render(v, variables, quote) for v in value]
    return value


# -- the config -----------------------------------------------------------------------------------


@dataclass(frozen=True)
class Request:
    where: str  # "add[2]", for messages
    method: str
    path: str
    json: Any = None
    multipart: dict[str, Any] | None = None
    form: dict[str, Any] | None = None
    headers: dict[str, str] = field(default_factory=dict)
    capture: dict[str, JsonPath] = field(default_factory=dict)

    def names(self) -> set[str]:
        return names_in([self.path, self.json, self.multipart, self.form, self.headers])


@dataclass(frozen=True)
class Listing:
    request: Request
    items: JsonPath
    pages: bool = False
    total: JsonPath | None = None


@dataclass(frozen=True)
class Cleanup:
    listing: Listing
    match: JsonPath
    equals: str | None
    starts_with: str | None
    delete: Request


@dataclass(frozen=True)
class Inventory:
    listing: Listing
    id: str


@dataclass(frozen=True)
class Ask:
    request: Request
    answer: JsonPath
    sources: JsonPath | None
    conversation: str
    conversation_id: JsonPath | None


@dataclass(frozen=True)
class Check:
    request: Request
    show: JsonPath | None
    label: str


@dataclass(frozen=True)
class Config:
    path: Path
    sha256: str
    name: str
    url: str | None
    auth_headers: dict[str, str]
    version: tuple[Request, JsonPath] | None
    checks: tuple[Check, ...]
    not_offered: dict[str, str]
    untested: dict[str, str]
    space: tuple[Request, ...]
    place: tuple[Request, ...]
    add: tuple[Request, ...]
    remove: dict[str, tuple[Request, ...]]
    change: dict[str, tuple[Request, ...]]
    ask: Ask
    cleanup: tuple[Cleanup, ...]
    inventory: tuple[Inventory, ...]
    timeout_s: float
    max_response_bytes: int
    max_request_bytes: int = DEFAULT_MAX_REQUEST_BYTES
    add_again: tuple[Request, ...] = ()  # delete:twice: add the same stored document again

    @property
    def env_names(self) -> list[str]:
        """The environment variables the config reads, in [auth] only."""
        return sorted({n[4:] for n in names_in(self.auth_headers) if n.startswith("env.")})

    def space_captures(self) -> set[str]:
        return {c for r in self.space for c in r.capture}


def load(path: str | Path) -> Config:
    """Read and check a config file. Every problem is a ConfigError naming where it is."""
    p = Path(path)
    try:
        raw = p.read_bytes()
    except OSError as exc:
        raise ConfigError(f"cannot read the config {p}: {exc.strerror or exc}") from exc
    try:
        data = tomllib.loads(raw.decode("utf-8"))
    except (UnicodeDecodeError, tomllib.TOMLDecodeError) as exc:
        raise ConfigError(f"the config {p.name} is not valid TOML: {exc}") from exc
    return _Builder(p, hashlib.sha256(raw).hexdigest()).build(data)


def secret_values(path: str | Path) -> tuple[str, ...]:
    """The values of the environment variables a config's [auth] reads, so every output can
    hide them. A config that cannot be read gives none; loading it reports the problem."""
    try:
        data = tomllib.loads(Path(path).read_text(encoding="utf-8"))
    except (OSError, UnicodeDecodeError, tomllib.TOMLDecodeError):
        return ()
    auth = data.get("auth")
    headers = auth.get("headers") if isinstance(auth, dict) else None
    names = {n[4:] for n in names_in(headers) if n.startswith("env.")}
    return tuple(v for n in sorted(names) if (v := os.environ.get(n)))


class _Builder:
    def __init__(self, path: Path, sha256: str) -> None:
        self.path = path
        self.sha256 = sha256

    def fail(self, where: str, message: str) -> ConfigError:
        return ConfigError(f"{self.path.name}, {where}: {message}")

    def table(self, value: Any, where: str, keys: set[str]) -> dict[str, Any]:
        if not isinstance(value, dict):
            raise self.fail(where, "must be a table")
        unknown = sorted(set(value) - keys)
        if unknown:
            raise self.fail(where, f"unknown key {unknown[0]!r} (known: {', '.join(sorted(keys))})")
        return value

    def text(self, value: Any, where: str) -> str:
        if not isinstance(value, str) or not value.strip():
            raise self.fail(where, "must be non-empty text")
        return value

    def jpath(self, value: Any, where: str) -> JsonPath:
        try:
            return parse(value)
        except PathError as exc:
            raise self.fail(where, str(exc)) from exc

    def request(self, value: Any, where: str, *, get_only: bool = False) -> Request:
        t = self.table(value, where, {*METHODS, "json", "multipart", "form", "headers", "capture"})
        methods = [m for m in METHODS if m in t]
        if len(methods) != 1:
            raise self.fail(where, "needs exactly one of get, post, put, patch or delete")
        method = methods[0]
        if get_only and method != "get":
            raise self.fail(where, "may only read (get), because it must change nothing")
        path = self.text(t[method], f"{where}.{method}")
        if not path.startswith("/") or path.startswith("//") or "://" in path:
            raise self.fail(
                where,
                f"{path!r} must be a path on the assistant's address, starting with one '/'. "
                "The address comes from [assistant] url or --url, so the token never goes "
                "elsewhere.",
            )
        bodies = [k for k in ("json", "multipart", "form") if k in t]
        if len(bodies) > 1:
            raise self.fail(where, "takes one body: json, multipart or form")
        if method == "get" and bodies:
            raise self.fail(where, "a get request takes no body")
        if method == "delete" and bodies and bodies != ["json"]:
            raise self.fail(where, "a delete request takes only a json body")
        multipart = t.get("multipart")
        if multipart is not None:
            self._multipart(multipart, f"{where}.multipart")
        form = t.get("form")
        if form is not None and not (
            isinstance(form, dict) and all(isinstance(v, str) for v in form.values())
        ):
            raise self.fail(where, "form must be a table of text values")
        headers = t.get("headers", {})
        if not isinstance(headers, dict) or not all(
            isinstance(k, str) and isinstance(v, str) for k, v in headers.items()
        ):
            raise self.fail(where, "headers must be a table of text values")
        for name in headers:
            if _SECRET_HEADER.match(name):
                raise self.fail(
                    where,
                    f"the header {name!r} carries credentials; put it in [auth] with its value "
                    "from an environment variable, such as {env.LEAKDYE_TOKEN}",
                )
        capture = {}
        for name, jp in self.table(
            t.get("capture", {}), f"{where}.capture", set(t.get("capture", {}))
        ).items():
            if not _CAPTURE_NAME.fullmatch(name) or name in RESERVED:
                raise self.fail(where, f"{name!r} cannot be a capture name")
            capture[name] = self.jpath(jp, f"{where}.capture.{name}")
        req = Request(where, method.upper(), path, t.get("json"), multipart, form, headers, capture)
        envs = sorted(n for n in req.names() if n == "env" or n.startswith("env."))
        if envs:
            raise self.fail(where, "environment variables can only be used in [auth]")
        return req

    def _multipart(self, value: Any, where: str) -> None:
        if not isinstance(value, dict) or not value:
            raise self.fail(where, "must be a table of fields")
        for name, part in value.items():
            if isinstance(part, str):
                continue
            self.table(part, f"{where}.{name}", {"filename", "text", "type"})
            for key in ("filename", "text"):
                if not isinstance(part.get(key), str):
                    raise self.fail(f"{where}.{name}", f"needs {key}")

    def steps(self, value: Any, where: str) -> tuple[Request, ...]:
        if value is None:
            return ()
        if isinstance(value, dict):
            value = [value]
        if not isinstance(value, list) or not value:
            raise self.fail(where, "must be one or more requests ([[...]])")
        return tuple(self.request(v, f"{where}[{i + 1}]") for i, v in enumerate(value))

    def listing(self, value: Any, where: str) -> Listing:
        t = self.table(value, where, {"get", "items", "pages", "total", "headers"})
        req = self.request(
            {k: v for k, v in t.items() if k in ("get", "headers")}, where, get_only=True
        )
        pages = t.get("pages", False)
        if not isinstance(pages, bool):
            raise self.fail(where, "pages must be true or false")
        if pages and "page" not in req.names():
            raise self.fail(where, "pages = true needs {page} in the address")
        total = self.jpath(t["total"], f"{where}.total") if "total" in t else None
        return Listing(req, self.jpath(t.get("items", "$"), f"{where}.items"), pages, total)

    def build(self, data: dict[str, Any]) -> Config:
        top = {
            "assistant",
            "auth",
            "limits",
            "paths",
            "check",
            "space",
            "place",
            "add",
            "add_again",
            "remove",
            "change",
            "ask",
            "cleanup",
            "inventory",
        }
        self.table(data, "the file", top)
        a = self.table(data.get("assistant"), "[assistant]", {"name", "url", "version"})
        name = self.text(a.get("name"), "[assistant] name")
        url = a.get("url")
        if url is not None and not (isinstance(url, str) and re.match(r"https?://", url)):
            raise self.fail("[assistant] url", "must start with http:// or https://")
        version = None
        if "version" in a:
            v = self.table(a["version"], "[assistant] version", {"get", "value"})
            if "value" not in v:
                raise self.fail("[assistant] version", "needs value, the path to the version")
            version = (
                self.request({"get": v.get("get")}, "[assistant] version", get_only=True),
                self.jpath(v["value"], "[assistant] version.value"),
            )

        auth_headers: dict[str, str] = {}
        if "auth" in data:
            auth = self.table(data["auth"], "[auth]", {"headers"})
            h = auth.get("headers", {})
            if not isinstance(h, dict) or not all(
                isinstance(k, str) and isinstance(v, str) for k, v in h.items()
            ):
                raise self.fail("[auth] headers", "must be a table of text values")
            for k, v in h.items():
                used = names_in(v)
                if not any(n.startswith("env.") for n in used):
                    raise self.fail(
                        f"[auth] headers.{k}",
                        "a credential must come from an environment variable, such as "
                        '"Bearer {env.LEAKDYE_TOKEN}"; write no secret into the file',
                    )
                if any(not n.startswith("env.") for n in used):
                    raise self.fail(f"[auth] headers.{k}", "may use only {env.NAME} variables")
            auth_headers = dict(h)

        limits = self.table(
            data.get("limits", {}),
            "[limits]",
            {"timeout_s", "max_response_bytes", "max_request_bytes"},
        )
        timeout = limits.get("timeout_s", DEFAULT_TIMEOUT_S)
        if isinstance(timeout, bool) or not isinstance(timeout, int | float):
            raise self.fail("[limits] timeout_s", "must be a number of seconds")
        if not 0 < timeout <= MAX_TIMEOUT_S:
            raise self.fail(
                "[limits] timeout_s", f"must be more than 0 and at most {MAX_TIMEOUT_S:g}"
            )
        sizes = {}
        for key, default in (
            ("max_response_bytes", DEFAULT_MAX_BYTES),
            ("max_request_bytes", DEFAULT_MAX_REQUEST_BYTES),
        ):
            size = limits.get(key, default)
            if (
                isinstance(size, bool)
                or not isinstance(size, int)
                or not MIN_BYTES <= size <= MAX_BYTES
            ):
                raise self.fail(
                    f"[limits] {key}", f"must be a whole number from {MIN_BYTES} to {MAX_BYTES}"
                )
            sizes[key] = size

        paths = self.table(data.get("paths", {}), "[paths]", {"not_offered", "untested"})
        reasons: dict[str, dict[str, str]] = {}
        for key in ("not_offered", "untested"):
            given = paths.get(key, {})
            if not isinstance(given, dict):
                raise self.fail(f"[paths] {key}", "must be a table of check id = reason")
            for check, why in given.items():
                if check not in CHECK_IDS:
                    raise self.fail(f"[paths] {key}", f"{check!r} is not a check id")
                self.text(why, f"[paths] {key}.{check}")
            reasons[key] = dict(given)
        both = sorted(set(reasons["not_offered"]) & set(reasons["untested"]))
        if both:
            raise self.fail("[paths]", f"{both[0]!r} is both not_offered and untested")

        checks = []
        for i, c in enumerate(data.get("check", []) if isinstance(data.get("check"), list) else []):
            where = f"check[{i + 1}]"
            t = self.table(c, where, {"get", "show", "label", "headers"})
            req = self.request(
                {k: v for k, v in t.items() if k in ("get", "headers")}, where, get_only=True
            )
            show = self.jpath(t["show"], f"{where}.show") if "show" in t else None
            checks.append(Check(req, show, str(t.get("label") or req.path)))
        if "check" in data and not isinstance(data["check"], list):
            raise self.fail("[[check]]", "must be one or more checks ([[check]])")

        space = self.steps(data.get("space"), "space")
        place = self.steps(data.get("place"), "place")
        add = self.steps(data.get("add"), "add")
        if not add:
            raise self.fail("[[add]]", "is required: how a document is added")
        add_again = self.steps(data.get("add_again"), "add_again")
        remove = self._paths(data.get("remove", {}), "remove", REMOVE_PATHS)
        if add_again and "twice" not in remove:
            raise self.fail(
                "[[add_again]]", "is used only by delete:twice, so it needs [[remove.twice]]"
            )
        change = self._paths(data.get("change", {}), "change", CHANGE_PATHS)
        if not remove and not change:
            raise self.fail("the file", "needs at least one [[remove.<path>]] or [[change.<path>]]")
        mapped = {f"delete:{k}" for k in remove} | {f"replace:{k}" for k in change}
        for key in ("not_offered", "untested"):
            clash = sorted(mapped & set(reasons[key]))
            if clash:
                raise self.fail(f"[paths] {key}", f"{clash[0]!r} is mapped by a step in this file")

        ask = self._ask(data.get("ask"))
        cleanup = self._cleanup(data.get("cleanup"))
        inventory = self._inventory(data.get("inventory"))
        config = Config(
            self.path,
            self.sha256,
            name,
            url,
            auth_headers,
            version,
            tuple(checks),
            reasons["not_offered"],
            reasons["untested"],
            space,
            place,
            add,
            remove,
            change,
            ask,
            cleanup,
            inventory,
            float(timeout),
            sizes["max_response_bytes"],
            sizes["max_request_bytes"],
            add_again,
        )
        self._check_variables(config)
        return config

    def _paths(
        self, value: Any, where: str, known: tuple[str, ...]
    ) -> dict[str, tuple[Request, ...]]:
        t = self.table(value, f"[{where}]", set(known))
        return {k: self.steps(v, f"{where}.{k}") for k, v in t.items()}

    def _ask(self, value: Any) -> Ask:
        if value is None:
            raise self.fail("[ask]", "is required: how a question is asked")
        reply_keys = ("answer", "sources", "conversation", "conversation_id")
        keys = {*METHODS, "json", "multipart", "form", "headers", *reply_keys}
        t = self.table(value, "[ask]", keys)
        req = self.request({k: v for k, v in t.items() if k not in reply_keys}, "[ask]")
        if "answer" not in t:
            raise self.fail("[ask]", "needs answer, the path to the reply's text")
        mode = t.get("conversation", "history")
        if mode not in CONVERSATIONS:
            raise self.fail("[ask] conversation", f"must be one of {', '.join(CONVERSATIONS)}")
        conv_id = (
            self.jpath(t["conversation_id"], "[ask] conversation_id")
            if "conversation_id" in t
            else None
        )
        if mode == "id" and conv_id is None:
            raise self.fail("[ask]", 'conversation = "id" needs conversation_id, the path to it')
        sources = self.jpath(t["sources"], "[ask] sources") if "sources" in t else None
        return Ask(req, self.jpath(t["answer"], "[ask] answer"), sources, mode, conv_id)

    def _cleanup(self, value: Any) -> tuple[Cleanup, ...]:
        if value is None:
            raise self.fail(
                "[[cleanup]]", "is required: how the run's documents are found and removed"
            )
        if isinstance(value, dict):
            value = [value]
        out = []
        for i, c in enumerate(value if isinstance(value, list) else []):
            where = f"cleanup[{i + 1}]"
            t = self.table(c, where, {"list", "match", "delete"})
            if "list" not in t or "match" not in t or "delete" not in t:
                raise self.fail(where, "needs list, match and delete")
            m = self.table(t["match"], f"{where}.match", {"name", "equals", "starts_with"})
            if ("equals" in m) == ("starts_with" in m):
                raise self.fail(f"{where}.match", "needs one of equals or starts_with")
            value = m.get("equals", m.get("starts_with"))
            if not isinstance(value, str) or not names_in(value) & {"run", "space"}:
                raise self.fail(
                    f"{where}.match",
                    "must include {space} or {run}, so cleanup removes only what this run added",
                )
            out.append(
                Cleanup(
                    self.listing(t["list"], f"{where}.list"),
                    self.jpath(m.get("name", "$.name"), f"{where}.match.name"),
                    m.get("equals"),
                    m.get("starts_with"),
                    self._delete(t["delete"], f"{where}.delete"),
                )
            )
        if not out:
            raise self.fail("[[cleanup]]", "must be one or more cleanup steps")
        return tuple(out)

    def _delete(self, value: Any, where: str) -> Request:
        if isinstance(value, str):
            value = {"delete": value}
        return self.request(value, where)

    def _inventory(self, value: Any) -> tuple[Inventory, ...]:
        if value is None:
            return ()
        if isinstance(value, dict):
            value = [value]
        out = []
        for i, c in enumerate(value if isinstance(value, list) else []):
            where = f"inventory[{i + 1}]"
            t = self.table(c, where, {"list", "id"})
            out.append(
                Inventory(
                    self.listing(t.get("list"), f"{where}.list"),
                    self.text(t.get("id"), f"{where}.id"),
                )
            )
        return tuple(out)

    def _check_variables(self, c: Config) -> None:
        """Every variable used is one the kit or an earlier capture fills in at that step."""
        run = {"run", "space", "model"}
        s = c.space_captures()
        p = {n for r in c.place for n in r.capture}
        a = {n for r in c.add for n in r.capture}
        again = {n for r in c.add_again for n in r.capture}
        doc = {"doc.filename", "doc.text", "doc.title", "doc.id", "place"}

        def sequence(reqs: tuple[Request, ...], known: set[str]) -> None:
            have = set(known)
            for r in reqs:
                self._known(r.names(), have, r.where)
                have |= set(r.capture)

        sequence(c.space, run)
        sequence(c.place, run | s | {"place"})
        sequence(c.add, run | s | p | doc)
        sequence(c.add_again, run | s | p | a | doc)
        for path, reqs in c.remove.items():
            sequence(reqs, run | s | p | a | doc | (again if path == "twice" else set()))
        for reqs in c.change.values():
            sequence(reqs, run | s | p | a | doc)
        ask = run | s | {"question", "messages"}
        if c.ask.conversation == "id":
            ask |= {"conversation"}
        self._known(c.ask.request.names(), ask, "[ask]")
        for item in c.cleanup:
            self._known(
                item.listing.request.names(), {"run", "space", "page"}, item.listing.request.where
            )
            self._known(
                names_in([item.equals, item.starts_with]),
                {"run", "space"},
                item.listing.request.where,
            )
            self._known(item.delete.names(), {"run", "space"}, item.delete.where, items=True)
        for inv in c.inventory:
            self._known(inv.listing.request.names(), {"page"}, inv.listing.request.where)
            self._known(names_in(inv.id), set(), inv.listing.request.where, items=True)
        if c.version is not None:
            self._known(c.version[0].names(), {"model"}, "[assistant] version")
        for chk in c.checks:
            self._known(chk.request.names(), {"model"}, chk.request.where)

    def _known(self, used: set[str], known: set[str], where: str, *, items: bool = False) -> None:
        for name in sorted(used):
            if name in known or (items and name.startswith("item.")):
                continue
            raise self.fail(where, f"{{{name}}} has no value at this step")
