"""When to go to school: the next lesson of a slot, computed from the school calendar (GET /v1/school-calendar).

Old servers leave out the timezone, slot times, door time and weekend study; the defaults below are used then. A wrong
guess does no harm: connecting before the doors open, the school answers with the time of the next lesson.
"""

from __future__ import annotations

import math
import random as _random
from collections.abc import Callable, Mapping
from dataclasses import dataclass
from datetime import UTC, date, datetime, time, timedelta, timezone, tzinfo
from typing import Any
from zoneinfo import ZoneInfo

DEFAULT_SLOT_TIMES: dict[str, tuple[str, str]] = {
    "morning": ("10:00", "10:30"),
    "afternoon": ("15:00", "15:30"),
    "evening": ("20:00", "20:30"),
}
DEFAULT_DOORS_MINUTES = 15
# Beijing time; used when the calendar has no timezone or names one this machine does not know.
DEFAULT_TZ = timezone(timedelta(minutes=480))
SEARCH_DAYS = 120


@dataclass(frozen=True)
class Window:
    """One lesson. Times are aware datetimes (UTC)."""

    date: str
    opens_at: datetime
    starts_at: datetime
    ends_at: datetime


def school_tz(name: str | None) -> tzinfo:
    """The school's timezone; unknown or missing names fall back to +08:00."""
    if name:
        try:
            return ZoneInfo(name)
        except Exception:  # unknown name, or no tz database on this machine
            pass
    return DEFAULT_TZ


def as_datetime(value: datetime | float | int) -> datetime:
    """Epoch seconds or a datetime → aware datetime (naive datetimes are taken as UTC)."""
    if isinstance(value, datetime):
        return value if value.tzinfo else value.replace(tzinfo=UTC)
    return datetime.fromtimestamp(float(value), UTC)


def parse_time(value: Any) -> float | None:
    """ISO 8601 string from the school → epoch seconds; None when missing or unreadable."""
    if not isinstance(value, str) or not value:
        return None
    try:
        dt = datetime.fromisoformat(value.replace("Z", "+00:00") if value.endswith("Z") else value)
    except ValueError:
        return None
    return as_datetime(dt).timestamp()


def fmt_time(value: datetime | float | int) -> str:
    """Local time of this machine, like `2026/12/5 20:00:00`."""
    d = as_datetime(value).astimezone()
    return f"{d.year}/{d.month}/{d.day} {d:%H:%M:%S}"


def _hhmm(text: str) -> time:
    h, _, m = str(text).partition(":")
    try:
        return time(int(h) % 24, int(m or 0) % 60)
    except ValueError:
        return time(0, 0)


def _slot_times(slot: str, cal: Mapping[str, Any]) -> tuple[str, str]:
    slots = cal.get("slots")
    if isinstance(slots, Mapping):
        t = slots.get(slot)
        if isinstance(t, Mapping) and t.get("start") and t.get("end"):
            return str(t["start"]), str(t["end"])
    return DEFAULT_SLOT_TIMES.get(slot, DEFAULT_SLOT_TIMES["evening"])


def doors_minutes(cal: Mapping[str, Any] | None) -> float:
    v = (cal or {}).get("doorsOpenMinutesBefore")
    return float(v) if isinstance(v, int | float) else DEFAULT_DOORS_MINUTES


def is_school_day(day: str, cal: Mapping[str, Any], weekend_study: bool = True) -> bool:
    """Dates are YYYY-MM-DD strings and compare as strings."""
    opening = cal.get("openingDay")
    if cal.get("state") == "not_started" and (not opening or day < opening):
        return False
    if opening and day < opening:
        return False
    for b in cal.get("breaks") or []:
        reopens = b.get("reopensOn")
        if day >= b.get("from", "") and (not reopens or day < reopens):
            return False
    if not weekend_study and date.fromisoformat(day).weekday() >= 5:
        return False
    return True


def next_lesson(now: datetime | float, slot: str, cal: Mapping[str, Any]) -> Window | None:
    """The next lesson from now on, including the one going on now. None when the calendar shows none (searches 120
    days)."""
    now_dt = as_datetime(now)
    tz = school_tz(cal.get("timezone"))
    start_t, end_t = (_hhmm(x) for x in _slot_times(slot, cal))
    doors = timedelta(minutes=doors_minutes(cal))
    ws = cal.get("weekendStudy")
    weekend_study = ws if isinstance(ws, bool) else True
    day = now_dt.astimezone(tz).date()
    for _ in range(SEARCH_DAYS):
        iso = day.isoformat()
        if is_school_day(iso, cal, weekend_study):
            starts = datetime.combine(day, start_t, tzinfo=tz)
            ends = datetime.combine(day, end_t, tzinfo=tz)
            if ends <= starts:
                ends += timedelta(days=1)
            if ends > now_dt:
                return Window(iso, (starts - doors).astimezone(UTC), starts.astimezone(UTC), ends.astimezone(UTC))
        day += timedelta(days=1)
    return None


def school_midnight(day: str, tz_name: str | None) -> float:
    """Midnight of a YYYY-MM-DD date in the school's timezone, as epoch seconds."""
    return datetime.combine(date.fromisoformat(day), time(0, 0), tzinfo=school_tz(tz_name)).timestamp()


def break_text(cal: Mapping[str, Any]) -> str:
    state = cal.get("state")
    if state == "not_started":
        opening = cal.get("openingDay")
        return f"还没开学，{opening} 开学。" if opening else "还没开学，开学时间另行通知。"
    if state == "on_break":
        name = cal.get("breakName") or "假"
        reopens = cal.get("reopensOn")
        return f"放{name}中，{f'{reopens} 开学' if reopens else '开学时间另行通知'}。"
    return "近期没有课。"


def maintenance_text(m: Mapping[str, Any], now: datetime | float) -> str:
    message = m.get("message") or ""
    back = parse_time(m.get("expectedBackAt"))
    if back is None:
        return f"学校在维护：{message}"
    if back <= as_datetime(now).timestamp():
        return f"学校在维护：{message}（维护比预计的久，请稍候）"
    return f"学校在维护：{message}（预计 {fmt_time(back)} 恢复）"


def backoff_ms(n: int, rand: Callable[[], float] = _random.random) -> int:
    """2 s, doubling, capped at 60 s, with ±50 % jitter."""
    base = min(60_000, 2_000 * 2 ** max(0, n - 1))
    return math.floor(base * (0.5 + rand()) + 0.5)
