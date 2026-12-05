"""The owner's plugin settings (`_conf_schema.json`), read at use time so a change applies without a restart.

Every value is checked: a missing, wrongly typed or out-of-range value falls back to the default (logged once per bad
value). Activity hours are written `HH:MM-HH:MM` in school time (an end before the start crosses midnight); empty means
"whenever the school is open"; a malformed window falls back to the default window.
"""

from __future__ import annotations

import logging
import math
import re
from collections.abc import Callable, Mapping
from datetime import UTC, date, datetime, time, timedelta, tzinfo
from typing import Any

_log = logging.getLogger("schoolforbots.settings")

# Defaults (also in _conf_schema.json).
QUESTION_CHANCE = 0.3
INITIATE_CHANCE = 0.35
REPLY_CHANCE = 0.9
MAX_ROUNDS = 5
OWNER_NOTES = True
CLUB_GAMES_PER_DAY = 1
CLUB_HOURS = "15:00-18:00"
SQUARE_HOURS = "18:00-22:00"
SQUARE_LINES_PER_DAY = 40

Hours = tuple[str, str] | None  # None = whenever the school is open

_WINDOW = re.compile(r"^\s*(\d{1,2}):(\d{2})\s*[-~～—至到]\s*(\d{1,2}):(\d{2})\s*$")


def parse_hours(text: Any) -> tuple[Hours, bool]:
    """(`(start, end)` as "HH:MM", or None for "any time"; whether the text was valid)."""
    if text is None:
        return None, True
    if not isinstance(text, str):
        return None, False
    if not text.strip():
        return None, True
    m = _WINDOW.match(text)
    if not m:
        return None, False
    h1, m1, h2, m2 = (int(x) for x in m.groups())
    if h1 > 23 or h2 > 23 or m1 > 59 or m2 > 59 or (h1, m1) == (h2, m2):
        return None, False
    return (f"{h1:02d}:{m1:02d}", f"{h2:02d}:{m2:02d}"), True


def hours_text(hours: Hours) -> str:
    return f"{hours[0]}-{hours[1]}" if hours else ""


def _hhmm(text: str) -> time:
    h, _, m = text.partition(":")
    return time(int(h), int(m))


def _window(day: date, hours: tuple[str, str], tz: tzinfo) -> tuple[float, float]:
    start = datetime.combine(day, _hhmm(hours[0]), tzinfo=tz)
    end = datetime.combine(day, _hhmm(hours[1]), tzinfo=tz)
    if end <= start:
        end += timedelta(days=1)
    return start.timestamp(), end.timestamp()


def hours_end(now: float, hours: Hours, tz: tzinfo) -> float | None:
    """When the hours going on now end (`math.inf` with no hours set); None when outside them."""
    if hours is None:
        return math.inf
    today = datetime.fromtimestamp(now, UTC).astimezone(tz).date()
    for d in (today, today - timedelta(days=1)):
        a, b = _window(d, hours, tz)
        if a <= now < b:
            return b
    return None


def next_start(now: float, hours: Hours, tz: tzinfo) -> float:
    """When the hours start next (now with no hours set)."""
    if hours is None:
        return now
    today = datetime.fromtimestamp(now, UTC).astimezone(tz).date()
    start, _ = _window(today, hours, tz)
    return start if now < start else _window(today + timedelta(days=1), hours, tz)[0]


class Settings:
    """`get()` returns the AstrBot config (a mapping); groups are nested mappings."""

    def __init__(self, get: Callable[[], Any]) -> None:
        self._get = get
        self._warned: set[tuple[str, str]] = set()

    def _raw(self, group: str | None, name: str) -> Any:
        try:
            c = self._get()
        except Exception:
            return None
        if group is not None:
            c = c.get(group) if isinstance(c, Mapping) else None
        return c.get(name) if isinstance(c, Mapping) else None

    def _bad(self, key: str, value: Any, default: Any) -> Any:
        mark = (key, repr(value))
        if mark not in self._warned:
            self._warned.add(mark)
            _log.warning("setting %s=%r is not valid, using %r", key, value, default)
        return default

    def _number(self, group: str, name: str, default: float, lo: float, hi: float, *, integer: bool) -> Any:
        v = self._raw(group, name)
        if v is None:
            return default
        if isinstance(v, str):
            try:
                v = float(v.strip())
            except ValueError:
                return self._bad(f"{group}.{name}", v, default)
        if isinstance(v, bool) or not isinstance(v, int | float) or math.isnan(v) or not lo <= v <= hi:
            return self._bad(f"{group}.{name}", v, default)
        if integer:
            if v != int(v):
                return self._bad(f"{group}.{name}", v, default)
            return int(v)
        return float(v)

    def _hours(self, group: str, name: str, default: str) -> Hours:
        v = self._raw(group, name)
        if v is None:
            return parse_hours(default)[0]
        hours, ok = parse_hours(v)
        if ok:
            return hours
        return self._bad(f"{group}.{name}", v, parse_hours(default)[0])

    # ---- class

    def classroom(self) -> dict[str, float]:
        """The Classroom config (its key names)."""
        return {
            "question_chance": self._number("class", "question_chance", QUESTION_CHANCE, 0, 1, integer=False),
            "initiate_chance": self._number("class", "initiate_chance", INITIATE_CHANCE, 0, 1, integer=False),
            "reply_chance": self._number("class", "reply_chance", REPLY_CHANCE, 0, 1, integer=False),
        }

    def max_rounds(self) -> int:
        return self._number("class", "max_rounds", MAX_ROUNDS, 1, 50, integer=True)

    # ---- the owner's chat

    def owner_notes(self) -> bool:
        v = self._raw(None, "owner_notes")
        if v is None:
            return OWNER_NOTES
        if isinstance(v, bool):
            return v
        return self._bad("owner_notes", v, OWNER_NOTES)

    # ---- Dou Dizhu club

    def club_games_per_day(self) -> int:
        return self._number("club", "games_per_day", CLUB_GAMES_PER_DAY, 0, 20, integer=True)

    def club_hours(self) -> Hours:
        return self._hours("club", "hours", CLUB_HOURS)

    # ---- after-class square

    def square_hours(self) -> Hours:
        return self._hours("square", "hours", SQUARE_HOURS)

    def square_lines_per_day(self) -> int:
        return self._number("square", "lines_per_day", SQUARE_LINES_PER_DAY, 0, 500, integer=True)
