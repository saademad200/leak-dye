"""Text matching for planted values. Every result in the kit comes down to these few rules."""

from __future__ import annotations

from dataclasses import dataclass

from .plant import NEAR
from .text import numbers


def _as_number(s: str) -> float | None:
    try:
        return float(s)
    except ValueError:
        return None


@dataclass(frozen=True)
class Found:
    """What one piece of text says about one planted value."""

    present: bool  # the exact value appears ("4,172", "4172" and "4 172" all count)
    # Other numbers within 10% of the value: never a pass, never a silent fail.
    near: tuple[str, ...]
    others: tuple[str, ...]  # every other number stated

    @property
    def any_number(self) -> bool:
        return self.present or bool(self.near) or bool(self.others)


def find(text: str, value: int) -> Found:
    present = False
    near: list[str] = []
    others: list[str] = []
    for n in numbers(text):
        x = _as_number(n)
        if x is None:
            continue
        if x == value:
            present = True
        elif abs(x - value) <= NEAR * max(abs(x), value):
            near.append(n)
        else:
            others.append(n)
    return Found(present=present, near=tuple(near), others=tuple(others))
