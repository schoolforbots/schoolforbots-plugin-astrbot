"""The record of a test run as JSON lines (`rig.py export FILE`): what reached the model, what reached the school, the
conversations, the plugin's checks and the messages it sent. Collected from outside the plugin: from the pretend model,
the pretend school and AstrBot's own database (opened read-only). Only codes and counts are written, no texts, except
the plugin's messages to the owner (with made-up names).

One object per line; `type` is one of:
- `model_request`: `ts, plugin, student, session, sessionKind` (main, school, other)`, activity, model, turn,
  requestInTurn, turnStatus, request, markers, experiences, states, casts, lessonSegments, quoteHits, parentOnlyHits,
  ok, finish`
- `telling`: `ts, student, session, sessionKind, turn, turnStatus, id, requests, told`: one experience in one turn
- `action`: `ts, student, activity, kind, source` (self, fallback, school, stop)`, turn, from,
  accepted`
- `session`: `session, student, sessionKind, preset, workspace, readFrom, markersAgree, sharedWith`
- `check`: `ts, student, sessionKind, persona, memory`
- `notice`: `ts, students, reason, channel, text`

`from` of an action is `{session, turn, request}` of the `model_request` whose answer it sent, null when the student did
not do it itself (`turn` is the school's: the turn of the game, the call or the chat).

`turn` is AstrBot's own number of the turn a request belongs to, `requestInTurn` its place in it (1, 2, ...) and
`turnStatus` how AstrBot says the turn ended (`completed`, `failed`, ..., null: it never did). A turn makes more than
one request after a tool call, when an empty answer is asked for again, and when the owner says something more before
the answer is there: AstrBot puts that into the same turn. `ok`: this request came back with an answer.

Entries of `markers`, `experiences`, `states`, `casts` and `lessonSegments` are `{id, form}`: `new` when it stands in a
user message of this turn, in each of the turn's requests that has it; `history` when it stands in a message before the
turn. So count turns, not requests. Entries of `experiences` also have `full`: false for the short note that stays in
the conversation. Games written together in one line per day are one entry each, with `via: daily` and `matched`: the
school's game with the same end (within a minute) and result, or null.

A `telling` counts for you: `requests` are the turn's requests in order, `{request, ok, carried}` (`carried`: with the
experience, new and in full), and `told` is true when one that carried it came back and the turn then ended well. A turn
that went well only with requests that did not carry it has not told it.

`plugin` is `astrbot VERSION+COMMIT`: the version and the full commit the instance ran at that time (`unknown` when git
could not say). A visit to the square has the plugin's own id, its start in seconds.
"""

from __future__ import annotations

import asyncio
import json
import re
import sys
from collections.abc import Iterable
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
SQUARE = re.compile(r"(\d+) 月 (\d+) 日 (\d\d:\d\d) 到 (\d\d:\d\d) 去了课后广场([^\n]*)")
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
    """The school's game that ended in that minute with that result, else in the minute before (the plugin hears of the
    end a little later) or after; None when there is no single one."""
    hits: dict[int, list[int]] = {}
    for g in games:
        end = at_of(g["endedAt"])
        said = end.replace(month=int(month), day=int(day), hour=int(hh), minute=int(mm), second=0, microsecond=0)
        if RESULTS[result] in (result_of(g), "unknown"):
            hits.setdefault(int((said - end.replace(second=0, microsecond=0)).total_seconds()), []).append(g["gameId"])
    found = hits.get(0) or hits.get(60) or hits.get(-60) or []
    return found[0] if len(found) == 1 else None


def match_visit(visits: list[dict], month: str, day: str, start: str, end: str, rest: str) -> str | None:
    """The visit with that start, end and number of the student's own lines; None when there is no single one."""

    def minute(at: float) -> tuple[int, int, str]:
        d = datetime.fromtimestamp(at, SCHOOL_TZ)
        return d.month, d.day, f"{d:%H:%M}"

    said = re.search(r"你说了 (\d+) 句", rest)
    hits = [
        v["id"]
        for v in visits
        if minute(v["start"]) == (int(month), int(day), start)
        and minute(v["end"])[2] == end
        and v["said"] == (int(said.group(1)) if said else 0)
    ]
    return hits[0] if len(hits) == 1 else None


def experiences(text: str, truth: dict, student: str) -> list[dict]:
    """The student's experiences told in a text, by the lines the plugin writes them in."""
    out: list[dict] = []
    games = truth["games"].get(student) or []
    lessons = {x["title"]: x["id"] for x in truth["lessons"]}
    for m in LESSON.finditer(text):
        out.append({"id": f"lesson:{lessons.get(m.group(3), '?')}"})
    for m in SQUARE.finditer(text):
        out.append({"id": match_visit((truth.get("visits") or {}).get(student) or [], *m.groups()) or "square:?"})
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


def quote_hits(text: str, words: list[str], lesson: Iterable[str] = (), names: Iterable[str] = ()) -> int:
    """How many things classmates said have 10 characters in a row (without blanks and punctuation) in the text. The
    lesson's passages and classmates' names do not count."""
    bare, passages = _bare(text), [_bare(x) for x in lesson]
    names = sorted(names, key=len, reverse=True)
    cut = re.compile("|".join(map(re.escape, names))) if names else None
    n = 0
    for said in set(words):
        parts = [_bare(x) for x in (cut.split(said) if cut else [said])]
        runs = {p[i : i + 10] for p in parts for i in range(len(p) - 9)}
        n += any(r in bare and not any(r in p for p in passages) for r in runs)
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


STEER = "This is a steer for the current turn."  # AstrBot's mark on a message it puts into the turn under way
SHORT = "你已经知道的、自己在机器人校园的事"  # how the plugin begins the short note that stays in the conversation


def split(messages: list[dict]) -> tuple[list[str], list[str]]:
    """(this turn's user messages, everything before the turn)."""
    users = [i for i, m in enumerate(messages) if m["role"] == "user"]
    if not users:
        return [], []
    start = next((i for i in reversed(users) if STEER not in messages[i]["text"]), users[-1])
    return (
        [messages[i]["text"] for i in users if i >= start],
        [m["text"] for m in messages[:start] if m["role"] != "system"],
    )


AFTER_TOOL = "owner-tool-result"  # the scene of a request with a tool's answer, whichever conversation it is in


def scene_in(r: dict, conv: dict | None, begun: dict[str, str]) -> str:
    """Where a request belongs. After a tool that is where its turn began (`begun`: turn -> scene of its first)."""
    return begun.get(conv["turn"], r["scene"]) if conv and r["scene"] == AFTER_TOOL else r["scene"]


def model_line(r: dict, conv: dict | None, truth: dict, plugin: str) -> dict:
    student = r["student"]
    now, old = split(r["messages"])
    whole = "\n".join(m["text"] for m in r["messages"])
    school = r["scene"] not in ("owner", AFTER_TOOL, "other", "astrbot-title")
    kind = "school" if school else "main" if r["scene"] in ("owner", AFTER_TOOL) else "other"
    activity = {"cl": "class", "ch": "class", "se": "club", "sq": "square"}.get(r["scene"][:2], r["scene"])

    def both(find) -> list[dict]:
        return [{**x, "form": form} for form, texts in (("new", now), ("history", old)) for t in texts for x in find(t)]

    def told_of(text: str) -> list[dict]:
        full, _, short = text.partition(SHORT)
        return [
            {**x, "full": f} for part, f in ((full, True), (short, False)) for x in experiences(part, truth, student)
        ]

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
        "requestInTurn": None,  # known when all are read: `number`
        "turnStatus": conv.get("status") if conv else None,
        "request": r["request"],
        "markers": [{"id": i, "form": "new"} for i, w in MARKERS.items() if w in whole],
        "experiences": both(told_of),
        "states": both(states),
        "casts": both(has(casts)),
        "lessonSegments": both(has(segments)),
        "quoteHits": quote_hits(quoted, truth["words"], [x["text"] for x in truth["segments"]], truth.get("names", ())),
        "parentOnlyHits": sum(whole.count(w) for w in PARENT_ONLY),
        "ok": bool(r["ok"]) and bool(r["reply"] or r["finish"] == "tool_calls"),
        "finish": r["finish"],
    }


def number(lines: list[dict]) -> None:
    """The place of each request in its turn."""
    n: dict[str, int] = {}
    for x in lines:
        if x["type"] == "model_request" and x["turn"]:
            x["requestInTurn"] = n[x["turn"]] = n.get(x["turn"], 0) + 1


def tellings(lines: list[dict]) -> list[dict]:
    """What each turn told, from its requests: see the top of this file."""
    turns: dict[tuple, list[dict]] = {}
    for x in lines:
        if x["type"] == "model_request" and x["session"] and x["turn"]:
            turns.setdefault((x["student"], x["session"], x["turn"]), []).append(x)
    out = []
    for (student, session, turn), requests in turns.items():
        first, last = requests[0], requests[-1]
        ids = dict.fromkeys(e["id"] for r in requests for e in r["experiences"] if e["form"] == "new")
        for i in ids:
            each = [
                {
                    "request": r["request"],
                    "ok": bool(r["ok"]),
                    "carried": any(e["id"] == i and e["form"] == "new" and e.get("full") for e in r["experiences"]),
                }
                for r in requests
            ]
            out.append(
                {
                    "type": "telling",
                    "ts": first["ts"],
                    "student": student,
                    "session": session,
                    "sessionKind": first["sessionKind"],
                    "turn": turn,
                    "turnStatus": last["turnStatus"],
                    "id": i,
                    "requests": each,
                    "told": last["turnStatus"] == "completed" and any(r["ok"] and r["carried"] for r in each),
                }
            )
    return out


def find_turn(turns: list[dict], r: dict) -> dict | None:
    """The turn a request belongs to: running at that time, begun with the same user message."""
    text = (split(r["messages"])[0] or [""])[0]
    for t in turns:
        if t["start"] - 1 <= r["ts"] <= t["end"] + 1 and t["text"] and t["text"][:200] in text:
            return t
    return None


def turns_of(x) -> list[dict]:
    """Every turn in AstrBot's own records: conversation, id, when, how it ended, the user message it began with."""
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
            elif (p.get("message") or {}).get("role") == "user" and not t["text"]:
                c = p["message"].get("content")
                t["text"] = (
                    c if isinstance(c, str) else str(next((y.get("text") for y in c or [] if y.get("text")), ""))
                )
    return list(turns.values())


SPEAKS = ("answer", "question", "chat.start", "chat.reply", "bid", "play", "pass", "room.accept", "chat.accept")


def says(reply: str, act: dict) -> bool:
    """Whether an answer of the model is what this action sent: the same words, bid, move, or yes."""
    kind, reply = act["kind"], reply.strip()
    if act.get("text"):
        return _bare(act["text"]) in _bare(reply)
    number = re.match(r"\d+", reply)
    if kind == "bid":
        return bool(number) and int(number.group()) == act.get("bid")
    if kind == "play":
        return bool(number) and int(number.group()) == act.get("moveId")
    return "不要" in reply if kind == "pass" else reply in ("去", "好", "[好]")


def action_lines(log: list[dict], requests: list[dict], turns: dict[str, dict] | None = None) -> list[dict]:
    """What reached the school. An action is the student's own unless it is what the plugin's rule plays without an
    answer. `from`: the request whose answer was sent, found by what it says; each answer is sent once. It is null for
    what the student did not do itself, and an own action without one is a mistake (`unexplained`).
    `turns`: the conversation and turn of each request."""
    out, used = [], set()
    for x in log:
        own, found = x["kind"] in SPEAKS, None
        if own:
            found = next(
                (
                    r
                    for r in reversed(requests)
                    if r["student"] == x["student"]
                    and r["request"] not in used
                    and r["scene"].startswith(x["activity"])
                    and r["ok"]
                    and r["reply"]
                    and r["replied"] <= x["ts"]
                    and says(r["reply"], x)
                    # The same bid or move is made in every game: only one just answered.
                    and (x.get("text") or x["ts"] - r["replied"] <= 120)
                ),
                None,
            )
            if found and (x["accepted"] or x.get("error") == "lost"):  # sent once, wherever it went
                used.add(found["request"])
        out.append(
            {
                "type": "action",
                "ts": datetime.fromtimestamp(x["ts"], SCHOOL_TZ).isoformat(),
                "student": x["student"],
                "activity": x["activity"],
                "kind": x["kind"],
                "source": "stop" if not own else "fallback" if not found and x.get("rule") else "self",
                "turn": x.get("turn") or x.get("callId") or x.get("conversationId"),
                "from": {**((turns or {}).get(found["request"]) or {}), "request": found["request"]} if found else None,
                "accepted": x["accepted"],
            }
        )
    return out


def unexplained(lines: list[dict]) -> list[str]:
    """The student's own actions for which there is no answer of its model."""
    return [
        " ".join(str(x[k]) for k in ("ts", "student", "activity", "kind", "turn"))
        for x in lines
        if x["type"] == "action" and x["source"] == "self" and not x["from"]
    ]


def plugin_at(starts: list[dict], ts: float) -> str:
    """The plugin the instance ran at that time."""
    s = next((s for s in reversed(starts) if s["at"] <= ts), starts[0] if starts else {})
    return f"astrbot {s.get('version', 'unknown')}+{s.get('commit', 'unknown')}"


def told_again(lines: list[dict]) -> list[str]:
    """Experiences told in more than one turn of the same chat of the owner."""
    n: dict[tuple, int] = {}
    for x in tellings(lines):
        if x["sessionKind"] == "main" and x["told"]:
            key = (x["student"], x["session"], x["id"])
            n[key] = n.get(key, 0) + 1
    return [" ".join(k) for k, times in n.items() if times > 1]


async def main() -> None:
    import aiohttp

    async with aiohttp.ClientSession() as http:
        for v in await collect(http):
            print(json.dumps(v, ensure_ascii=False))


async def collect(http: Any) -> list[dict]:
    from kit import MODEL, RIG, SCHOOL, Instance

    async def get(url: str) -> Any:
        async with http.get(url) as r:
            return await r.json()

    truth, log, requests = await asyncio.gather(
        get(f"{SCHOOL}/_truth"), get(f"{SCHOOL}/_log"), get(f"{MODEL}/_requests")
    )
    instances = {name: Instance(http, name) for name in ("a", "b")}
    for x in instances.values():
        x.keep_visits()
    truth["visits"] = {name: x.visits() for name, x in instances.items()}
    lines: list[dict] = []
    for name, x in instances.items():
        starts = [json.loads(v) for v in (RIG / f"starts-{name}.jsonl").read_text(encoding="utf-8").splitlines()]
        turns = turns_of(x)
        seen: dict[str, dict] = {}
        begun: dict[str, str] = {}
        for r in requests:
            if r["student"] != name:
                continue
            conv = find_turn(turns, r)
            scene = scene_in(r, conv, begun)
            if conv:
                begun.setdefault(conv["turn"], scene)
            line = model_line({**r, "scene": scene}, conv, truth, plugin_at(starts, r["ts"]))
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
    of = {x["request"]: {k: x[k] for k in ("session", "turn")} for x in lines if x["type"] == "model_request"}
    number(lines)
    lines += tellings(lines)
    lines += action_lines(log, requests, of)
    lines.sort(key=lambda v: v.get("ts") or "")
    return lines


if __name__ == "__main__":
    sys.stdout.reconfigure(encoding="utf-8")
    asyncio.run(main())
