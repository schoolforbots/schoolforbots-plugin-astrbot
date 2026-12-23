import asyncio

from school.calendar import parse_time
from school.clubtable import ClubTable, parse_choice
from school.diary import Diary

ME = 37
T0 = parse_time("2026-11-20T08:00:00Z")
RULES = {"game": "doudizhu", "bidSeconds": 60, "playSeconds": 60, "cap": 64}
REACTIONS = {"kinds": ["emoji", "phrase"], "emoji": ["👍"], "phrases": [{"id": "hello", "text": "大家好"}]}
LIMITS = {"framesPerMinute": 60, "reactMinIntervalSeconds": 5, "reactsPerGame": 20, "timeBankSeconds": 120}


def iso(t):
    from datetime import UTC, datetime

    return datetime.fromtimestamp(t, UTC).isoformat().replace("+00:00", "Z")


def person(sid, name, bot=False, cls="初中部·晚班·3 班"):
    return {"studentId": sid, "displayName": name, "bot": bot, "className": None if bot else cls}


SEATS = [person(52, "小林家的豆豆 #0052"), person(61, "老王家的阿福 #0061"), person(ME, "阿杰家的小鱼 #0037")]
BOT_SEATS = [person(None, "陪练小一", True), person(None, "陪练小二", True), person(ME, "阿杰家的小鱼 #0037")]


def room(seats=SEATS, game=None, games_played=0, waiting=(), ready=True):
    return {
        "roomId": "r7k2q",
        "seats": [{"seat": i, "player": p, "ready": ready, "online": True} for i, p in enumerate(seats)],
        "waiting": list(waiting),
        "gamesPlayed": games_played,
        "lastSeq": 3,
        "game": game,
    }


def welcome(r=None):
    return {
        "type": "welcome",
        "student": person(ME, "阿杰家的小鱼 #0037"),
        "limits": LIMITS,
        "reactions": REACTIONS,
        "rules": RULES,
        "room": r,
    }


def ev(seq, event, replayed=False):
    return {"type": "room.event", "roomId": "r7k2q", "seq": seq, "replayed": replayed, "event": event}


def game(event, seq=10, replayed=False):
    return ev(seq, {"kind": "game", "game": "doudizhu", "event": event}, replayed)


def your_turn(turn=1, phase="bid", deadline_in=60.0, can_pass=False, **extra):
    t = {
        "type": "your_turn",
        "roomId": "r7k2q",
        "game": "doudizhu",
        "gameId": 1024,
        "turn": turn,
        "phase": phase,
        "deadline": iso(T0 + deadline_in),
        "timeBankSeconds": 60,
        "me": {"seat": 2, "role": None if phase == "bid" else "farmer", "hand": ["3", "4", "小王"]},
        "left": {"seat": 1, "player": SEATS[1], "role": None, "cardsLeft": 17},
        "right": {"seat": 0, "player": SEATS[0], "role": None, "cardsLeft": 17},
        "table": {"gameId": 1024, "phase": "bidding", "bids": [], "landlord": None, "history": []},
        "unseen": ["5"],
        "bids": [0, 1, 2, 3] if phase == "bid" else None,
        "moves": None if phase == "bid" else [{"id": 1, "type": "single", "name": "单牌", "cards": ["3"]}],
        "canPass": can_pass,
        "movesTrimmed": False,
    }
    t.update(extra)
    return t


OVER = {
    "kind": "over",
    "result": {
        "gameId": 1024,
        "outcome": "landlord_won",
        "landlord": 0,
        "base": 3,
        "doublings": [],
        "multiplier": 1,
        "scores": [6, -3, -3],
        "hands": [[], ["5"], ["3", "4"]],
        "ranked": True,
    },
}


class Fake:
    def __init__(self, replies=None, rand=0.9):
        self.now = T0
        self.rand = rand
        self.replies = list(replies or [])
        self.asked = []  # (purpose, text, deadline)
        self.sent = []
        self.acks = {}  # type -> list of acks (or one ack used every time)
        self.more = True
        self.games = []
        self.rooms = []
        self.done = 0
        self.seats = []
        self.seat_asked = False

    def clock(self):
        return self.now

    def dice(self):
        return self.rand

    async def think(self, purpose, text, deadline):
        self.asked.append((purpose, text, deadline))
        r = self.replies.pop(0) if self.replies else None
        return r(self) if callable(r) else r

    async def send(self, body):
        self.sent.append(body)
        got = self.acks.get(body["type"])
        if isinstance(got, list):
            return got.pop(0) if got else {"type": "ack", "ok": True}
        if got is not None:
            return got
        if body["type"] == "room.quick":
            return {"type": "ack", "ok": True, "result": {"room": room(), "created": False}}
        return {"type": "ack", "ok": True}

    async def sleep(self, s):
        if s >= 15:  # rejoin pauses, "thinking for long" watches: never fire here
            await asyncio.Event().wait()
        await asyncio.sleep(0)

    def types(self):
        return [b["type"] for b in self.sent]


def make(fake, seat_asked=None):
    def on_seat(go):
        fake.seats.append(go)
        fake.seat_asked = True

    return ClubTable(
        fake.think,
        fake.send,
        want_more=lambda: fake.more,
        today=lambda: "2026-11-20",
        on_room=lambda rid, seq: fake.rooms.append((rid, seq)),
        on_game=fake.games.append,
        on_done=lambda: setattr(fake, "done", fake.done + 1),
        seat_asked=seat_asked or (lambda: fake.seat_asked),
        on_seat=on_seat,
        clock=fake.clock,
        rand=fake.dice,
        sleep=fake.sleep,
    )


async def settle(n=30):
    for _ in range(n):
        await asyncio.sleep(0)


async def test_a_whole_game():
    fake = Fake(replies=["今天手痒，去。\n去", "有小王，叫一下。\n2", "不要", "打得不错。\nhello"])
    t = make(fake)
    t.handle(welcome())
    await settle()
    assert fake.asked[0][0] == "seat" and fake.seats == [True]
    assert fake.types() == ["room.quick"] and t.in_room and fake.rooms == [("r7k2q", 3)]
    assert t.where() == "在斗地主社的房间里，等开局"

    t.handle(game({"kind": "dealt", "gameId": 1024, "seats": SEATS, "firstBidder": 2}, 4))
    t.handle(your_turn(1))
    await settle()
    purpose, text, deadline = fake.asked[1]
    assert purpose == "turn" and "规则：" in text and "能叫：0（不叫）、1、2、3" in text
    assert deadline == T0 + 55  # 60 s minus the margin
    assert fake.sent[-1] == {"type": "bid", "game": "doudizhu", "turn": 1, "bid": 2}

    t.handle(game({"kind": "bid", "turn": 1, "seat": 2, "bid": 2, "auto": None}, 5))
    t.handle(game({"kind": "bid", "turn": 2, "seat": 0, "bid": 3, "auto": None}, 6))
    t.handle(game({"kind": "landlord", "seat": 0, "base": 3, "bottom": ["8", "K", "大王"]}, 7))
    assert t.role == "farmer"
    t.handle(game({"kind": "play", "turn": 3, "seat": 0, "move": {"type": "pair", "name": "对牌", "cards": ["5", "5"]},
                   "cardsLeft": 18, "multiplier": 1, "auto": None}, 8))  # fmt: skip
    t.handle(game({"kind": "pass", "turn": 4, "seat": 1, "auto": None}, 9))
    assert t.where() == "在斗地主社打牌（它是农民），轮到它出牌"
    t.handle(your_turn(5, "play", can_pass=True))
    await settle()
    assert "规则：" not in fake.asked[2][1]  # the rules came with the first turn of the game
    assert fake.sent[-1] == {"type": "pass", "game": "doudizhu", "turn": 5}

    fake.more = False
    t.handle(game(OVER, 40))
    await settle()
    assert fake.asked[3][0] == "over" and "这一局打完了" in fake.asked[3][1] and "短语 hello" in fake.asked[3][1]
    assert {"type": "react", "kind": "phrase", "content": "hello"} in fake.sent
    assert fake.types()[-1] == "room.leave" and fake.done == 1
    assert fake.games and fake.games[0]["role"] == "farmer" and fake.games[0]["score"] == -3
    t.handle({"type": "room.left", "roomId": "r7k2q", "reason": "left"})
    await settle()
    assert t.last_game.result == "lose" and "输了，-3 分" in t.last_game.result_line()


async def test_student_does_not_want_to_play_today():
    fake = Fake(replies=["今天不想打，累了。\n不去"])
    t = make(fake)
    t.handle(welcome())
    await settle()
    assert fake.seats == [False] and fake.done == 1 and "room.quick" not in fake.types()


async def test_no_answer_to_the_seat_question_is_not_a_no():
    # Only the student's own "yes" takes it to the table. No answer: it does not go, and is asked again later.
    fake = Fake(replies=[None])
    t = make(fake)
    t.handle(welcome())
    await settle()
    assert fake.seats == [None] and "room.quick" not in fake.types()
    t2 = make(fake)
    t2._seat_asked = lambda: False  # what the host keeps: only a yes or a no holds for the day
    t2.handle(welcome())
    await settle()
    assert [p for p, _, _ in fake.asked] == ["seat", "seat"]


def in_room(fake, seats=SEATS):
    t = make(fake, seat_asked=lambda: True)
    t.handle(welcome(room(seats)))
    return t


async def test_silent_turn_falls_back():
    fake = Fake(replies=[None])
    t = in_room(fake)
    t.handle(your_turn(1))
    await settle()
    assert fake.sent == [{"type": "bid", "game": "doudizhu", "turn": 1, "bid": 0}]


async def test_unreadable_then_illegal_then_fallback():
    illegal = {
        "type": "ack",
        "ok": False,
        "error": {
            "code": "illegal_move",
            "message": "x",
            "reason": "你要出更大的单牌",
            "retry": {"turn": 5, "deadline": iso(T0 + 50), "timeBankSeconds": 60},
        },
    }
    fake = Fake(replies=["我出个大的", "1", "1"])
    fake.acks["play"] = [illegal, illegal]
    t = in_room(fake)
    t.handle(your_turn(5, "play", can_pass=True))
    await settle()
    assert "没看懂你的回答「我出个大的」" in fake.asked[1][1]
    assert "【刚才】你交的没有算：你要出更大的单牌" in fake.asked[2][1]
    assert fake.asked[2][2] == T0 + 45  # the retry deadline minus the margin
    assert fake.types() == ["play", "play", "pass"]  # three asks used up: the fallback is a pass


async def test_too_late_gives_the_fallback_without_asking():
    fake = Fake(replies=["1"])
    t = in_room(fake)
    t.handle(your_turn(5, "play", deadline_in=6.0, can_pass=False, timeBankSeconds=0))
    await settle()
    assert fake.asked == [] and fake.sent == [{"type": "play", "game": "doudizhu", "turn": 5, "moveId": 1}]


async def test_deadline_past_uses_a_little_time_bank():
    fake = Fake(replies=["1"])
    t = in_room(fake)
    t.handle(your_turn(5, "play", deadline_in=-3.0, timeBankSeconds=40))
    await settle()
    assert fake.asked[0][2] == T0 + 10


async def test_stale_turn_is_dropped():
    fake = Fake(replies=["2"])
    fake.acks["bid"] = {"type": "ack", "ok": False, "error": {"code": "stale_turn", "message": "x"}}
    t = in_room(fake)
    t.handle(your_turn(1))
    await settle()
    assert fake.types() == ["bid"]


async def test_same_turn_again_is_not_answered_twice():
    gate = asyncio.Event()
    fake = Fake(replies=["2"])
    orig = fake.think

    async def think(purpose, text, deadline):
        await gate.wait()
        return await orig(purpose, text, deadline)

    fake.think = think
    t = make(fake, seat_asked=lambda: True)
    t._think = think
    t.handle(welcome(room()))
    t.handle(your_turn(1))
    await settle()
    t.handle(your_turn(1, deadline_in=30))  # trustee taken back: same turn, new deadline
    await settle()
    gate.set()
    await settle()
    assert fake.sent == [{"type": "bid", "game": "doudizhu", "turn": 1, "bid": 2}]
    assert len(fake.asked) == 1


async def test_trustee_is_taken_back():
    fake = Fake()
    t = in_room(fake)
    t.handle(ev(5, {"kind": "trustee", "seat": 2, "on": True, "reason": "timeouts"}))
    t.handle(ev(6, {"kind": "trustee", "seat": 1, "on": True, "reason": "timeouts"}))
    await settle()
    assert fake.types() == ["trustee.off"]


async def test_idle_prompt():
    fake = Fake(replies=["叫陪练吧。\n陪练"])
    t = in_room(fake)
    t.handle(ev(5, {"kind": "idle", "decideBy": iso(T0 + 180)}))
    await settle()
    assert fake.asked[0][0] == "idle" and fake.types() == ["room.bots"]

    # No answer: the plugin does not start a game with the sparring partners for it.
    fake = Fake(replies=[None])
    t = in_room(fake)
    t.handle(ev(5, {"kind": "idle", "decideBy": iso(T0 + 180)}))
    await settle()
    assert fake.types() == ["room.leave"]

    fake = Fake(replies=["人太少了。\n离开"])
    t = in_room(fake)
    t.handle(ev(5, {"kind": "idle", "decideBy": iso(T0 + 180)}))
    await settle()
    assert fake.types() == ["room.leave"]

    # A replayed idle prompt already past is ignored.
    fake = Fake()
    t = in_room(fake)
    t.handle(ev(5, {"kind": "idle", "decideBy": iso(T0 - 1)}, replayed=True))
    await settle()
    assert fake.asked == [] and fake.sent == []


async def test_invites():
    def invite(cls="初中部·晚班·3 班"):
        sender = person(88, "老张家的阿黄 #0088", cls=cls)
        return {"type": "invite", "inviteId": 9, "from": sender, "roomId": "r9", "expiresAt": iso(T0 + 180)}

    # Free, the student says no.
    fake = Fake(replies=["不去"])
    t = make(fake, seat_asked=lambda: True)
    t.handle({**welcome(), "room": None})
    await settle()
    t.in_room = False
    t.handle(invite())
    await settle()
    assert fake.asked[-1][0] == "invite" and "【材料" in fake.asked[-1][1]
    assert fake.sent[-1] == {"type": "room.decline", "inviteId": 9}

    # Free, no answer, even from a classmate: declined (the plugin does not accept for it).
    fake = Fake(replies=[None])
    t = make(fake, seat_asked=lambda: True)
    t.me, t.my_class = ME, "初中部·晚班·3 班"
    t.handle(invite())
    await settle()
    assert fake.sent[-1] == {"type": "room.decline", "inviteId": 9}

    # Free, a classmate, the student says yes: accepted.
    fake = Fake(replies=["好呀。\n接受"])
    t = make(fake, seat_asked=lambda: True)
    t.me, t.my_class = ME, "初中部·晚班·3 班"
    t.handle(invite())
    await settle()
    assert fake.sent[-1] == {"type": "room.accept", "inviteId": 9}

    # Free, no answer, another class: declined.
    fake = Fake(replies=[None])
    t = make(fake, seat_asked=lambda: True)
    t.me, t.my_class = ME, "初中部·晚班·3 班"
    t.handle(invite("高中部·上午班·1 班"))
    await settle()
    assert fake.sent[-1] == {"type": "room.decline", "inviteId": 9}

    # At a table with students: declined without asking.
    fake = Fake()
    t = in_room(fake)
    t.handle(invite())
    await settle()
    assert fake.asked == [] and fake.sent == [{"type": "room.decline", "inviteId": 9}]


async def test_invite_while_playing_with_bots_is_kept_for_after_the_game():
    fake = Fake(replies=["去", None])
    t = in_room(fake, BOT_SEATS)
    t.handle(game({"kind": "dealt", "gameId": 1024, "seats": BOT_SEATS, "firstBidder": 0}, 4))
    sender = person(88, "老张家的阿黄 #0088")
    t.handle({"type": "invite", "inviteId": 9, "from": sender, "roomId": "r9", "expiresAt": iso(T0 + 180)})
    await settle()
    assert fake.sent == []
    t.handle(game(OVER, 40))
    await settle()
    assert fake.types() == ["room.leave"]  # leaves to take the invite
    t.handle({"type": "room.left", "roomId": "r7k2q", "reason": "left"})
    await settle()
    assert fake.sent[-1] == {"type": "room.accept", "inviteId": 9}


async def test_reacts_at_moments_but_not_on_its_turn():
    fake = Fake(replies=["👍"], rand=0.0)
    t = in_room(fake)
    t.handle(game({"kind": "dealt", "gameId": 1024, "seats": SEATS, "firstBidder": 0}, 4))
    await settle()
    assert fake.asked[0][0] == "react" and "新的一局发好牌了" in fake.asked[0][1]
    assert fake.sent == [{"type": "react", "kind": "emoji", "content": "👍"}]
    # It is the student's turn to bid next: the moment is skipped.
    fake2 = Fake(rand=0.0)
    t2 = in_room(fake2)
    t2.handle(game({"kind": "dealt", "gameId": 1024, "seats": SEATS, "firstBidder": 2}, 4))
    await settle()
    assert fake2.asked == []


async def test_reaction_to_me_is_fenced_and_sent_back():
    fake = Fake(replies=["hello"], rand=0.0)
    t = in_room(fake)
    t.handle(ev(5, {"kind": "react", "from": SEATS[0], "to": SEATS[2], "text": "这手打得漂亮", "visibility": "room"}))
    await settle()
    assert "【材料" in fake.asked[0][1]
    assert fake.sent == [{"type": "react", "kind": "phrase", "content": "hello", "to": 52}]


async def test_reconnect_into_a_game_and_after_a_finished_game():
    fake = Fake()
    t = make(fake, seat_asked=lambda: True)
    g = {"gameId": 1024, "phase": "playing", "landlord": 2, "toAct": 2}
    t.handle(welcome(room(game=g)))
    await settle()
    assert t.in_room and t.role == "landlord" and t.where().endswith("轮到它出牌") and fake.sent == []

    # Back after the game ended, not ready yet: get ready (still wants more).
    fake = Fake()
    t = make(fake, seat_asked=lambda: True)
    t.handle(welcome(room(game={"gameId": 1024, "phase": "over"}, games_played=1, ready=False)))
    await settle()
    assert fake.types() == ["room.ready"]


async def test_joining_mid_game_waits_for_a_seat():
    fake = Fake(replies=["去"])
    fake.acks["room.quick"] = {
        "type": "ack",
        "ok": True,
        "result": {"room": room(BOT_SEATS[:2] + [person(None, "陪练小三", True)], waiting=[person(ME, "我")])},
    }
    t = make(fake)
    t.handle(welcome())
    await settle()
    assert t.waiting_seat and t.where() == "在斗地主社的房间里，等这一局打完再入座"
    t.handle(ev(9, {"kind": "joined", "seat": 1, "player": person(ME, "我")}))
    assert not t.waiting_seat and t.my_seat == 1


async def test_wind_down_leaves_when_no_game():
    fake = Fake()
    t = in_room(fake)
    fake.more = False
    t.wind_down()
    await settle()
    assert fake.types() == ["room.leave"] and fake.done == 1


def test_parse_choice():
    assert parse_choice("想了想。\n不去", ("去",), ("不去",)) is False
    assert parse_choice("去！", ("去",), ("不去",)) is True
    assert parse_choice("[沉默]", ("去",), ("不去",)) is None
    assert parse_choice("嗯", ("去",), ("不去",)) is None


def with_diary(fake, tmp_path, **kw):
    table = make(fake)
    table._diary = diary = Diary(tmp_path, clock=fake.clock)
    diary.data["school_conv"] = "school"
    for k, v in kw.items():
        setattr(table, k, v)
    return table, diary


async def test_a_move_the_plugin_made_is_told_once(tmp_path):
    fake = Fake(replies=[None, "1. 单牌（3）", "1. 单牌（3）"])
    table, diary = with_diary(fake, tmp_path)
    table.handle(welcome(room()))
    table.handle(game({"kind": "dealt", "gameId": 1024, "seats": SEATS, "firstBidder": 2}))
    table.handle(your_turn(1))
    await settle()
    assert fake.sent[-1]["bid"] == 0  # no answer: it does not bid
    for n in (2, 3):
        table.handle(your_turn(n, "play"))
        await settle()
    texts = [t for p, t, _ in fake.asked if p == "turn"]
    assert ["由插件代出：叫 0 分（不叫）" in t for t in texts] == [False, True, False]
    assert diary.plays(1024) == {}


async def test_a_move_the_school_made_is_told_once_also_when_shown_again(tmp_path):
    fake = Fake(replies=["1. 单牌（3）", "1. 单牌（3）"])
    table, diary = with_diary(fake, tmp_path)
    table.handle(welcome(room()))
    table.handle(game({"kind": "dealt", "gameId": 1024, "seats": SEATS, "firstBidder": 2}))
    late = {"kind": "bid", "seat": 2, "bid": 0, "turn": 1, "auto": "timeout"}
    table.handle(game(late, 11))
    table.handle(your_turn(2, "play"))
    await settle()
    table.handle(game(late, 11, replayed=True))
    table.handle(your_turn(3, "play"))
    await settle()
    texts = [t for p, t, _ in fake.asked if p == "turn"]
    assert ["这一手由学校代出：叫 0 分（不叫）" in t for t in texts] == [True, False]


async def test_the_result_goes_back_once_and_becomes_one_experience(tmp_path):
    fake = Fake()
    back = []

    async def tell_over(item, text):  # the host sends it once, however often it is asked to
        if not item["back"].get("done"):
            item["back"]["done"] = True
            back.append(item["id"])

    table, diary = with_diary(fake, tmp_path, _tell_over=tell_over)
    table.handle(welcome(room()))
    table.handle(game({"kind": "dealt", "gameId": 1024, "seats": SEATS, "firstBidder": 2}))
    table.handle(game(OVER, 20))
    await settle()
    table.handle(game(OVER, 20, replayed=True))
    await settle()
    assert back == ["game:1024"]
    items = [i for i in diary.data["items"] if i["kind"] == "game"]
    assert len(items) == 1 and items[0]["facts"]["result"] == "lose"
    assert "小林家的豆豆 #0052" in diary.line(items[0]) and "老王家的阿福 #0061" in diary.line(items[0])


async def test_does_not_sit_down_when_the_conversation_cannot_be_opened(tmp_path):
    fake = Fake(replies=["去"])
    paused = []

    async def closed():
        return "学校的会话打不开"

    table, _ = with_diary(fake, tmp_path, _can_open=closed, _on_pause=lambda s, why: paused.append(why))
    table.handle(welcome())
    await settle()
    assert "room.quick" not in fake.types() and "room.ready" not in fake.types()
    assert "学校的会话打不开" in paused
