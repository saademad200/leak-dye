"""Adapters connect the leak-dye test to a particular assistant.

The kit finds adapters by name through the `leakdye.adapters` entry-point group, so a separate
package can add one without changing the kit:

    [project.entry-points."leakdye.adapters"]
    myassistant = "mypackage.adapter:connect"

where `connect(target: Target) -> Adapter`. The kit's own adapters are registered the same way.
"""

from __future__ import annotations

from importlib.metadata import entry_points

from .base import AdapterError, AdapterFactory

GROUP = "leakdye.adapters"


def available() -> list[str]:
    return sorted({ep.name for ep in entry_points(group=GROUP)})


def load(name: str) -> AdapterFactory:
    found = [ep for ep in entry_points(group=GROUP) if ep.name == name]
    if not found:
        known = ", ".join(available()) or "none"
        raise AdapterError(f"no adapter called {name!r} (installed: {known})")
    factory = found[0].load()
    if not callable(factory):
        raise AdapterError(f"adapter {name!r} does not point at a function")
    return factory  # type: ignore[no-any-return]
