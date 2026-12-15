"""Run time. A real run waits on the wall clock; the built-in samples run on a simulated one, so a
demo covering minutes of run time finishes in about a second and gives the same times every time.
"""

from __future__ import annotations

import time
from typing import Protocol


class Clock(Protocol):
    simulated: bool

    def now(self) -> float:
        """Seconds since the run started."""
        ...

    def sleep_until(self, t: float) -> None: ...


class RealClock:
    simulated = False

    def __init__(self) -> None:
        self._start = time.monotonic()

    def now(self) -> float:
        return time.monotonic() - self._start

    def sleep_until(self, t: float) -> None:
        delay = t - self.now()
        if delay > 0:
            time.sleep(delay)


class SimClock:
    """Time moves only when something waits or takes time."""

    simulated = True

    def __init__(self) -> None:
        self._t = 0.0

    def now(self) -> float:
        return self._t

    def sleep_until(self, t: float) -> None:
        self._t = max(self._t, t)

    def advance(self, seconds: float) -> None:
        self._t += seconds
