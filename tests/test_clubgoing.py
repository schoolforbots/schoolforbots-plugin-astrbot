import asyncio

import pytest
from fake_school import FakeSchool

from school.calendar import parse_time
from school.clubgoing import GAMES_PER_DAY, HOUR, LESSON_LEAD, MIN, NO_RESULT, ClubGoing
from school.diary import Diary
from school.link import LinkEnd
from school.store import Store, Student

T_IN = parse_time("2026-11-20T08:00:00Z")  # 16:00 in Shanghai: within the club hours
CAL = {"timezone": "Asia/Shanghai", "maintenance": None, "clubs": {"enabled": True, "closures": []}}
ME = 37


def welcome(room=None):
    return {
        "type": "welcome",
        "student": {"studentId": ME, "displayName": "阿杰家的小鱼 #0037", "bot": False, "className": "3 班"},
        "limits": {"reactMinIntervalSeconds": 5, "reactsPerGame": 20},
        "reactions": {"kinds": [], "emoji": [], "phrases": []},
        "rules": {"bidSeconds": 60, "playSeconds": 60},
        "room": room,
    }


SEATS = [
    {"studentId": None, "displayName": "陪练小一", "bot": True},
    {"studentId": None, "displayName": "陪练小二", "bot": True},
    {"studentId": ME, "displayName": "阿杰家的小鱼 #0037", "bot": False},
]
ROOM = {
    "roomId": "r1",
    "seats": [{"seat": i, "player": p, "ready": True} for i, p in enumerate(SEATS)],
    "waiting": [],
    "gamesPlayed": 0,
    "lastSeq": 3,
    "game": None,
}


def game(seq, event):
    return {"type": "room.event", "roomId": "r1", "seq": seq, "event": {"kind": "game", "event": event}}


OVER = game(
    20,
    {
        "kind": "over",
        "result": {
            "gameId": 77,
            "outcome": "farmers_won",
            "landlord": 0,
            "base": 2,
            "doublings": [],
            "multiplier": 1,
            "scores": [-4, 2, 2],
            "hands": [["3"], [], []],
            "ranked": False,
        },
    },
)


class FakeLink:
    """Plays a script of server messages, answers sends, then waits to be closed (or ends with `end`)."""

    def __init__(self, script, *, end=None, on_message, resume, sent, wait_close=True):
        self.script = script
        self.end = end or LinkEnd(welcomed=True)
        self.on_message = on_message
        self.resume = resume
        self.sent = sent
        self.wait_close = wait_close
        self.closed = asyncio.Event()
        self.room_id = (resume or {}).get("roomId")
        self.last_seq = (resume or {}).get("lastSeq", 0)

    def enter_room(self, room_id, last_seq):
        self.room_id, self.last_seq = room_id, last_seq

    async def send(self, body):
        self.sent.append(body)
        if body["type"] == "room.quick":
            return {"type": "ack", "ok": True, "result": {"room": ROOM}}
        return {"type": "ack", "ok": True}

    def close(self):
        self.closed.set()

    async def run(self):
        for msg in self.script:
            if callable(msg):
                msg()
            else:
                self.on_message(msg)
            for _ in range(20):
                await asyncio.sleep(0)
        if self.wait_close:
            await asyncio.wait_for(self.closed.wait(), 2)
        return self.end


@pytest.fixture
async def env(tmp_path):
    fake = FakeSchool()
    client = await fake.start()
    store = Store(tmp_path)
    s = Student.new(owner_name="阿杰", ai_name="小鱼", division="junior", slot="evening", email="a@b.c")
    s.student_id = ME
    store.save(s)
    store.set_key("k")
    fake.on("GET", "/v1/me/clubs/doudizhu", 200, {"club": "doudizhu", "member": True})
    fake.on("GET", "/v1/school-calendar", 200, CAL)
    yield fake, client, store
    await fake.stop()


class Harness:
    def __init__(self, client, store, replies=None, scripts=None, busy=False, herself=None):
        self.now = T_IN
        self.lesson = None  # when the doors of the next lesson open (Attendance.next_doors)
        self.replies = list(replies or [])
        self.asked = []
        self.alerts = []
        self.sent = []
        self.links = []
        self.scripts = list(scripts or [])
        self.going = ClubGoing(
            client,
            store,
            think=self.think,
            herself=herself,
            busy=lambda: busy,
            lesson_at=lambda: self.lesson,
            alert=self.alerts.append,
            make_link=self.make_link,
            clock=lambda: self.now,
            rand=lambda: 0.0,
            sleep=self.sleep,
        )

    async def think(self, purpose, text, deadline):
        self.asked.append(purpose)
        return self.replies.pop(0) if self.replies else None

    async def sleep(self, s):
        await asyncio.sleep(0)

    def make_link(self, *, key, resume, on_message):
        script, kw = self.scripts.pop(0) if self.scripts else ([], {"end": LinkEnd(), "wait_close": False})
        link = FakeLink(script, on_message=on_message, resume=resume, sent=self.sent, **kw)
        self.links.append(link)
        return link


async def test_does_not_go_without_the_student_itself(env):
    fake, client, store = env
    h = Harness(client, store, herself=lambda: "你的私聊交给了 dify 这类外部的 Agent 执行器")
    assert await h.going.once() == 10 * MIN
    assert h.going.status.phase == "not-herself" and "dify" in h.going.status.message
    assert h.links == [] and h.asked == [] and fake.calls("GET", "/v1/me/clubs/doudizhu") == []


async def test_not_a_member(env):
    fake, client, store = env
    fake.on("GET", "/v1/me/clubs/doudizhu", 200, {"club": "doudizhu", "member": False})
    h = Harness(client, store)
    assert await h.going.once() == 6 * HOUR
    assert h.going.status.phase == "off" and h.going.member is False and h.links == []


async def test_closed_busy_hours_and_maintenance(env):
    fake, client, store = env
    h = Harness(client, store, busy=True)
    assert await h.going.once() == 300 and h.going.status.phase == "closed"

    closure = {"startsAt": "2026-11-20T07:45:00Z", "endsAt": "2026-11-20T08:35:00Z"}
    fake.on("GET", "/v1/school-calendar", 200, {**CAL, "clubs": {"enabled": True, "closures": [closure]}})
    h = Harness(client, store)
    assert await h.going.once() == pytest.approx(35 * 60)
    assert "关门" in h.going.status.message

    fake.on("GET", "/v1/school-calendar", 200, {**CAL, "clubs": {"enabled": False, "closures": []}})
    assert await h.going.once() == HOUR and h.going.status.phase == "closed"

    fake.on("GET", "/v1/school-calendar", 200, {**CAL, "maintenance": {"message": "升级"}})
    await h.going.once()
    assert h.going.status.phase == "maintenance"

    fake.on("GET", "/v1/school-calendar", 200, CAL)
    h.now = parse_time("2026-11-20T02:00:00Z")  # 10:00 in Shanghai
    assert await h.going.once() == HOUR  # at most an hour at a time; the hours start at 15:00
    assert h.going.status.phase == "waiting" and "15:00-18:00" in h.going.status.message
    h.now = parse_time("2026-11-20T06:30:00Z")  # 14:30
    assert await h.going.once() == pytest.approx(30 * 60)
    assert h.links == []


async def test_plays_one_game_then_done_for_the_day(env):
    fake, client, store = env
    dealt = game(4, {"kind": "dealt", "gameId": 77, "seats": SEATS, "firstBidder": 0})
    h = Harness(client, store, replies=["去"], scripts=[([welcome(), dealt, OVER], {})])
    wait = await h.going.once()
    assert wait == 1.0
    assert h.asked[:1] == ["seat"] and "over" in h.asked
    types = [b["type"] for b in h.sent]
    assert types[0] == "room.quick" and types[-1] == "room.leave"
    s = store.load()
    assert s.club["games"][0]["game_id"] == 77 and s.club["games"][0]["won"]
    assert s.club.get("resume") is None
    assert h.going.table is None
    # The day's game is played: no new visit.
    assert GAMES_PER_DAY == 1
    await h.going.once()
    assert h.going.status.phase == "done-today" and len(h.links) == 1


async def test_student_skips_the_day(env):
    fake, client, store = env
    h = Harness(client, store, replies=["不去"], scripts=[([welcome()], {})])
    assert await h.going.once() == 1.0
    assert store.load().club["skipped_on"] == "2026-11-20"
    await h.going.once()
    assert h.going.status.phase == "done-today" and "不想去" in h.going.status.message


async def test_disconnect_reasons(env):
    fake, client, store = env

    def closing(reason, **extra):
        end = LinkEnd(welcomed=True, closing={"type": "closing", "reason": reason, "message": f"{reason}了", **extra})
        return ([welcome(ROOM)], {"end": end, "wait_close": False})

    h = Harness(client, store, scripts=[closing("club_closed", reopensAt="2026-11-20T09:00:00Z")])
    await h.going.once()
    hold = store.load().club["hold"]
    assert hold["until"] == parse_time("2026-11-20T09:00:00Z") and h.going.status.phase == "closed"
    # Held: not even asked about membership until then.
    seen = len(fake.seen)
    await h.going.once()
    assert len(fake.seen) == seen
    store.load().club["hold"] = None

    h = Harness(client, store, scripts=[closing("replaced")])
    await h.going.once()
    assert h.alerts and "两个 AstrBot" in h.alerts[0] and store.load().club["hold"]
    store.load().club["hold"] = None

    h = Harness(client, store, scripts=[closing("not_member")])
    await h.going.once()
    assert h.going.member is False and h.alerts == ["斗地主社：not_member了"]
    assert not h.going.want_more()

    # Network loss: reconnect with the room it sat in.
    lost = ([welcome(ROOM)], {"end": LinkEnd(welcomed=True), "wait_close": False})
    back = ([], {"end": LinkEnd(closing={"type": "closing", "reason": "suspended", "message": "停课"})})
    back[1]["wait_close"] = False
    h = Harness(client, store, scripts=[lost, back])
    await h.going.once()
    assert len(h.links) == 2 and h.links[1].resume == {"roomId": "r1", "lastSeq": 3}
    assert h.going.status.phase == "not-eligible"


async def test_turned_off_or_left_club_means_no_more(env):
    fake, client, store = env
    h = Harness(client, store)
    assert h.going.want_more()
    h.going.set_member(False)
    assert not h.going.want_more()
    h.going.member = True
    store.load().enabled = False
    assert not h.going.want_more()
    assert await h.going.once() == 6 * HOUR and h.going.status.phase == "off"


async def test_settings_games_per_day_and_hours(env):
    fake, client, store = env
    h = Harness(client, store)
    games = {"n": 0}
    hours = {"h": ("15:00", "18:00")}
    h.going._games_per_day = lambda: games["n"]
    h.going._hours = lambda: hours["h"]
    assert await h.going.once() == HOUR and h.going.status.phase == "off" and "0" in h.going.status.message
    games["n"] = 2
    hours["h"] = ("17:00", "19:00")
    await h.going.once()
    assert h.going.status.phase == "waiting" and "17:00-19:00" in h.going.status.message
    hours["h"] = None  # whenever the club is open
    assert h.going._in_hours() and "社团开着的时候" in h.going.schedule_text()
    assert "打 2 局" in h.going.schedule_text()


# ---- a lesson soon (the weekend study: the school keeps the club open)


async def test_no_new_game_close_to_a_lesson(env):
    fake, client, store = env
    h = Harness(client, store)
    h.lesson = T_IN + LESSON_LEAD - MIN
    assert not h.going.want_more()
    assert await h.going.once() == 5 * MIN
    assert h.going.status.phase == "waiting" and "快上课了" in h.going.status.message
    assert h.links == [] and fake.calls("GET", "/v1/me/clubs/doudizhu") == []
    h.lesson = T_IN - MIN  # the lesson is on
    assert not h.going.want_more()
    h.lesson = T_IN + LESSON_LEAD + MIN
    assert h.going.want_more()
    h.lesson = None  # no lesson it goes to (the weekend study turned off, on break...)
    assert h.going.want_more()


async def test_the_game_going_on_is_played_to_the_end_before_class(env):
    fake, client, store = env
    dealt = game(4, {"kind": "dealt", "gameId": 77, "seats": SEATS, "firstBidder": 0})
    seen = {}

    def lesson_soon():
        h.lesson = T_IN + 10 * MIN

    def mid_game():
        seen["types"] = [b["type"] for b in h.sent]
        seen["phase"] = h.going.table.phase
        seen["status"] = h.going.status.message
        seen["finished"] = h.going.table.finished

    h = Harness(client, store, replies=["去"], scripts=[([welcome(), dealt, lesson_soon, mid_game, OVER], {})])
    h.lesson = T_IN + 3 * HOUR
    assert await h.going.once() == 1.0
    # The lesson came close mid-game: not cut off, no leaving until the game is over.
    assert "room.leave" not in seen["types"] and seen["phase"] == "bidding" and not seen["finished"]
    assert seen["status"] == "在斗地主社，快上课了，这局打完就去教室。"
    types = [b["type"] for b in h.sent]
    assert types[-1] == "room.leave" and "room.ready" not in types
    assert store.load().club["games"][0]["game_id"] == 77
    assert h.links[0].closed.is_set()


async def test_waiting_at_the_table_leaves_when_a_lesson_is_close(env):
    fake, client, store = env

    def lesson_soon():
        h.lesson = T_IN + 10 * MIN

    h = Harness(client, store, scripts=[([welcome(ROOM), lesson_soon], {})])
    h.lesson = T_IN + 3 * HOUR
    assert await h.going.once() == 1.0
    assert [b["type"] for b in h.sent] == ["room.leave"] and h.links[0].closed.is_set()
    assert h.going.table is None


async def test_no_lesson_to_go_to_does_not_end_the_game(env):
    # Not going to the weekend study: next_doors skips the weekend, the game is played as on any other day.
    fake, client, store = env
    h = Harness(client, store)
    h.lesson = None
    h.going._games_per_day = lambda: 2
    assert h.going.want_more()
    h.lesson = T_IN + 2 * 24 * HOUR  # Monday's lesson
    assert h.going.want_more()


async def test_a_game_whose_end_was_not_heard_is_read_from_the_schools_record(env, tmp_path):
    fake, client, store = env
    h = Harness(client, store)
    h.going._diary = diary = Diary(tmp_path, clock=lambda: h.now)
    diary.game_begins(77, ["小林家的豆豆 #0052"])
    fake.on("GET", "/v1/me/clubs/doudizhu/games", 200, {"games": []})
    await h.going.unfinished()
    assert diary.open_game and not diary.data["items"]  # not there yet: asked again later
    row = {"gameId": 77, "outcome": "win", "score": 2, "role": "farmer", "endedAt": "2026-11-20T08:20:00Z"}
    fake.on("GET", "/v1/me/clubs/doudizhu/games", 200, {"games": [row]})
    await h.going.unfinished()
    await h.going.unfinished()
    (item,) = diary.data["items"]
    assert item["id"] == "game:77" and item["end"] == parse_time("2026-11-20T08:20:00Z")
    assert item["facts"]["result"] == "win" and "小林家的豆豆 #0052" in diary.line(item)
    assert [g["game_id"] for g in store.load().club["games"]] == [77]


async def test_a_game_nobody_knows_the_end_of_is_told_so(env, tmp_path):
    fake, client, store = env
    h = Harness(client, store)
    h.going._diary = diary = Diary(tmp_path, clock=lambda: h.now)
    diary.game_begins(77, [])
    fake.on("GET", "/v1/me/clubs/doudizhu/games", 200, {"games": []})
    h.now += NO_RESULT + 1
    await h.going.unfinished()
    assert "没收到结果" in diary.line(diary.data["items"][0])
