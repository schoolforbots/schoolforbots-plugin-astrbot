"""The record of a test run as JSON lines (`rig.py export FILE`): what reached the model, what reached the school, the
conversations, the plugin's checks and the messages it sent. Collected from outside the plugin: from the pretend model,
the pretend school and AstrBot's own database (opened read-only). Only codes and counts are written, no texts, except
the plugin's messages to the owner (with made-up names).

One object per line; `type` is one of:
- `model_request`: `ts, plugin, student, session, sessionKind` (main, school, other)`, activity, model, turn, request,
  markers, experiences, states, casts, lessonSegments, quoteHits, parentOnlyHits, ok, finish`
- `action`: `ts, student, activity, kind, source` (self, fallback, school, stop)`, turn, accepted`
- `session`: `session, student, sessionKind, preset, workspace, readFrom, markersAgree, sharedWith`
- `check`: `ts, student, sessionKind, persona, memory`
- `notice`: `ts, students, reason, channel, text`

Entries of `markers`, `experiences`, `states`, `casts` and `lessonSegments` are `{id, form}`: `new` when it stands in
this turn's user message, at the turn's first request; `history` when it stands in an earlier message. Games written
together in one line per day are one entry each, with `via: daily` and `matched`: the school's game with the same end
(within a minute) and result, or null.
"""

from __future__ import annotations

import asyncio
import json
import re
import sys
from datetime import UTC, datetime, timedelta, timezone
from typing import Any

SCHOOL_TZ = timezone(timedelta(hours=8))
MARKERS = {
    "persona:a": "琥珀罗盘",
    "persona:b": "翡翠沙漏",
    "memory:a": "杏仁灯塔",
    "memory:b": "柠檬风车",
}
OWN = {"a": {"persona:a", "memory:a"}, "b": {"persona:b", "memory:b"}}
# Words of the plugin's checks and messages to the owner, which no student may ever see.
PARENT_ONLY = ("没有核对到", "核对到了", "查不出", "人格核对", "记忆核对", "可能是插件判断错", "会话打不开")
DAY = re.compile(r"(\d+) 月 (\d+) 日")
DAILY = re.compile(r"(\d+) 月 (\d+) 日(又)?打了 \d+ 局斗地主[^：\n]*：([^\n]+)")
DAILY_GAME = re.compile(r"(\d\d):(\d\d) (赢|输|作废|没收到结果)")
GAME = re.compile(r"(\d+) 月 (\d+) 日 (\d\d):(\d\d) 打完一局斗地主[^\n]*?(赢了|输了|作废|没收到结果)")
LESSON = re.compile(r"(\d+) 月 (\d+) 日[^\n]*?上了[^\n]*?《([^》]+)》")
SQUARE = re.compile(r"(\d+) 月 (\d+) 日 (\d\d:\d\d) 到 (\d\d:\d\d) 去了课后广场")
STATE = re.compile(r"【你(此刻在|已经离开)(教室|斗地主社|课后广场)】(?:（(\d\d:\d\d)）)?")
PLACES = {"教室": "class", "斗地主社": "club", "课后广场": "square"}
RESULTS = {"赢": "win", "赢了": "win", "输": "lose", "输了": "lose", "作废": "void", "没收到结果": "unknown"}


def result_of(game: dict) -> str:
    if game.get("outcome") == "no_landlord":
        return "void"
    return "win" if (game.get("score") or 0) > 0 else "lose"


def at_of(iso: str) -> datetime:
    return datetime.fromisoformat(iso.replace("Z", "+00:00")).astimezone(SCHOOL_TZ)


def match_game(games: list[dict], month: str, day: str, hh: str, mm: str, result: str) -> int | None:
    """The school's game that ended then (within a minute) with that result; None when there is no single one."""
    hits = []
    for g in games:
        end = at_of(g["endedAt"])
        said = end.replace(month=int(month), day=int(day), hour=int(hh), minute=int(mm), second=0, microsecond=0)
        if abs((end.replace(second=0, microsecond=0) - said).total_seconds()) <= 60 and (
            RESULTS[result] in (result_of(g), "unknown")
        ):
            hits.append(g["gameId"])
    return hits[0] if len(hits) == 1 else None


def experiences(text: str, truth: dict, student: str) -> list[dict]:
    """The student's experiences told in a text, by the lines the plugin writes them in."""
    out: list[dict] = []
    games = truth["games"].get(student) or []
    lessons = {x["title"]: x["id"] for x in truth["lessons"]}
    for m in LESSON.finditer(text):
        out.append({"id": f"lesson:{lessons.get(m.group(3), '?')}"})
    for m in SQUARE.finditer(text):
        out.append({"id": f"square:{m.group(1)}-{m.group(2)}T{m.group(3)}"})
    for m in GAME.finditer(text):
        hit = match_game(games, *m.groups()[:4], m.group(5))
        out.append({"id": f"game:{hit or '?'}", "matched": hit})
    for m in DAILY.finditer(text):
        for g in DAILY_GAME.finditer(m.group(4)):
            hit = match_game(games, m.group(1), m.group(2), *g.groups())
            out.append({"id": f"game:{hit or '?'}", "via": "daily", "matched": hit})
    return out


def states(text: str) -> list[dict]:
    return [
        {"id": f"state:{PLACES[m.group(2)]}:{m.group(3) or '?'}:{'in' if m.group(1) == '此刻在' else 'left'}"}
        for m in STATE.finditer(text)
    ]


def _bare(text: str) -> str:
    return re.sub(r"[\W_]+", "", text)


def quote_hits(text: str, words: list[str]) -> int:
    """How many different places have 10 characters in a row (without blanks and punctuation) a classmate said."""
    bare = _bare(text)
    n = 0
    for w in {_bare(x) for x in words}:
        n += any(w[i : i + 10] in bare for i in range(len(w) - 9))
    return n


def told_part(text: str) -> str:
    """Only the lines in which the plugin tells of an experience or a state, with what belongs to them (indented)."""
    keep, on = [], False
    for line in text.splitlines():
        head = bool(re.match(r"\s*- ?(\d+ 月 \d+ 日|【你)", line))
        on = head or (on and line.startswith("  "))
        if on:
            keep.append(line)
    return "\n".join(keep)


def split(messages: list[dict]) -> tuple[str, str, bool]:
    """(this turn's user message, everything before it, whether this is the turn's first request)."""
    users = [i for i, m in enumerate(messages) if m["role"] == "user"]
    if not users:
        return "", "", False
    old = "\n".join(m["text"] for m in messages[: users[-1]] if m["role"] != "system")
    return messages[users[-1]]["text"], old, users[-1] == len(messages) - 1


def model_line(r: dict, conv: dict | None, truth: dict, plugin: str) -> dict:
    student = r["student"]
    text, old, first = split(r["messages"])
    whole = "\n".join(m["text"] for m in r["messages"])
    school = r["scene"] not in ("owner", "other", "astrbot-title")
    kind = "school" if school else "main" if r["scene"] == "owner" else "other"
    activity = {"cl": "class", "ch": "class", "se": "club", "sq": "square"}.get(r["scene"][:2], r["scene"])

    def both(find) -> list[dict]:
        out = [{**x, "form": "new" if first else "history"} for x in find(text)]
        return out + [{**x, "form": "history"} for x in find(old)]

    def has(items: list[tuple[str, str]]) -> Any:
        return lambda t: [{"id": i} for i, w in items if w and w in t]

    segments = [(x["id"], x["text"]) for x in truth["segments"]]
    casts = [(f"cast:{x['id']}", x["title"]) for x in truth["casts"]]
    quoted = told_part(whole) if kind == "school" else whole
    return {
        "type": "model_request",
        "ts": datetime.fromtimestamp(r["ts"], SCHOOL_TZ).isoformat(),
        "plugin": plugin,
        "student": student,
        "session": conv["cid"] if conv else None,
        "sessionKind": kind,
        "activity": activity if school else None,
        "model": r["model"],
        "turn": conv["turn"] if conv else None,
        "request": r["request"],
        "markers": [{"id": i, "form": "new"} for i, w in MARKERS.items() if w in whole],
        "experiences": both(lambda t: experiences(t, truth, student)),
        "states": both(states),
        "casts": both(has(casts)),
        "lessonSegments": both(has(segments)),
        "quoteHits": quote_hits(quoted, truth["words"]),
        "parentOnlyHits": sum(whole.count(w) for w in PARENT_ONLY),
        "ok": bool(r["ok"]) and bool(r["reply"] or r["finish"] == "tool_calls"),
        "finish": r["finish"],
    }


def find_turn(turns: list[dict], r: dict) -> dict | None:
    """The turn a request belongs to: running at that time, with the same user message."""
    text, _, _ = split(r["messages"])
    for t in turns:
        if t["start"] - 1 <= r["ts"] <= t["end"] + 1 and t["text"] and t["text"][:200] in text:
            return t
    return None


def turns_of(x) -> list[dict]:
    """Every turn in AstrBot's own records: conversation, id, when, the user's text."""
    rows = x.sql(
        "select c.conversation_id, e.type, e.event_id, e.payload, e.created_at from conversation_events e"
        " join conversations_v3 c on c.id = e.conversation_ref order by e.conversation_ref, e.seq"
    )
    turns: dict[str, dict] = {}
    for cid, kind, event_id, payload, created in rows:
        p = json.loads(payload or "{}")
        at = datetime.fromisoformat(str(created)).replace(tzinfo=UTC).timestamp()
        if kind == "turn.started":
            turns[event_id] = {"cid": cid, "turn": event_id, "start": at, "end": float("inf"), "text": ""}
        elif p.get("turn_id") in turns:
            t = turns[p["turn_id"]]
            if kind == "turn.finished":
                t["end"], t["status"] = at, p.get("status")
            elif (p.get("message") or {}).get("role") == "user":
                c = p["message"].get("content")
                t["text"] = (
                    c if isinstance(c, str) else str(next((y.get("text") for y in c or [] if y.get("text")), ""))
                )
    return list(turns.values())


def action_lines(log: list[dict], requests: list[dict]) -> list[dict]:
    """What reached the school. An action is the student's own when a good answer of its model came just before it."""
    out = []
    speaks = ("answer", "question", "chat.start", "chat.reply", "bid", "play", "pass", "room.accept", "chat.accept")
    for x in log:
        before = [r for r in requests if r["student"] == x["student"] and 0 <= x["ts"] - r["ts"] <= 120]
        good = [r for r in before if r["ok"] and r["reply"] and r["scene"] != "owner"]
        source = "stop"
        if x["kind"] in speaks:
            source = "self" if good and good[-1] is ([r for r in before if r["scene"] != "owner"] or [None])[-1] else ""
            source = source or "fallback"
        out.append(
            {
                "type": "action",
                "ts": datetime.fromtimestamp(x["ts"], SCHOOL_TZ).isoformat(),
                "student": x["student"],
                "activity": x["activity"],
                "kind": x["kind"],
                "source": source,
                "turn": x.get("turn") or x.get("callId") or x.get("conversationId"),
                "accepted": x["accepted"],
            }
        )
    return out


async def main() -> None:
    import aiohttp
    from kit import MODEL, PLUGIN, SCHOOL, Instance

    async with aiohttp.ClientSession() as http:

        async def get(url: str) -> Any:
            async with http.get(url) as r:
                return await r.json()

        truth, log, requests = await asyncio.gather(
            get(f"{SCHOOL}/_truth"), get(f"{SCHOOL}/_log"), get(f"{MODEL}/_requests")
        )
        lines: list[dict] = []
        for name in ("a", "b"):
            x = Instance(http, name)
            meta = (x.data / "plugins" / PLUGIN / "metadata.yaml").read_text(encoding="utf-8")
            plugin = "astrbot " + (re.search(r"^version:\s*(\S+)", meta, re.M) or [None, "?"])[1]
            turns = turns_of(x)
            seen: dict[str, dict] = {}
            for r in requests:
                if r["student"] != name:
                    continue
                line = model_line(r, find_turn(turns, r), truth, plugin)
                lines.append(line)
                if line["session"]:
                    s = seen.setdefault(line["session"], {"kind": line["sessionKind"], "marks": set()})
                    s["marks"] |= {m["id"] for m in line["markers"]}
            for cid, s in seen.items():
                lines.append(
                    {
                        "type": "session",
                        "session": cid,
                        "student": name,
                        "sessionKind": s["kind"],
                        "preset": None,
                        "workspace": None,
                        "readFrom": "data_v4.db",
                        "markersAgree": s["marks"] <= OWN[name],
                        "sharedWith": [],
                    }
                )
            diary = x.file("diary.json")
            for c in diary.get("checks") or []:
                at = datetime.fromtimestamp(c["at"], SCHOOL_TZ).isoformat()
                kind = {k: c.get(k) for k in ("persona", "memory")}
                lines.append({"type": "check", "ts": at, "student": name, "sessionKind": c.get("kind"), **kind})
            for n in x.sent():
                lines.append(
                    {
                        "type": "notice",
                        "ts": n["at"],
                        "students": [name],
                        "reason": n["reason"],
                        "channel": "private",
                        "text": n["text"],
                    }
                )
        lines += action_lines(log, requests)
        lines.sort(key=lambda v: v.get("ts") or "")
        for v in lines:
            print(json.dumps(v, ensure_ascii=False))


if __name__ == "__main__":
    sys.stdout.reconfigure(encoding="utf-8")
    asyncio.run(main())
