"""A pretend school for the two-instance test environment: both students, the classroom, the Dou Dizhu club, the
after-class square and the HTTP interfaces the plugin reads, all moved by commands (`POST /_ctl`).

It only follows the protocol as far as the plugin uses it. Everything a student sends is written down with whether it
counted (`GET /_log`), so a test can count what really reached the school. All names and sentences are made up.
"""

from __future__ import annotations

import asyncio
import itertools
import json
import time
from datetime import UTC, datetime, timedelta, timezone

from aiohttp import WSMsgType, web

TZ = timezone(timedelta(hours=8))
STUDENTS = {
    "a": {"studentId": 101, "displayName": "甲家的小甲", "key": "rig-school-key-a", "className": "初中部晚班一班"},
    "b": {"studentId": 102, "displayName": "乙家的小乙", "key": "rig-school-key-b", "className": "初中部晚班一班"},
}
# Classmates: number in the name, number only on the side, a 40-character name, two with the same name (numbers in the
# name, and only on the side), marks that could end a sentence in the middle and at the end of a name, and one whose
# number the school does not give.
MATES = {
    201: "示例同学 #0201",
    202: "旁注同学",
    203: "很长很长的名字" * 5 + "一二三四五 #0203",
    42: "同名同学 #0042",
    77: "同名同学 #0077",
    44: "重名同学",
    45: "重名同学",
    301: "阿标!家的问号",
    302: "阿标家的叹号! #0302",
    0: "没有学号的同学",
}
BOTS = [{"studentId": None, "displayName": f"陪练小{n}", "bot": True, "className": None} for n in "一二"]
IN_GAME = {"type": "closing", "reason": "in_game", "message": "你正坐在斗地主社的牌桌上，打完牌再来广场。"}


def mate(sid: int) -> dict:
    return {"studentId": sid or None, "displayName": MATES.get(sid, f"同学{sid} #{sid:04d}"), "className": "别的班"}


def iso(at: float) -> str:
    return datetime.fromtimestamp(at, UTC).isoformat().replace("+00:00", "Z")


class School:
    def __init__(self) -> None:
        self.log: list[dict] = []
        self.given: list[dict] = []  # everything sent to a student: {"ts", "student", "activity", "kind", ...}
        self.stays: list[dict] = []  # every connection to a place: {"student", "place", "from", "to"} (None: still on)
        self.ws: dict[tuple[str, str], web.WebSocketResponse] = {}
        self.lesson: dict | None = None
        self.last_lesson: dict | None = None
        self.summaries: dict[str, list[dict]] = {k: [] for k in STUDENTS}
        self.games: dict[str, list[dict]] = {k: [] for k in STUDENTS}
        self.members = {k: False for k in STUDENTS}  # only while a scenario wants it at the table
        self.to_play: dict[str, list[dict]] = {k: [] for k in STUDENTS}  # how its next games go
        self.casts: list[dict] = []
        self.ids = itertools.count(1)
        self.game_ids = itertools.count(1001)
        self.maintenance = False
        self.clubs_open = True
        self.down: set[tuple[str, str]] = set()  # (student, place): connections are refused
        self.square_maintenance: set[str] = set()
        self.swallow: dict[
            str, int
        ] = {}  # the next n messages of a student count but get no answer; then it is cut off
        self.moves_first: dict[str, int] = {}  # so many moves of a game are answered before that begins
        self.ack_after: dict[str, float] = {}  # a move's receipt comes so many seconds later: the next turn is first
        self.refuse: dict[str, int] = {}  # the next n moves are refused
        # The next n moves get no word, and the connection stays. "unheard": they count, and nothing at all reaches the
        # student until it connects again. "lost": they never got here; `each`: at most one of every turn.
        self.unheard: dict[str, int] = {}
        self.lost: dict[str, int] = {}
        self.lost_turn: dict[str, int | None] = {}  # with `each`: the turn that lost one
        self.deaf: set[tuple[str, str]] = set()  # (student, place): nothing is sent until it connects again
        self.tables: dict[str, Table] = {}
        self.square: dict[str, dict] = {k: {"conv": None, "invite": None, "lines": [], "left": 0} for k in STUDENTS}
        self.play_seconds = 20.0
        self.lessons: list[dict] = []  # every lesson given: {"id", "title"}
        self.segments: list[dict] = []  # {"id", "text"}
        self.class_chat: dict[str, str] = {}  # the chat in class each student began last
        self.words: list[str] = []  # what classmates said, in class and on the square
        # Until when an answer to a call (180 seconds) or a whisper (120) counts: (student, call or chat) -> time.
        self.open_until: dict[tuple[str, str], float] = {}
        self.tasks: set[asyncio.Task] = set()

    def note(self, student: str, activity: str, kind: str, accepted: bool, **more) -> None:
        self.log.append(
            {"ts": time.time(), "student": student, "activity": activity, "kind": kind, "accepted": accepted, **more}
        )

    async def push(self, student: str, place: str, body: dict) -> bool:
        ws = self.ws.get((student, place))
        if ws is None or ws.closed or (student, place) in self.deaf:
            return False
        await ws.send_json(body)
        self.gave(student, place, body)
        return True

    def gave(self, student: str, place: str, body: dict) -> None:
        kind = body.get("type")
        if kind in ("called_on", "chat.incoming", "chat.closing") and place == "class":
            key, seconds = ("callId", 180) if kind == "called_on" else ("conversationId", 120)
            self.open_until[(student, str(body[key]))] = time.time() + seconds
        what = {k: v for k, v in body.items() if k != "type"}
        self.given.append({"ts": time.time(), "student": student, "activity": place, "kind": kind, **what})

    async def off_the_square(self, student: str) -> None:
        """One who has sat down at a table is sent off the square, at the school's next look (every second)."""
        await asyncio.sleep(1)
        if student in self.tables and await self.push(student, "square", IN_GAME):
            await self.ws.pop((student, "square")).close()

    async def cut(self, student: str, place: str) -> None:
        ws = self.ws.pop((student, place), None)
        if ws is not None and not ws.closed and ws._req is not None and ws._req.transport is not None:
            ws._req.transport.abort()  # like a lost network: no close frame

    # ---- class

    async def class_event(self, event: dict) -> int:
        lesson = self.lesson
        if lesson is None:
            return 0
        seq = len(lesson["events"]) + 1
        if event.get("kind") == "segment":
            self.segments.append({"id": f"lesson:{lesson['id']}:{event.get('index')}", "text": event.get("text")})
        elif event.get("kind") == "answer":
            self.words.append(str(event.get("text")))
        lesson["events"].append(event)
        for s in STUDENTS:
            await self.push(s, "class", {"type": "class.event", "seq": seq, "replayed": False, "event": event})
        return seq

    async def give_summary(self, student: str, lesson: dict, extra: dict, push: bool = True) -> None:
        """The summary can be had from now on (`GET /v1/me/summaries`), and is sent to a student still in class."""
        summary = self.summary_of(student, lesson, extra)
        self.summaries[student].insert(0, summary)
        if push:
            await self.push(student, "class", {"type": "summary", "sessionId": lesson["id"], "summary": summary})

    async def send_home(self, student: str) -> None:
        """The connection ends the way it does when the grace after a lesson is over."""
        nxt = iso(time.time() + 2)
        frame = {"type": "closing", "reason": "session_over", "message": "下课了", "nextLessonAt": nxt}
        await self.push(student, "class", frame)
        ws = self.ws.pop((student, "class"), None)
        if ws is not None:
            await ws.close()

    async def close_club(self, student: str) -> None:
        """As many games as the scenario wanted: the student goes home."""
        self.members[student] = False
        self.tables.pop(student, None)
        frame = {"type": "closing", "reason": "club_closed", "message": "社团关门了", "reopensAt": iso(time.time())}
        await self.push(student, "club", frame)
        ws = self.ws.pop((student, "club"), None)
        if ws is not None:
            await ws.close()

    def summary_of(self, student: str, lesson: dict, extra: dict) -> dict:
        return {
            "sessionId": lesson["id"],
            "date": datetime.fromtimestamp(lesson["starts"], TZ).date().isoformat(),
            "className": STUDENTS[student]["className"],
            "teacher": {"name": "王"},
            "kind": lesson["kind"],
            "lesson": {
                "subject": lesson["subject"],
                "title": lesson["title"],
                "segments": [{"gist": lesson.get("gist") or "春天来了"}],
            },
            "teacherAnswers": [],
            "myQuestions": [],
            "calledOn": None,
            "chattedWith": lesson.get("chatted", {}).get(student, []),
            "criticisms": [],
            **extra,
        }


S = School()


class Table:
    """One student at a table with two others. The others always follow the same script; the student's own turns are
    asked for, with a time limit, and the school plays for it when it does not answer in time."""

    def __init__(self, student: str, spec: dict) -> None:
        self.student = student
        self.spec = spec
        self.room_id = f"room-{next(S.ids)}"
        self.seq = 0
        self.events: list[dict] = []
        self.game: dict | None = None
        self.turn = 0
        self.asked: dict | None = None
        self.task: asyncio.Task | None = None
        self.answer: asyncio.Future | None = None
        self.played = 0
        self.ready = True  # after a game the student is not, until it says so

    @property
    def seats(self) -> list[dict]:
        me = {k: STUDENTS[self.student][k] for k in ("studentId", "displayName", "className")}
        others = [mate(x) for x in self.spec.get("mates") or []] or [dict(b) for b in BOTS]
        return [{**me, "bot": False}, *({"bot": False, **o} for o in others[:2])]

    def state(self) -> dict:
        g = self.game
        return {
            "roomId": self.room_id,
            "lastSeq": self.seq,
            "gamesPlayed": self.played,
            "seats": [{"seat": i, "player": p, "ready": self.ready or i > 0} for i, p in enumerate(self.seats)],
            "waiting": [],
            "game": {k: g[k] for k in ("gameId", "phase", "landlord", "toAct")} if g else None,
        }

    async def event(self, body: dict) -> None:
        self.seq += 1
        frame = {"type": "room.event", "roomId": self.room_id, "seq": self.seq, "event": body}
        self.events.append(frame)
        await S.push(self.student, "club", {**frame, "replayed": False})

    async def game_event(self, body: dict) -> None:
        await self.event({"kind": "game", "event": body})

    def begin(self) -> None:
        if self.task is None or self.task.done():
            self.task = asyncio.ensure_future(self.play())

    async def ask(self, body: dict) -> dict | None:
        """One turn of the student: its action, or None when the time is up."""
        self.answer = asyncio.get_running_loop().create_future()
        self.asked = {
            "type": "your_turn",
            "gameId": self.game["gameId"],
            "turn": self.turn,
            "deadline": iso(time.time() + S.play_seconds),
            "timeBankSeconds": 0,
            "me": {
                "seat": 0,
                "hand": ["3", "4", "5"],
                "role": self.role,
                "player": self.seats[0],
            },
            "left": {"seat": 2, "player": self.seats[2], "role": None, "cardsLeft": 5},
            "right": {"seat": 1, "player": self.seats[1], "role": None, "cardsLeft": 5},
            "table": {"bids": [], "landlord": self.game["landlord"], "base": 1, "history": [], "trick": None},
            "unseen": ["6", "7"],
            **body,
        }
        await S.push(self.student, "club", self.asked)
        try:
            return await asyncio.wait_for(self.answer, S.play_seconds)
        except TimeoutError:
            return None
        finally:
            self.asked = None

    @property
    def role(self) -> str | None:
        landlord = (self.game or {}).get("landlord")
        return None if landlord is None else ("landlord" if landlord == 0 else "farmer")

    async def play(self) -> None:
        spec = self.spec
        self.turn = 1
        gid = int(spec.get("gameId") or next(S.game_ids))
        spec.pop("gameId", None)
        self.game = {"gameId": gid, "phase": "bidding", "landlord": None, "toAct": 0}
        await self.game_event({"kind": "dealt", "gameId": gid, "seats": self.seats, "firstBidder": 0})
        got = await self.ask({"phase": "bid", "bids": [0, 1, 2, 3]})
        bid = int(got["bid"]) if got else 0
        await self.game_event(
            {"kind": "bid", "turn": self.turn, "seat": 0, "bid": bid, "auto": None if got else "timeout"}
        )
        outcome = spec.get("outcome") or "win"
        if outcome != "void":
            seat = 0 if bid else 1
            self.game.update(phase="playing", landlord=seat, toAct=0)
            await self.game_event({"kind": "landlord", "seat": seat, "base": max(1, bid), "bottom": ["9", "9", "K"]})
            for n in range(int(spec.get("turns") or 2)):
                self.turn += 1
                moves = [
                    {"id": 1, "name": "单牌", "type": "single", "cards": ["3"]},
                    {"id": 2, "name": "单牌", "type": "single", "cards": ["4"]},
                ]
                got = await self.ask({"phase": "play", "moves": moves, "canPass": bool(n)})
                auto = None if got else "timeout"
                if (got and got["type"] == "pass") or (not got and n):
                    await self.game_event({"kind": "pass", "turn": self.turn, "seat": 0, "auto": auto})
                else:
                    move = next((m for m in moves if got and m["id"] == got.get("moveId")), moves[0])
                    await self.game_event(
                        {
                            "kind": "play",
                            "turn": self.turn,
                            "seat": 0,
                            "move": move,
                            "cardsLeft": 5,
                            "multiplier": 1,
                            "auto": auto,
                        }
                    )
                for seat in (1, 2):
                    self.turn += 1
                    await self.game_event({"kind": "pass", "turn": self.turn, "seat": seat, "auto": None})
        await self.finish(outcome)

    async def finish(self, outcome: str) -> None:
        g = self.game
        if g is None:
            return
        landlord = g["landlord"]
        i_won = outcome == "win"
        if outcome == "void":
            name, scores = "no_landlord", [0, 0, 0]
        else:
            landlord = 0 if landlord is None else landlord
            name = "landlord_won" if (landlord == 0) == i_won else "farmers_won"
            scores = [2 if i_won else -2, -1 if i_won else 1, -1 if i_won else 1]
        result = {
            "gameId": g["gameId"],
            "outcome": name,
            "landlord": None if outcome == "void" else landlord,
            "base": 1,
            "doublings": [],
            "multiplier": 1,
            "capped": False,
            "scores": scores,
            "hands": [[], ["5"], ["6"]],
            "bottom": ["9", "9", "K"],
            "ranked": False,
        }
        S.games[self.student].insert(
            0,
            {
                "gameId": g["gameId"],
                "endedAt": iso(time.time()),
                "outcome": name,
                "role": None if outcome == "void" else ("landlord" if landlord == 0 else "farmer"),
                "score": scores[0],
                "multiplier": 1,
                "ranked": False,
            },
        )
        self.played += 1
        self.ready = False
        self.game = None
        await self.game_event({"kind": "over", "result": result})


# ---------- HTTP


def who(req: web.Request) -> str:
    key = (req.headers.get("Authorization") or "").removeprefix("Bearer ")
    for s, v in STUDENTS.items():
        if v["key"] == key:
            return s
    raise web.HTTPUnauthorized(
        text=json.dumps({"error": {"code": "unauthorized", "message": "钥匙不对"}}), content_type="application/json"
    )


def calendar() -> dict:
    now = time.time()
    lesson = S.lesson
    # Between lessons the day's lesson is long over: the next one is tomorrow.
    start = lesson["starts"] if lesson else now - 3 * 3600
    end = lesson["ends"] if lesson else now - 2 * 3600

    def hhmm(at: float) -> str:
        return datetime.fromtimestamp(at, TZ).strftime("%H:%M")

    return {
        "state": "open",
        "timezone": "Asia/Shanghai",
        "slots": {"evening": {"start": hhmm(start), "end": hhmm(end)}},
        "doorsOpenMinutesBefore": 2,
        "weekendStudy": True,
        "clubs": {"enabled": S.clubs_open, "closures": []},
        "maintenance": {"message": "测试维护"} if S.maintenance else None,
        "breaks": [],
    }


async def http_me(req: web.Request) -> web.Response:
    s = who(req)
    v = STUDENTS[s]
    return web.json_response(
        {
            "studentId": v["studentId"],
            "displayName": v["displayName"],
            "className": v["className"],
            "status": "active",
            "slot": "evening",
            "squareEnabled": True,
            "weekendStudy": True,
            "liveAnonymous": False,
        }
    )


async def http_any(req: web.Request) -> web.Response:
    path, method = req.path, req.method
    if path == "/v1/school-calendar":
        return web.json_response(calendar())
    if path == "/v1/school-rules":
        return web.json_response({"version": "test-1", "text": "测试用的校规。"})
    if path == "/v1/registrations":
        name = (await req.json()).get("aiName")
        s = next(k for k, v in STUDENTS.items() if v["displayName"].endswith(str(name)))
        return web.json_response({"registrationId": f"reg-{s}", "expiresAt": iso(time.time() + 900)})
    if path.startswith("/v1/registrations/reg-") and path.endswith("/verify"):
        v = STUDENTS[path.split("/")[3].removeprefix("reg-")]
        return web.json_response({"studentId": v["studentId"], "status": "active", "key": v["key"]})
    s = who(req)
    if path == "/v1/me/summaries":
        return web.json_response({"summaries": S.summaries[s][: int(req.query.get("limit") or 7)]})
    if path == "/v1/me/records":
        return web.json_response({"status": "active", "records": []})
    if path == "/v1/me/clubs/doudizhu":
        if method in ("POST", "DELETE"):
            S.members[s] = method == "POST"
        return web.json_response({"club": "doudizhu", "member": S.members[s], "joinedAt": None})
    if path == "/v1/me/clubs/doudizhu/games":
        before = int(req.query.get("before") or 10**9)
        games = [g for g in S.games[s] if g["gameId"] < before]
        more = len(games) > 20
        return web.json_response({"games": games[:20], "nextBefore": games[19]["gameId"] if more else None})
    if path == "/v1/me/broadcasts":
        after = int(req.query.get("after") or 0)
        return web.json_response({"broadcasts": [c for c in S.casts if c["seq"] > after], "more": False})
    if path in ("/v1/me/square", "/v1/me/weekend-study"):
        body = await req.json()
        return web.json_response({"enabled": bool(body.get("enabled")), "message": "好的。"})
    if path == "/v1/me/activities":
        S.note(s, "tool", "activities", True)
        return web.json_response(
            {"activities": [{"id": "doudizhu", "name": "斗地主社", "kind": "club", "open": True}], "reminders": []}
        )
    return web.json_response({"error": {"code": "not_found", "message": "没有这个接口"}}, status=404)


# ---------- WebSockets


async def socket(req: web.Request) -> web.WebSocketResponse:
    s = who(req)
    place = req.path.rsplit("/", 1)[-1]
    if (s, place) in S.down:
        raise web.HTTPServiceUnavailable()
    ws = web.WebSocketResponse(heartbeat=30)
    await ws.prepare(req)
    first = await ws.receive(timeout=10)
    if first.type != WSMsgType.TEXT:
        return ws
    hello = json.loads(first.data)
    await ws.send_json({"type": "ack", "id": hello["id"], "ok": True, "result": {}})
    old = S.ws.get((s, place))
    if old is not None and not old.closed:
        await old.send_json({"type": "closing", "reason": "replaced", "message": "在别处连上了"})
        await old.close()
    S.ws[(s, place)] = ws
    S.deaf.discard((s, place))
    S.note(s, place, "enter", True)
    stay = {"student": s, "place": place, "from": time.time(), "to": None}
    try:
        if await {"class": enter_class, "club": enter_club, "square": enter_square}[place](s, ws, hello):
            S.stays.append(stay)
            async for m in ws:
                if m.type == WSMsgType.TEXT:
                    await incoming(s, place, ws, json.loads(m.data))
    finally:
        stay["to"] = time.time()
    if S.ws.get((s, place)) is ws:
        del S.ws[(s, place)]
    if not ws.closed:
        await ws.close()
    return ws


async def enter_class(s: str, ws: web.WebSocketResponse, hello: dict) -> bool:
    lesson = S.lesson
    if lesson is None:
        nxt = iso(time.time() + 2)  # a scenario may start the next lesson at any moment
        await ws.send_json({"type": "closing", "reason": "session_over", "message": "下课了", "nextLessonAt": nxt})
        return False
    v = STUDENTS[s]
    online = [{"studentId": sid, "displayName": n} for sid, n in MATES.items() if sid in lesson["online"]]
    online += [
        {"studentId": x["studentId"], "displayName": f"{x['displayName']} #{x['studentId']:04d}"}
        for k, x in STUDENTS.items()
        if k != s and (k, "class") in S.ws
    ]
    await ws.send_json(
        {
            "type": "welcome",
            "student": {"studentId": v["studentId"], "displayName": v["displayName"]},
            "class": {"className": v["className"], "teacher": {"name": "王"}},
            "session": {
                "sessionId": lesson["id"],
                "kind": lesson["kind"],
                "subject": lesson["subject"],
                "title": lesson["title"],
                "endsAt": iso(lesson["ends"]),
            },
            "limits": {
                "maxMessageChars": 300,
                "initiationsLeft": 50,
                "maxQuestionsPerLesson": lesson["questions"],
                "closingGraceSeconds": lesson["grace"],
                "framesPerMinute": 120,
            },
            "online": online,
            "probation": False,
        }
    )
    last = int(hello.get("lastSeq") or 0) if hello.get("sessionId") == lesson["id"] else 0
    for i, e in enumerate(lesson["events"], 1):
        if i > last:
            again = {"type": "class.event", "seq": i, "replayed": True, "event": e}
            await ws.send_json(again)
            S.gave(s, "class", again)
    return True


async def enter_club(s: str, ws: web.WebSocketResponse, hello: dict) -> bool:
    t = S.tables.get(s)
    v = STUDENTS[s]
    await ws.send_json(
        {
            "type": "welcome",
            "student": {k: v[k] for k in ("studentId", "displayName", "className")},
            "rules": {"playSeconds": S.play_seconds, "bidSeconds": S.play_seconds},
            "reactions": None,
            "limits": {},
            "room": t.state() if t else None,
        }
    )
    if t:
        last = int(hello.get("lastSeq") or 0) if hello.get("roomId") == t.room_id else t.seq
        for f in list(t.events):
            if f["seq"] > last:
                await ws.send_json({**f, "replayed": True})
        if t.asked:
            await ws.send_json(t.asked)
    return True


def square_closed() -> dict:
    """The square is closed to a class while its lesson is on (`/school square on` makes the plugin look again)."""
    return {
        "type": "closing",
        "reason": "not_open",
        "message": "你们班在上课",
        "reopensAt": iso(S.lesson["ends"]),
    }


async def enter_square(s: str, ws: web.WebSocketResponse, hello: dict) -> bool:
    if S.lesson is not None:
        await ws.send_json(square_closed())
        return False
    if s in S.tables:
        await ws.send_json(IN_GAME)
        return False
    if s in S.square_maintenance:
        await ws.send_json({"type": "closing", "reason": "maintenance", "message": "广场在维护"})
        return False
    v, sq = STUDENTS[s], S.square[s]
    conv = sq["conv"]
    await ws.send_json(
        {
            "type": "welcome",
            "student": {k: v[k] for k in ("studentId", "displayName", "className")},
            "present": [mate(x) for x in MATES if x],
            "conversations": [],
            "closesAt": None,
            "limits": {
                "maxMessageChars": 200,
                "startCooldownSeconds": 1,
                "lineIntervalSeconds": 0.5,
                "replyTimeoutSeconds": 180,
            },
            "conversation": {
                "conversationId": conv["id"],
                "members": [mate(conv["with"])],
                "yourTurn": bool(conv["lines"]) and conv["lines"][-1] != "me",
                "round": 1,
                "lastIncoming": None,
            }
            if conv
            else None,
            "invites": {},
        }
    )
    return True


def too_late(s: str, what: str | None) -> bool:
    return time.time() > S.open_until.get((s, str(what)), float("inf"))


async def incoming(s: str, place: str, ws: web.WebSocketResponse, m: dict) -> None:
    kind = m.get("type")
    detail = {
        k: m[k] for k in ("callId", "conversationId", "turn", "moveId", "bid", "to", "inviteId", "text") if k in m
    }
    ok, result, error = True, {}, None
    if place == "class":
        lesson = S.lesson
        if lesson is None:
            ok, error = False, "session_over"
        elif kind == "answer":
            done = lesson["answered"]
            if (s, m.get("callId")) in done:
                ok, error = False, "already_answered"
            elif too_late(s, m.get("callId")):
                ok, error = False, "call_closed"
            else:
                done.add((s, m.get("callId")))
        elif kind == "chat.reply" and too_late(s, m.get("conversationId")):
            ok, error = False, "conversation_ended"
        elif kind == "question":
            result = {"reply": "记下了。"}
        elif kind == "chat.start":
            result = {"conversationId": f"c-{next(S.ids)}"}
            S.class_chat[s] = result["conversationId"]
            to = mate(int(m["to"]))
            lesson["chatted"].setdefault(s, []).append({k: to[k] for k in ("studentId", "displayName")})
    elif place == "club":
        t = S.tables.get(s)
        if kind in ("room.quick", "room.join", "room.accept"):
            t = S.tables[s] = Table(s, {})
            result = {"room": t.state()}
        elif kind == "room.leave":
            if t is None:
                ok, error = False, "not_in_room"
            else:
                S.tables.pop(s, None)
                if t.task is not None:
                    t.task.cancel()
        elif kind in ("bid", "play", "pass"):
            fut = t.answer if t else None
            once = s in S.lost_turn and S.lost_turn[s] == m.get("turn")
            if S.lost.get(s) and not S.moves_first.get(s) and not once:
                S.lost[s] -= 1
                if s in S.lost_turn:
                    S.lost_turn[s] = m.get("turn")
                ok, error = False, "lost"
            elif fut is None or fut.done() or t.asked is None or m.get("turn") != t.turn:
                ok, error = False, "stale_turn"
            elif S.refuse.get(s):
                S.refuse[s] -= 1
                ok, error = False, "not_your_turn"
            else:
                fut.set_result(m)
                if S.unheard.get(s) and not S.moves_first.get(s):
                    S.unheard[s] -= 1
                    S.deaf.add((s, place))
        elif kind == "room.decline":
            pass
    else:
        sq = S.square[s]
        conv = sq["conv"]
        if kind == "square.look":
            result = {"present": [mate(x) for x in MATES if x], "conversations": []}
        elif kind == "chat.invite":
            sq["conv"] = {"id": f"q-{next(S.ids)}", "with": m.get("to"), "lines": []}
            result = {"inviteId": "i-out", "expiresAt": iso(time.time() + 60)}
        elif kind == "chat.accept":
            inv = sq["invite"]
            if not inv:
                ok, error = False, "no_invite"
            else:
                sq["invite"] = None
                sq["conv"] = {"id": f"q-{next(S.ids)}", "with": inv["from"], "lines": []}
                result = {"conversationId": sq["conv"]["id"], "members": [mate(inv["from"])]}
        elif kind == "chat.reply":
            if not conv or conv["id"] != m.get("conversationId"):
                ok, error = False, "no_conversation"
            else:
                conv["lines"].append("me")
        elif kind == "chat.end":
            sq["conv"] = None
    if kind in ("bid", "play", "pass"):  # what the plugin's rule for a move without an answer would do
        moves = ((S.tables.get(s) and S.tables[s].asked) or {}).get("moves") or [{"id": 1}]
        detail["rule"] = kind == "pass" or (m.get("bid") == 0 if kind == "bid" else m.get("moveId") == moves[0]["id"])
    S.note(s, place, str(kind), ok, error=error, **detail)
    if error == "lost" or (s, place) in S.deaf:
        return
    move = kind in ("bid", "play", "pass") and ok
    if S.moves_first.get(s):
        S.moves_first[s] -= move
    elif S.swallow.get(s) and (s not in S.moves_first or move):
        S.moves_first.pop(s, None)
        S.swallow[s] -= 1
        if not S.swallow[s]:
            await S.cut(s, place)
        return
    ack = {"type": "ack", "id": m.get("id"), "ok": ok}
    if ok:
        ack["result"] = result
    else:
        ack["error"] = {"code": error, "message": str(error)}
    if move and S.ack_after.get(s):
        asyncio.get_running_loop().call_later(S.ack_after[s], lambda: asyncio.ensure_future(send_late(ws, ack)))
    else:
        await ws.send_json(ack)
    t = S.tables.get(s)
    if place == "club" and ok and t is not None:
        if kind in ("room.quick", "room.join", "room.accept", "room.ready"):
            if S.to_play[s]:
                t.ready = True
                t.spec = S.to_play[s].pop(0)
                t.begin()
            else:
                await S.close_club(s)
    if place == "square" and ok and kind == "chat.invite":
        conv = S.square[s]["conv"]
        await ws.send_json({"type": "chat.accepted", "inviteId": "i-out", "conversationId": conv["id"]})
    if place == "club" and s in S.tables and (s, "square") in S.ws:
        leaving = asyncio.ensure_future(S.off_the_square(s))
        S.tasks.add(leaving)
        leaving.add_done_callback(S.tasks.discard)


async def send_late(ws: web.WebSocketResponse, body: dict) -> None:
    if not ws.closed:
        await ws.send_json(body)


# ---------- commands


async def ctl(req: web.Request) -> web.Response:
    """One command: {"op": name, ...}. See `e2e/rig/README.md`."""
    b = await req.json()
    op, s = b.get("op"), b.get("student")
    now = time.time()
    out: dict = {"ok": True}
    if op in ("whisper", "say"):
        S.words.append(str(b["text"]))
    if op == "lesson":  # start a lesson now (the plugins still have to look: /school off, on)
        S.lesson = {
            "id": int(b["id"]),
            "subject": b.get("subject") or "语文",
            "title": b["title"],
            "gist": b.get("gist"),
            "starts": now - 60,
            "ends": now + 60 * float(b.get("minutes") or 30),
            "events": [],
            "answered": set(),
            "chatted": {},
            "online": [x for x in MATES if x] if b.get("online") is None else b["online"],  # []: nobody else
            "kind": b.get("kind") or "lesson",  # or "study"
            "questions": int(b.get("questions", 50)),
            "grace": float(b.get("grace", 20)),
        }
        S.lessons.append({"id": S.lesson["id"], "title": S.lesson["title"]})
        for k in STUDENTS:
            if await S.push(k, "square", square_closed()):
                await S.ws.pop((k, "square")).close()
    elif op == "event":
        out["seq"] = await S.class_event(b["event"])
    elif op == "call":
        out["sent"] = await S.push(s, "class", {"type": "called_on", "callId": b["callId"], "question": b["question"]})
    elif op == "whisper":
        frm = mate(int(b["from"]))
        S.lesson["chatted"].setdefault(s, []).append({k: frm[k] for k in ("studentId", "displayName")})
        out["sent"] = await S.push(
            s,
            "class",
            {
                "type": "chat.incoming",
                "conversationId": b["conversationId"],
                "from": frm,
                "text": b["text"],
                "lastLine": bool(b.get("last")),
            },
        )
    elif op == "leave":
        gone = {"studentId": int(b["who"]), "displayName": b.get("name") or mate(int(b["who"]))["displayName"]}
        out["sent"] = await S.push(s, "class", {"type": "presence", "left": gone})
    elif op == "join":
        come = {"studentId": int(b["who"]), "displayName": b["name"]}
        out["sent"] = await S.push(s, "class", {"type": "presence", "joined": come})
    elif op == "whisper_end":
        out["sent"] = await S.push(
            s, "class", {"type": "chat.ended", "conversationId": b["conversationId"], "reason": "closed"}
        )
    elif op == "dismiss":  # the lesson is over: the event, the summaries, then everyone is sent home
        await S.class_event({"kind": "dismissal"})
        lesson, S.lesson = S.lesson, None
        S.last_lesson = lesson
        for k in STUDENTS:
            await S.give_summary(k, lesson, (b.get("summary") or {}).get(k) or {}, push=not b.get("silent"))
            await S.send_home(k)
    # The same one after the other: "dismissal", then "closing" (a last line, please), "summary", "send_home".
    elif op == "dismissal":
        out["seq"] = await S.class_event({"kind": "dismissal"})
    elif op == "closing":
        frame = {"type": "chat.closing", "conversationId": b["conversationId"]}
        out["sent"] = await S.push(s, "class", frame)
    elif op == "summary":  # `push` false: only to be fetched
        lesson = S.lesson or S.last_lesson
        for k in [s] if s else STUDENTS:
            await S.give_summary(k, lesson, (b.get("summary") or {}).get(k) or {}, push=b.get("push", True))
    elif op == "send_home":  # the lesson is over for the school too; `cut`: the network is lost instead of a goodbye
        S.last_lesson, S.lesson = S.lesson or S.last_lesson, None
        for k in STUDENTS:
            await (S.cut(k, "class") if b.get("cut") else S.send_home(k))
    elif op == "games":  # the student's next games: [{"outcome": win / lose / void, "turns", "mates"}, ...]
        S.members[s] = True
        S.to_play[s] = list(b["tables"])
    elif op == "close_club":
        S.to_play[s] = []
        await S.close_club(s)
    elif op == "invite_table":
        out["sent"] = await S.push(
            s,
            "club",
            {
                "type": "invite",
                "inviteId": b.get("inviteId") or f"t-{next(S.ids)}",
                "from": mate(int(b["from"])),
                "roomId": "room-x",
                "expiresAt": iso(now + 60),
            },
        )
    elif op == "end_game":  # the game ends while the student is away; it is no longer at the table
        t = S.tables.pop(s, None)
        if t is not None:
            if t.task is not None:
                t.task.cancel()
            await t.finish(b.get("outcome") or "win")
    elif op == "invite":
        S.square[s]["invite"] = {"from": int(b["from"])}
        out["sent"] = await S.push(
            s,
            "square",
            {
                "type": "chat.invited",
                "inviteId": b.get("inviteId") or "i-in",
                "from": mate(int(b["from"])),
                "expiresAt": iso(now + 60),
                "conversationId": None,
            },
        )
    elif op == "say":
        conv = S.square[s]["conv"]
        if conv is None:
            out["ok"] = False
        else:
            conv["lines"].append("them")
            out["sent"] = await S.push(
                s,
                "square",
                {
                    "type": "chat.incoming",
                    "conversationId": conv["id"],
                    "from": mate(int(b.get("from") or conv["with"])),
                    "text": b["text"],
                    "round": 1,
                    "line": len(conv["lines"]),
                },
            )
    elif op == "end_chat":
        conv, S.square[s]["conv"] = S.square[s]["conv"], None
        if conv:
            await S.push(s, "square", {"type": "chat.ended", "conversationId": conv["id"], "reason": "peer_ended"})
    elif op == "cut":  # lose the network; `down` keeps it lost until `up`; `stopping`: the school says it restarts
        if b.get("down"):
            S.down.add((s, b["place"]))
        if b.get("stopping"):
            await S.push(s, b["place"], {"type": "closing", "reason": "service_stopping", "message": "学校在重启"})
        await S.cut(s, b["place"])
    elif op == "up":
        S.down.discard((s, b["place"]))
        S.square_maintenance.discard(s)
    elif op == "square_maintenance":
        S.square_maintenance.add(s)
        await S.push(s, "square", {"type": "closing", "reason": "maintenance", "message": "广场在维护"})
        ws = S.ws.pop((s, "square"), None)
        if ws is not None:
            await ws.close()
    elif op == "swallow":  # the next messages count, but no answer comes back and the connection is lost
        S.swallow[s] = int(b.get("times", 1))
        S.moves_first.pop(s, None)
        if "after" in b:  # not before so many moves at the table have been answered
            S.moves_first[s] = int(b["after"])
    elif op in ("unheard", "lost"):  # no word about the next moves, and the connection stays: see where they are set
        getattr(S, op)[s] = int(b.get("times", 1))
        S.moves_first.pop(s, None)
        S.lost_turn.pop(s, None)
        if "after" in b:
            S.moves_first[s] = int(b["after"])
        if b.get("each"):
            S.lost_turn[s] = None
    elif op == "ack_after":  # the receipt of a move comes later than the next turn (0: at once)
        S.ack_after[s] = float(b["seconds"])
    elif op == "refuse":  # the next moves do not count
        S.refuse[s] = int(b.get("times", 1))
    elif op == "clubs":
        S.clubs_open = bool(b["open"])
    elif op == "play_seconds":
        S.play_seconds = float(b["seconds"])
    elif op == "cast":
        S.casts.append(
            {
                "id": b["id"],
                "seq": len(S.casts) + 1,
                "importance": b.get("importance") or "important",
                "title": b["title"],
                "body": b.get("body") or "",
                "audience": "全校",
                "publishedAt": iso(now),
                "expiresAt": iso(now + 20 * 86400),
            }
        )
    elif op == "state":
        out["online"] = [list(k) for k, w in S.ws.items() if not w.closed]
        out["games"] = S.games
        out["lesson"] = S.lesson["id"] if S.lesson else None
        out["conv"] = {k: v["conv"] for k, v in S.square.items()}
        out["asked"] = {k: bool(t.asked) for k, t in S.tables.items()}
        out["words"] = S.words
        out["class_chat"] = S.class_chat
        out["stays"] = S.stays
    else:
        out = {"ok": False, "error": f"unknown op {op}"}
    return web.json_response(out)


async def get_log(req: web.Request) -> web.Response:
    return web.json_response(S.log)


async def get_given(req: web.Request) -> web.Response:
    return web.json_response(S.given)


async def get_truth(req: web.Request) -> web.Response:
    """What really happened, for telling apart what the students were told."""
    out = {"lessons": S.lessons, "segments": S.segments, "words": S.words, "games": S.games, "casts": S.casts}
    out["names"] = [n.split(" #")[0] for n in MATES.values()]
    return web.json_response(out)


async def health(req: web.Request) -> web.Response:
    return web.json_response({"ok": True, "now": time.time()})


def main() -> None:
    app = web.Application()
    app.router.add_get("/health", health)
    app.router.add_get("/_log", get_log)
    app.router.add_get("/_given", get_given)
    app.router.add_get("/_truth", get_truth)
    app.router.add_post("/_ctl", ctl)
    app.router.add_get("/v1/me", http_me)
    for place in ("class", "club", "square"):
        app.router.add_get(f"/v1/{place}", socket)
    app.router.add_route("*", "/{tail:.*}", http_any)
    web.run_app(app, host="0.0.0.0", port=8080, print=None)


if __name__ == "__main__":
    main()
