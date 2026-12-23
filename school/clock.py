"""The plugin's clock: every place that needs the time of day asks here, so a test can move the time for all of them at
once. Durations that only measure how long something took keep their own monotonic clock (`link.py`)."""

from __future__ import annotations

import time as _time
from collections.abc import Callable

_source: Callable[[], float] = _time.time


def now() -> float:
    """Seconds since the epoch."""
    return _source()


def use(source: Callable[[], float] | None = None) -> None:
    """Take the time from `source` from now on; without one, from the machine again."""
    global _source
    _source = source or _time.time
