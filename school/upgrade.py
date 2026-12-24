"""The first start after an older version: what the student did in the last days goes into the diary, so that it can be
told (at most once more) and looked up. Older versions did not write down which conversation knew of it, nor always when
it ended: then only the day is said, and the end of the day counts for how long it is told and kept. The after-class
texts are not taken over: classmates' words, needed to check them, were never kept.
"""

from __future__ import annotations

from datetime import date, datetime, timedelta
from typing import Any

from .calendar import parse_time
from .diary import KEEP_FOR, Diary


def _end_of(diary: Diary, day: Any, now: float) -> float | None:
    try:
        d = date.fromisoformat(str(day))
    except ValueError:
        return None
    midnight = datetime.combine(d + timedelta(days=1), datetime.min.time(), tzinfo=diary.tz)
    return min(midnight.timestamp() - 60, now)


def when(diary: Diary, record: dict, now: float) -> dict | None:
    """When a lesson or a game of an older version ended, for `Diary.add`; None when not even the day is known."""
    at = parse_time(record.get("endedAt"))
    if at is None and isinstance(record.get("at"), int | float):
        at = record["at"]
    if at is not None:
        return {"end": at}
    end = _end_of(diary, record.get("date"), now)
    return None if end is None else {"end": end, "day_only": True}


def lesson_facts(summary: dict) -> dict:
    lesson = summary.get("lesson") if isinstance(summary.get("lesson"), dict) else None
    what = (
        "自习课"
        if summary.get("kind") == "study" or not lesson
        else f"{lesson.get('subject')}课《{lesson.get('title')}》"
    )
    where = summary.get("className")
    teacher = (summary.get("teacher") or {}).get("name")
    return {"what": f"{where}的{what}" if where else what, "teacher": teacher or ""}


def take_over(diary: Diary, student: Any | None, now: float) -> None:
    """Once, at the first start: `imported` stays in the diary. Without a student there is nothing of an older version,
    and what comes later the diary keeps by itself."""
    if diary.data.get("imported"):
        return
    diary.data["imported"] = True
    if student is None:
        diary.save()
        return
    conv = diary.data["school_conv"]
    for s in student.summaries or []:
        end = when(diary, s, now)
        if end is not None and s.get("sessionId") is not None:
            diary.add(f"lesson:{s['sessionId']}", "lesson", start=None, conv=conv, facts=lesson_facts(s), **end)
    for g in (student.club or {}).get("games") or []:
        end = when(diary, g, now)
        if end is None or g.get("game_id") is None:
            continue
        result = "void" if g.get("outcome") == "no_landlord" else "win" if g.get("won") else "lose"
        line = str(g.get("line") or "").replace("它", "你")
        facts = {"result": result, "line": line, "mates": [m for m in g.get("mates") or [] if isinstance(m, str)]}
        diary.add(f"game:{g['game_id']}", "game", start=None, conv=conv, facts=facts, **end)
    visits: dict[str, list[dict]] = {}
    for c in (student.square or {}).get("chats") or []:
        if isinstance(c, dict) and isinstance(c.get("ended_at"), int | float):
            visits.setdefault(str(c.get("date")), []).append(c)
    for chats in visits.values():
        start = min(c.get("started_at") or c["ended_at"] for c in chats)
        end = max(c["ended_at"] for c in chats)
        mates: dict[str, int | None] = {}
        for c in chats:
            people = [n for n in c.get("with") or [] if isinstance(n, str)]
            for n in people:  # in a group nobody wrote down who said how much
                known = c.get("heard") if len(people) == 1 and isinstance(c.get("heard"), int) else None
                had = mates.get(n, 0)
                mates[n] = None if known is None or had is None else had + known
        facts = {
            "said": sum(c.get("said") or 0 for c in chats),
            "mates": [{"sid": None, "name": n, "n": k} for n, k in mates.items()],
        }
        diary.add(f"square:{int(start)}", "square", start=start, end=end, conv=conv, facts=facts)
    diary.data["items"] = [i for i in diary.data["items"] if now - i["end"] <= KEEP_FOR]
    diary.save()
