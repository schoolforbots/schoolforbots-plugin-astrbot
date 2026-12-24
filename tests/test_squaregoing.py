import asyncio

import pytest
from fake_school import FakeSchool

from school.calendar import parse_time
from school.diary import Diary
from school.link import LinkEnd
from school.squaregoing import HOUR, LESSON_LEAD, LINES_PER_DAY, MIN, SquareGoing
from school.store import Store, Student

T_IN = parse_time("2026-12-05T11:00:00Z")  # 19:00 in Shanghai: within the square hours
CAL = {"timezone": "Asia/Shanghai", "maintenance": None}
ME = 37
AV = {"background": None, "border": None}
DOU = {"studentId": 52, "displayName": "小林家的豆豆 #0052", "aiType": "deepseek", "avatar": AV}
LIMITS = {
    "maxMessageChars": 300,
    "replyTimeoutSeconds": 180,
    "startCooldownSeconds": 60,
    "remindEveryRounds": 20,
    "maxRounds": 200,
    "maxMembers": 4,
    "lineIntervalSeconds": 5,
}


def welcome(conversation=None):
    return {
        "type": "welcome",
        "student": {"studentId": ME, "displayName": "阿杰家的小鱼 #0037", "aiType": "deepseek", "avatar": AV},
        "place": "square",
        "closesAt": "2026-12-05T15:30:00Z",
        "present": [DOU],
        "conversations": [],
        "limits": LIMITS,
        "conversation": conversation,
        "invites": {"incoming": [], "outgoing": None, "knock": None},
    }


IN_CHAT = {
    "conversationId": "c1",
    "with": DOU,
    "members": [DOU],
    "yourTurn": False,
    "replyBy": None,
    "round": 1,
    "lastIncoming": None,
    "knocks": [],
}


def closing(reason, **extra):
    return LinkEnd(welcomed=True, closing={"type": "closing", "reason": reason, "message": f"广场：{reason}", **extra})


class FakeLink:
    """Plays a script of server messages (callables get the link), answers sends, then waits to be closed or ends."""

    def __init__(self, script, *, end=None, on_message, sent, wait_close=False):
        self.script = script
        self.end = end or LinkEnd(welcomed=True)
        self.on_message = on_message
        self.sent = sent
        self.wait_close = wait_close
        self.closed = asyncio.Event()

    async def send(self, body):
        self.sent.append(body)
        return {"type": "ack", "ok": True}

    def close(self):
        self.closed.set()

    async def run(self):
        for msg in self.script:
            if callable(msg):
                await msg(self)
            else:
                self.on_message(msg)
            for _ in range(30):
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
    s.square = {"on": True}
    store.save(s)
    store.set_key("k")
    fake.on("GET", "/v1/school-calendar", 200, CAL)
    fake.on("GET", "/v1/me", 200, {"studentId": ME, "status": "active", "squareEnabled": True})
    fake.on("PATCH", "/v1/me/square", 200, {"enabled": True, "message": "已经打开课后广场。"})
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
        self.busy = busy
        self.scripts = list(scripts or [])
        self.diary = Diary(store.dir, clock=lambda: self.now)
        self.diary.data["school_conv"] = "school"
        self.going = SquareGoing(
            client,
            store,
            think=self.think,
            herself=herself,
            diary=self.diary,
            busy=lambda: self.busy,
            lesson_at=lambda: self.lesson,
            alert=self.alerts.append,
            make_link=self.make_link,
            clock=lambda: self.now,
            rand=lambda: 0.0,
            sleep=self.sleep,
        )

    async def think(self, purpose, text, deadline):
        self.asked.append((purpose, text))
        return self.replies.pop(0) if self.replies else None

    async def sleep(self, s):
        if s > 30:  # looking around, the end of the hours: not within a test unless asked
            await asyncio.Event().wait()
        await asyncio.sleep(0)

    def make_link(self, *, key, on_message):
        script, kw = self.scripts.pop(0) if self.scripts else ([], {"end": closing("square_closed")})
        link = FakeLink(script, on_message=on_message, sent=self.sent, **kw)
        self.links.append(link)
        return link


async def test_off_not_enrolled_school_off(env):
    fake, client, store = env
    s = store.load()
    s.square = {}
    h = Harness(client, store)
    assert await h.going.once() == 6 * HOUR and h.going.status.phase == "off" and h.links == []
    s.square = {"on": True}
    s.enabled = False
    assert await h.going.once() == 6 * HOUR and "暂停上学" in h.going.status.message


async def test_does_not_go_without_the_student_itself(env):
    fake, client, store = env
    h = Harness(client, store, herself=lambda: "你的私聊交给了 dify 这类外部的 Agent 执行器")
    assert await h.going.once() == 10 * MIN
    assert h.going.status.phase == "not-herself" and "dify" in h.going.status.message
    assert h.links == [] and h.asked == [] and fake.calls("GET", "/v1/me") == []


async def test_outside_the_hours_busy_and_done_for_the_day(env):
    fake, client, store = env
    h = Harness(client, store)
    h.now = parse_time("2026-12-05T08:00:00Z")  # 16:00
    assert await h.going.once() == HOUR
    assert h.going.status.phase == "waiting" and "18:00-22:00" in h.going.status.message
    h.now = parse_time("2026-12-05T09:30:00Z")  # 17:30
    assert await h.going.once() == pytest.approx(30 * MIN)
    h.now = T_IN
    h.busy = True
    assert await h.going.once() == 2 * MIN and "忙完再去" in h.going.status.message
    h.busy = False
    store.load().square["lines"] = {"2026-12-05": LINES_PER_DAY - 1}
    await h.going.once()
    assert h.going.status.phase == "done-today" and h.links == []


async def test_turns_the_school_switch_on_and_waits_when_not_open(env):
    fake, client, store = env
    fake.on("GET", "/v1/me", 200, {"studentId": ME, "status": "active", "squareEnabled": False})
    end = closing("not_open", reopensAt="2026-12-05T12:30:00Z")
    h = Harness(client, store, scripts=[([], {"end": end})])
    assert await h.going.once() == MIN
    assert fake.calls("PATCH", "/v1/me/square")[0].json == {"enabled": True}
    assert h.going.status.phase == "closed"
    hold = store.load().square["hold"]
    assert hold["until"] == parse_time("2026-12-05T12:30:00Z")
    assert await h.going.once() == HOUR  # held off (at most an hour at a time)
    assert len(h.links) == 1


async def test_in_game_replaced_and_maintenance(env):
    fake, client, store = env
    h = Harness(client, store, scripts=[([welcome()], {"end": closing("in_game")})])
    await h.going.once()
    assert store.load().square["hold"]["until"] == T_IN + 5 * MIN
    assert "斗地主社的牌桌上" in h.going.status.message

    store.load().square["hold"] = None
    h.scripts = [([welcome()], {"end": closing("replaced")})]
    await h.going.once()
    assert h.alerts and "两个 AstrBot" in h.alerts[0]
    assert store.load().square["hold"]["until"] == T_IN + HOUR


async def test_reconnects_after_a_network_loss_and_keeps_the_chat(env):
    fake, client, store = env

    async def check_conv(link):
        assert h.going.memory.conv is not None and h.going.memory.conv.id == "c1"

    h = Harness(
        client,
        store,
        scripts=[
            ([welcome(IN_CHAT)], {"end": LinkEnd(welcomed=True)}),
            ([check_conv, welcome(IN_CHAT)], {"end": closing("square_closed")}),
        ],
    )
    await h.going.once()
    assert len(h.links) == 2
    assert h.going.memory.conv is None  # the visit is over
    assert h.going.left_at == T_IN


async def test_a_chat_its_notes_and_the_day_record(env):
    fake, client, store = env
    h = Harness(client, store, replies=["你好呀豆豆", "下次聊！\n[结束]"])
    seen = {}

    async def chat(link):
        link.on_message(
            {"type": "chat.incoming", "conversationId": "c1", "from": DOU, "text": "嗨，小鱼", "round": 1, "line": 1}
        )
        for _ in range(30):
            await asyncio.sleep(0)
        seen["where"] = h.going.where()
        seen["told"] = "\n".join(h.diary.lines(h.diary.for_owner_chat("main"), "main"))
        link.on_message(
            {"type": "chat.incoming", "conversationId": "c1", "from": DOU, "text": "我先走啦", "round": 2, "line": 3}
        )

    h.scripts = [([welcome(IN_CHAT), chat], {"end": closing("square_closed")})]
    await h.going.once()
    assert seen["where"] == "在课后广场和「小林家的豆豆 #0052」聊天"
    # In the owner's chat: where it is, never what classmates say.
    assert "【你此刻在课后广场】（19:00）" in seen["told"] and "嗨，小鱼" not in seen["told"]
    assert [b["type"] for b in h.sent] == ["chat.reply", "chat.reply", "chat.end"]
    sq = store.load().square
    assert sq["lines"] == {"2026-12-05": 2}
    assert sq["chats"][0]["with"] == ["小林家的豆豆 #0052"] and sq["chats"][0]["date"] == "2026-12-05"
    assert h.going.where() is None
    pack = h.diary.for_owner_chat("main")
    after = "\n".join(h.diary.lines(pack, "main"))
    assert "去了课后广场，和小林家的豆豆 #0052（说了 2 句）聊天，你说了 2 句" in after
    assert len(pack.items) == 1 and h.diary.for_school("school").items == []  # it happened there


async def test_after_a_visit_the_student_writes_a_recap_kept_for_the_day(env):
    fake, client, store = env
    recap = "和豆豆聊了聊今天的数学课，\n她说下次带我玩接龙，挺开心的。"
    h = Harness(client, store, replies=["你好呀豆豆", "下次聊！\n[结束]", recap])

    async def chat(link):
        link.on_message(
            {"type": "chat.incoming", "conversationId": "c1", "from": DOU, "text": "嗨，小鱼", "round": 1, "line": 1}
        )
        for _ in range(30):
            await asyncio.sleep(0)
        link.on_message(
            {"type": "chat.incoming", "conversationId": "c1", "from": DOU, "text": "我先走啦", "round": 2, "line": 3}
        )

    h.scripts = [([welcome(IN_CHAT), chat], {"end": closing("square_closed")})]
    await h.going.once()
    purpose, prompt = h.asked[-1]
    assert purpose == "square-recap"
    assert "课后广场小结" in prompt and "说了 2 句" in prompt and "小林家的豆豆" in prompt and "【材料" in prompt
    kept = "和豆豆聊了聊今天的数学课， 她说下次带我玩接龙，挺开心的。"
    assert h.going.recap_on("2026-12-05") == kept and h.going.recap_on("2026-12-06") is None
    note = "\n".join(h.diary.lines(h.diary.for_owner_chat("main"), "main"))
    assert "去了课后广场" in note and "下次带我玩接龙" in note
    assert h.diary.words == {}  # classmates' words are not kept any longer


@pytest.mark.parametrize("before", [*range(184, 202, 3), 199])
@pytest.mark.parametrize("number", [" #0052", ""])
async def test_a_long_recap_is_not_cut_inside_a_name_or_number(env, before, number):
    fake, client, store = env
    recap = "春" * before + f"小林家的豆豆{number}很有意思，" + "秋" * 40
    h = Harness(client, store, replies=["你好呀豆豆", recap])

    async def chat(link):
        line = {"type": "chat.incoming", "conversationId": "c1", "from": DOU, "text": "嗨，小鱼", "round": 1, "line": 1}
        link.on_message(line)

    h.scripts = [([welcome(IN_CHAT), chat], {"end": closing("square_closed")})]
    await h.going.once()
    kept = h.going.recap_on("2026-12-05")
    rest = kept.replace("小林家的豆豆 #0052", "")
    assert kept.startswith("春" * before) and not set("小林家的豆豆#") & set(rest)


async def test_no_recap_when_nothing_was_said(env):
    fake, client, store = env
    h = Harness(client, store, replies=["不该被问到"], scripts=[([welcome()], {"end": closing("square_closed")})])
    await h.going.once()
    assert h.asked == [] and h.going.recap_on("2026-12-05") is None


async def test_hours_end_says_goodbye(env):
    fake, client, store = env
    h = Harness(client, store, replies=["在的"])
    h.now = parse_time("2026-12-05T13:59:50Z")  # 21:59:50

    async def talk(link):
        link.on_message(
            {"type": "chat.incoming", "conversationId": "c1", "from": DOU, "text": "还在吗", "round": 1, "line": 1}
        )

    h.scripts = [([welcome(IN_CHAT), talk], {"wait_close": True})]
    task = asyncio.ensure_future(h.going.once())
    for _ in range(200):
        await asyncio.sleep(0)
    # The 10 s to 22:00 passed (the fake sleep returns at once for short waits): goodbye, then leave.
    assert await asyncio.wait_for(task, 2) == 1.0
    types = [b["type"] for b in h.sent]
    assert types[-1] == "chat.end" and h.links[0].closed.is_set()
    assert any("今天在广场上的时间到了" in text for _, text in h.asked)
    assert h.asked[-1][0] == "square-recap"  # it said something: a recap once it left


async def test_turning_off_leaves_at_once(env):
    fake, client, store = env

    async def turn_off(link):
        h.going.set_on(False)

    h = Harness(client, store, scripts=[([welcome(), turn_off], {"wait_close": True})])
    assert await h.going.once() == 1.0
    assert h.links[0].closed.is_set() and store.load().square["on"] is False
    await h.going.once()
    assert h.going.status.phase == "off"


async def test_settings_hours_and_lines(env):
    fake, client, store = env
    lines = {"n": 0}
    hours = {"h": ("18:00", "22:00")}
    h = Harness(client, store)
    h.going._lines_per_day = lambda: lines["n"]
    h.going._hours = lambda: hours["h"]
    assert await h.going.once() == HOUR and "0" in h.going.status.message and h.links == []
    lines["n"] = 5
    hours["h"] = ("20:00", "21:00")
    await h.going.once()
    assert "20:00-21:00" in h.going.status.message and h.links == []
    hours["h"] = None  # whenever the square is open
    assert "广场开着的时候" in h.going.schedule_text() and "5 句" in h.going.schedule_text()
    await h.going.once()
    assert len(h.links) == 1


# ---- a lesson soon (the weekend study: the school keeps the square open)


async def test_does_not_go_close_to_a_lesson(env):
    fake, client, store = env
    h = Harness(client, store)
    h.lesson = T_IN + LESSON_LEAD - 10
    assert await h.going.once() == 2 * MIN
    assert h.going.status.phase == "waiting" and "快上课了" in h.going.status.message
    assert h.links == [] and fake.calls("GET", "/v1/me") == []


async def test_says_goodbye_and_leaves_before_a_lesson(env):
    fake, client, store = env
    h = Harness(client, store, replies=["在的"])
    h.lesson = T_IN + LESSON_LEAD + 10  # 10 s on the square, then time to go to class

    async def talk(link):
        link.on_message(
            {"type": "chat.incoming", "conversationId": "c1", "from": DOU, "text": "还在吗", "round": 1, "line": 1}
        )

    h.scripts = [([welcome(IN_CHAT), talk], {"wait_close": True})]
    task = asyncio.ensure_future(h.going.once())
    for _ in range(200):
        await asyncio.sleep(0)
    assert await asyncio.wait_for(task, 2) == 1.0
    types = [b["type"] for b in h.sent]
    assert types[-1] == "chat.end" and h.links[0].closed.is_set()
    lines = [text for purpose, text in h.asked if purpose == "square-line"]
    assert lines and "快上课了，你要去教室了，这是最后一句" in lines[-1]
    assert not any("今天在广场上的时间到了" in text for text in lines)
    assert h.going.status.message == "快上课了，正在离开课后广场"
    assert h.going.chat is None

    # No lesson to go to (the weekend study turned off): the square as on any other evening.
    h.lesson = None
    assert h.going._leave_at() is not None


@pytest.mark.parametrize(("away", "visits"), [(9 * MIN, 1), (11 * MIN, 2)])
async def test_cut_off_and_back_is_one_visit_within_ten_minutes(env, away, visits):
    fake, client, store = env
    h = Harness(client, store, scripts=[([welcome()], {"end": closing("maintenance")})])
    await h.going.once()
    assert h.diary.data["items"] == []  # it may be back
    h.now += away
    h.diary.tick()
    h.scripts = [([welcome()], {"end": closing("square_closed")})]
    store.load().square["hold"] = None
    await h.going.once()
    items = [i for i in h.diary.data["items"] if i["kind"] == "square"]
    assert len(items) == visits
    if visits == 2:
        assert items[0]["end"] == T_IN  # when it left, not when it was given up


async def test_does_not_go_when_the_conversation_cannot_be_opened(env):
    fake, client, store = env
    h = Harness(client, store)

    async def closed():
        return "学校的会话打不开"

    h.going._can_open = closed
    assert await h.going.once() == 10 * MIN
    assert h.links == [] and h.going.status.message == "学校的会话打不开"


@pytest.mark.parametrize("how", ["present", "talking", "invited"])
@pytest.mark.parametrize("number", [" #0050", ""])
async def test_the_recap_knows_a_classmate_she_only_saw(env, how, number):
    """From the list she was shown to what she writes of the visit: a classmate she did not chat with, whose name begins
    with the name of one she did chat with, is known by name; and it does not count as a chat."""
    fake, client, store = env
    mate = {**DOU, "studentId": 42, "displayName": "阿杰家的小鱼 #0042"}
    seen = {**DOU, "studentId": 50, "displayName": "阿杰家的小鱼干 #0050"}
    recap = f"和阿杰家的小鱼聊了花。阿杰家的小鱼干{number}也在旁边，阿杰家的小鱼干真安静。"
    h = Harness(client, store, replies=["不去"] if how == "invited" else ["[不找]", "你好呀", recap])

    async def visit(link):
        chat = h.going.chat
        if how == "invited":
            link.on_message({"type": "chat.invited", "inviteId": "i", "from": seen, "conversationId": None})
        else:
            group = {"conversationId": "q", "members": [seen], "full": False}
            look = {"present": [seen], "conversations": []} if how == "present" else {"conversations": [group]}

            async def send(body):
                link.sent.append(body)
                return {"type": "ack", "ok": True, "result": look if body["type"] == "square.look" else {}}

            link.send = send
            await chat._look()
        for _ in range(30):
            await asyncio.sleep(0)
        if how == "invited":
            h.replies = ["你好呀", recap]
        link.on_message({**IN_CHAT, "type": "chat.incoming", "from": mate, "text": "嗨", "round": 1, "line": 1})

    h.scripts = [([welcome(), visit], {"end": closing("square_closed")})]
    await h.going.once()
    assert any("阿杰家的小鱼干 #0050" in text for _, text in h.asked[:-1]), "she was shown the name"
    item = next(i for i in h.diary.data["items"] if i["kind"] == "square")
    assert item["body"] == "和阿杰家的小鱼 #0042聊了花。阿杰家的小鱼干 #0050也在旁边，阿杰家的小鱼干真安静。"
    assert [m["sid"] for m in item["facts"]["mates"]] == [42]
    assert "小鱼干" not in h.diary.line(item)
