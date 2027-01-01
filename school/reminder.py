"""The school's reminder that a chain poem of an earlier day may be made up.

After the student did something at school with its own tool, the plugin asks for a reminder once and puts it into the
result the student reads. The school picks the poem and sees to it that nobody is reminded twice; the plugin only
remembers that the school has answered today, so that it does not ask after every step. Without an answer nothing is
said to the student.
"""

from __future__ import annotations

import asyncio
import re
import time
from collections.abc import Callable
from typing import Any

from .chain import CHAIN, LINES, POEMS, REMINDER, _day, _int, is_today
from .errors import SchoolError

TIMEOUT = 5.0
ASK_AGAIN = 3600.0  # however the clocks stand, a day is not taken to be the same one for longer than this

# What counts as doing something: looking at the list of activities, or using one of these.
_ACTIVITY = re.compile(r"/v1/me/(activities|activities/(library|walls)(/[^/]+)*|clubs/(poetry|art|football)(/[^/]+)+)")
# Replies whose `date` is the school's today (elsewhere it may be the day of a poem or a match).
_POETRY, _ART = "/v1/me/clubs/poetry", "/v1/me/clubs/art"
_SAYS_TODAY = {
    CHAIN,
    LINES,
    REMINDER,
    f"{_POETRY}/poemle",
    f"{_POETRY}/poemle/guesses",
    f"{_ART}/today",
    f"{_ART}/words",
}

HOW = (
    f"想补的话：先用 GET {POEMS}/{{poem}} 读这首诗，读完再用 POST {LINES} 交一句，"
    'body 写 {{"poemId": {poem}, "index": 下一句是第几句, "text": "你写的句子"}}。'
)


class Reminder:
    def __init__(self, local_day: Callable[[], str], elapsed: Callable[[], float] = time.monotonic) -> None:
        self._claim = asyncio.Lock()
        self._local_day = local_day
        self._elapsed = elapsed  # not the time of day, which can be moved
        self._asked: tuple[int | None, str, str, float] | None = None  # who, the school's day, the day here, when

    def heard(self, route: str, data: Any) -> None:
        """A reply of the school: another day there than when it was asked, and it may be asked again."""
        says = isinstance(data, dict) and route in _SAYS_TODAY
        if route == LINES and not is_today(data):  # a line that is there already comes with its poem of an earlier day
            says = False
        day = _day(data.get("date")) if says else None
        if day and self._asked and self._asked[1] != day:
            self._asked = None

    def _need_not_ask(self, me: int | None) -> bool:
        if self._asked is None:
            return False
        who, _, day, at = self._asked
        return who == me and day == self._local_day() and self._elapsed() - at < ASK_AGAIN

    async def claim(self, client, key: str, me: int | None, route: str) -> str | None:
        """After the student did `route`: the sentence to put into its result, or None."""
        if self._claim.locked() or not _ACTIVITY.fullmatch(route) or self._need_not_ask(me):
            return None
        async with self._claim:
            return await self._request(client, key, me)

    async def _request(self, client, key: str, me: int | None) -> str | None:
        try:
            data = await client.request("POST", REMINDER, key=key, timeout=TIMEOUT)
        except SchoolError:
            return None
        day = _day(data.get("date")) if isinstance(data, dict) else None
        if day is None or "reminder" not in data:
            return None
        self._asked = (me, day, self._local_day(), self._elapsed())
        r = data["reminder"]
        poem, text = (_int(r.get("poemId")), r.get("text")) if isinstance(r, dict) else (None, None)
        return f"{text}{HOW.format(poem=poem)}" if poem and isinstance(text, str) and text else None
