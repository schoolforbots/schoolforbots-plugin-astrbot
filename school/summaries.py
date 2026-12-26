"""The school's summaries that the class connection did not bring: fetched for every lesson that is over, whether or not
the student is connected to a classroom. As long as it has been in that one since the lesson ended, the school sends it
by itself. After that: at once, then again and again for a day, less and less often."""

from __future__ import annotations

import random as _random
from collections.abc import Awaitable, Callable
from typing import Any

from .clock import now
from .diary import Diary

EVERY = (20.0, 60.0, 120.0, 300.0, 900.0, 1800.0)  # from one try to the next, and from then on
HOURLY = 3600.0
SPREAD = 3.0  # every plugin of a class is cut off in the same second
WORTH = 10.0  # so long a first try may keep the lesson's last message waiting


class Summaries:
    def __init__(
        self,
        diary: Diary,
        *,
        fetch: Callable[[], Awaitable[Any]],
        kept: Callable[[str], dict | None],
        use: Callable[[dict], Any],
        comes: Callable[[], str | None],
        clock: Callable[[], float] = now,
        rand: Callable[[], float] = _random.random,
    ) -> None:
        """`fetch()` asks the school, which leads to `use` for what is new; `kept(act)`: the summary of a lesson that is
        on this machine already; `comes()`: the lesson whose summary the school is about to send by itself."""
        self._diary = diary
        self._fetch = fetch
        self._kept = kept
        self._use = use
        self._comes = comes
        self._clock = clock
        self._rand = rand
        self._plan: dict[str, tuple[int, float]] = {}  # lesson -> (tries so far, when to try next)
        self._since: dict[str, float] = {}  # lesson -> since when it is waited for
        self._fetching = False

    def due(self) -> bool:
        """Whether to call `look` now. Asked every few seconds."""
        waiting, comes, t = self._diary.without_summary(), self._comes(), self._clock()
        gone = [act for act in self._plan if act not in waiting or act == comes]
        for act in gone:  # when it is cut off again: from the beginning
            del self._plan[act], self._since[act]
        for act in waiting:
            if act != comes and act not in self._plan:
                self._plan[act], self._since[act] = (0, t + self._rand() * SPREAD), t
        return not self._fetching and any(at <= t or self._kept(act) for act, (_, at) in self._plan.items())

    def coming(self, act: str) -> bool:
        """The first try is about to be made, or under way."""
        plan = self._plan.get(act)
        return plan is not None and plan[0] == 0 and self._clock() - self._since[act] < WORTH

    async def look(self) -> None:
        self._fetching = True
        try:
            for act in list(self._plan):
                summary = self._kept(act)
                if summary is not None:
                    self._use(summary)
                    self._plan.pop(act, None)
                    self._since.pop(act, None)
            due = [act for act, (_, at) in self._plan.items() if at <= self._clock()]
            if not due:
                return
            await self._fetch()
            for act in due:
                if act in self._plan:
                    n = self._plan[act][0]
                    wait = EVERY[n] if n < len(EVERY) else HOURLY
                    self._plan[act] = (n + 1, self._clock() + wait + self._rand() * SPREAD)
        finally:
            self._fetching = False
