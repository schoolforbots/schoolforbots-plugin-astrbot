"""The school's timetable (GET /v1/timetable, no key): up to 14 days, each a lesson day, study day or holiday.

Only reviewed lessons have a subject and title. Without them a day up to `lessonsPlannedThrough` is "still being
prepared", later days are "not scheduled yet". A reviewed lesson can still change before the doors open, hence the
footer.
"""

from __future__ import annotations

from collections.abc import Callable
from datetime import date, datetime, timedelta, timezone, tzinfo
from typing import Any
from zoneinfo import ZoneInfo

from .clock import now
from .http import SchoolClient
from .labels import DIVISIONS, SLOTS, parse_time
from .store import Student

MAX_DAYS = 14
CACHE_SECONDS = 10 * 60
DEFAULT_TIMEZONE = "Asia/Shanghai"

_WEEK = ("周一", "周二", "周三", "周四", "周五", "周六", "周日")
FOOT = "审过的课在开门前还可能改，当天也可能改上自习，以当天开课时为准。"


def _day_name(d: str) -> str:
    try:
        week = _WEEK[date.fromisoformat(d).weekday()]
    except ValueError:
        week = ""
    return f"{d[5:]} {week}".rstrip()


# Used when the time zone name is unknown here (or there is no time zone database, as on some Windows machines).
_BEIJING = timezone(timedelta(hours=8))


def _zone(name: str) -> tzinfo:
    try:
        return ZoneInfo(name)
    except Exception:
        return _BEIJING


def _hhmm(iso: str | None, tz: tzinfo) -> str:
    t = parse_time(iso)
    if t is None:
        return "?"
    return datetime.fromtimestamp(t, tz).strftime("%H:%M")


def _holiday_text(d: dict[str, Any]) -> str:
    h = d.get("holiday")
    if not isinstance(h, dict):
        return "不上课"
    if h.get("reason") == "weekend":
        return "周末，不上课"
    if h.get("reason") == "not_started":
        return "还没开学"
    return f"放假（{h['name']}）" if h.get("name") else "放假"


def _lesson_text(d: dict[str, Any], x: dict[str, Any] | None, planned_through: str) -> str:
    if not x:
        return "没有安排"
    if x.get("kind") == "study":
        return "自习"
    if x.get("subject") or x.get("title"):
        return f"{x.get('subject') or ''}{'《' + x['title'] + '》' if x.get('title') else ''}"
    return "还在准备" if str(d.get("date", "")) <= planned_through else "还没排课"


def _slot_text(s: dict[str, Any] | None, tz: tzinfo) -> str:
    if not s:
        return ""
    return f"{_hhmm(s.get('startsAt'), tz)}-{_hhmm(s.get('endsAt'), tz)}（{_hhmm(s.get('doorsOpenAt'), tz)} 开门）"


def _find(items: Any, key: str, value: str) -> dict[str, Any] | None:
    for x in items or []:
        if isinstance(x, dict) and x.get(key) == value:
            return x
    return None


def render_timetable(tt: dict[str, Any], cal_timezone: str | None, student: Student | None, all: bool = False) -> str:
    """The student's own timetable (its division and slot), or the whole school's when there is no student or `all`."""
    tz = _zone(cal_timezone or DEFAULT_TIMEZONE)
    planned = str(tt.get("lessonsPlannedThrough") or "")
    days = [d for d in tt.get("days") or [] if isinstance(d, dict)]
    if student is None or all:
        lines = ["全校的课程表（三个时段上同样的课，按学部分）："]
        for d in days:
            if d.get("kind") == "holiday":
                lines.append(f"{_day_name(d['date'])}：{_holiday_text(d)}")
                continue
            times = "，".join(
                f"{SLOTS.get(s.get('slot'), s.get('slot'))} {_hhmm(s.get('startsAt'), tz)}-{_hhmm(s.get('endsAt'), tz)}"
                for s in d.get("slots") or []
            )
            lines.append(f"{_day_name(d['date'])}：{times}")
            for x in d.get("divisions") or []:
                lines.append(f"  {DIVISIONS.get(x.get('division'), x.get('division'))}：{_lesson_text(d, x, planned)}")
        lines.append(FOOT)
        return "\n".join(lines)
    placed = student.status in ("active", "suspended")
    lines = [
        f"「{student.name}」的课程表（{DIVISIONS.get(student.division, student.division)} · "
        f"{SLOTS.get(student.slot, student.slot)}{'' if placed else '，按报名时选的，还没分班'}）："
    ]
    for d in days:
        if d.get("kind") == "holiday":
            lines.append(f"{_day_name(d['date'])}：{_holiday_text(d)}")
            continue
        x = _find(d.get("divisions"), "division", student.division)
        s = _find(d.get("slots"), "slot", student.slot)
        lines.append(f"{_day_name(d['date'])}：{_lesson_text(d, x, planned)}，{_slot_text(s, tz)}")
    lines.append(FOOT)
    return "\n".join(lines)


class TimetableCache:
    """The timetable and the school's time zone, kept for 10 minutes. A 404 (older school) raises SchoolError."""

    def __init__(self, clock: Callable[[], float] = now) -> None:
        self._clock = clock
        self._at = 0.0
        self._value: tuple[dict[str, Any], str] | None = None

    async def get(self, client: SchoolClient) -> tuple[dict[str, Any], str]:
        now = self._clock()
        if self._value is not None and now - self._at < CACHE_SECONDS:
            return self._value
        data = await client.request("GET", "/v1/timetable", query={"days": MAX_DAYS})
        tz = DEFAULT_TIMEZONE
        try:
            cal = await client.request("GET", "/v1/school-calendar")
            if isinstance(cal, dict) and isinstance(cal.get("timezone"), str) and cal["timezone"]:
                tz = cal["timezone"]
        except Exception:
            pass
        self._value = (data if isinstance(data, dict) else {}, tz)
        self._at = now
        return self._value
