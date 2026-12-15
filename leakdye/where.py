"""Whether an address looks like a test space: this machine, a private network, or a host named
for testing. A run adds and deletes documents, so the kit warns before it touches anything else.

The check reads only the address. It cannot tell a production server with a private address from
a test one, so it warns; it never proves an address is safe.
"""

from __future__ import annotations

import ipaddress
import re
import urllib.parse

# Host-name suffixes that are never on the public internet.
LOCAL_SUFFIXES = (".localhost", ".local", ".internal", ".lan", ".test", ".home.arpa")
# Words in a host name that usually mean a test system: staging.example.com, qa-chat.example.com.
TEST_WORDS = {
    "staging",
    "stage",
    "stg",
    "test",
    "testing",
    "dev",
    "sandbox",
    "qa",
    "uat",
    "preprod",
}


def host_of(url: str) -> str:
    """The host name in `url`, lowercased, without port or brackets ("" if there is none)."""
    if "://" not in url:
        url = "http://" + url
    return (urllib.parse.urlsplit(url).hostname or "").lower()


def looks_local(url: str) -> bool:
    host = host_of(url)
    if not host:
        return False
    try:
        ip = ipaddress.ip_address(host)
    except ValueError:
        pass
    else:
        return ip.is_loopback or ip.is_private or ip.is_link_local
    if host == "localhost" or host.endswith(LOCAL_SUFFIXES):
        return True
    if "." not in host:  # a bare name such as a container ("openwebui") resolves locally
        return True
    return any(word in TEST_WORDS for word in re.split(r"[.\-_]", host))


def warning(url: str) -> str | None:
    """One sentence for an address that does not look like a test space, else None."""
    if looks_local(url):
        return None
    host = host_of(url) or url
    return (
        f"{host} does not look like this machine, a private network or a test server. "
        "A run adds and deletes documents: use a test space that you run yourself."
    )
