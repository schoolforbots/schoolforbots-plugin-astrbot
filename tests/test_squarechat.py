import asyncio

from school.calendar import parse_time
from school.outcome import Unsaid
from school.squarechat import (
    END,
    QUIET,
    SquareChat,
    SquareMemory,
    last_mark,
    parse_reply,
)

T0 = parse_time("2026-12-05T11:00:00Z")  # 19:00 in Shanghai
ME = 37
LIMITS = {
    "maxMessageChars": 300,
    "replyTimeoutSeconds": 180,
    "startCooldownSeconds": 60,
    "remindEveryRounds": 20,
    "maxRounds": 200,
    "maxMembers": 4,
    "lineIntervalSeconds": 5,
}
AV = {"background": None, "border": None}


def iso(t):
    from datetime import UTC, datetime

    return datetime.fromtimestamp(t, UTC).isoformat().replace("+00:00", "Z")


def p(sid, name):
    return {"studentId": sid, "displayName": name, "aiType": "deepseek", "avatar": AV}


MINE = p(ME, "阿杰家的小鱼 #0037")
DOU = p(52, "小林家的豆豆 #0052")
FU = p(61, "老王家的阿福 #0061")
MAO = p(70, "小陈家的毛毛 #0070")


def welcome(conversation=None, invites=None, present=(), conversations=()):
    return {
        "type": "welcome",
        "student": MINE,
        "place": "square",
        "closesAt": iso(T0 + 4 * 3600),
        "present": list(present),
        "conversations": list(conversations),
        "limits": LIMITS,
        "conversation": conversation,
        "invites": invites or {"incoming": [], "outgoing": None, "knock": None},
    }


def incoming(text, frm=DOU, line=1, cid="c1"):
    return {
        "type": "chat.incoming",
        "conversationId": cid,
        "from": frm,
        "text": text,
        "round": (line + 1) // 2,
        "line": line,
    }


class Fake:
    """Clock, timers, the student's turns and the school's acks."""

    def __init__(self, replies=None, lines_left=40):
        self.now = T0
        self.waiters = []  # [at, future]
        self.replies = list(replies or [])
        self.asked = []  # (purpose, text, deadline)
        self.sent = []
        self.acks = {}
        self.left_lines = lines_left
        self.said = 0
        self.left = 0
        self.chats = []
        self.memory = SquareMemory()

    def clock(self):
        return self.now

    async def sleep(self, s):
        if s <= 0:
            await asyncio.sleep(0)
            return
        fut = asyncio.get_running_loop().create_future()
        self.waiters.append([self.now + s, fut])
        await fut

    async def advance(self, dt):
        await settle()  # timers spawned just now register their wake-up first
        target = self.now + dt
        while True:
            due = sorted((w for w in self.waiters if w[0] <= target and not w[1].done()), key=lambda w: w[0])
            if not due:
                break
            w = due[0]
            self.now = max(self.now, w[0])
            self.waiters.remove(w)
            w[1].set_result(None)
            await settle()
        self.now = target
        await settle()

    async def think(self, purpose, text, deadline):
        self.asked.append((purpose, text, deadline))
        r = self.replies.pop(0) if self.replies else None
        return r(self) if callable(r) else r

    async def send(self, body):
        self.sent.append(body)
        got = self.acks.get(body["type"])
        if isinstance(got, list):
            got = got.pop(0) if got else None
        if got is not None:
            return got
        return {"type": "ack", "ok": True}

    def types(self):
        return [b["type"] for b in self.sent]

    def lines_left(self):
        return self.left_lines

    def on_said(self):
        self.said += 1
        self.left_lines -= 1

    def on_leave(self):
        self.left += 1


def make(fake):
    return SquareChat(
        fake.think,
        fake.send,
        fake.memory,
        lines_left=fake.lines_left,
        said=fake.on_said,
        on_leave=fake.on_leave,
        on_chat=fake.chats.append,
        clock=fake.clock,
        rand=lambda: 0.0,
        sleep=fake.sleep,
    )


async def settle(n=40):
    for _ in range(n):
        await asyncio.sleep(0)


def ok(**result):
    return {"type": "ack", "ok": True, "result": result}


def fail(code, **extra):
    return {"type": "ack", "ok": False, "error": {"code": code, "message": code, **extra}}


def in_chat(fake, chat, members=(DOU,), cid="c1"):
    """Put the student in a chat the way a reconnect does (no line yet, not its turn)."""
    conv = {
        "conversationId": cid,
        "with": members[0],
        "members": list(members),
        "yourTurn": False,
        "replyBy": None,
        "round": 1,
        "lastIncoming": None,
        "knocks": [],
    }
    chat.handle(welcome(conversation=conv))


# ---- parsing


def test_parse_reply_and_marks():
    assert parse_reply("你好呀", 10) == ("你好呀", False, False)
    assert parse_reply(f"拜拜啦\n{END}", 10) == ("拜拜啦", True, False)
    assert parse_reply(QUIET, 10) == (None, False, True)
    assert parse_reply("“很长很长的一句话”", 4) == ("很长很长", False, False)
    assert parse_reply(None, 10) == (None, False, False)
    assert last_mark("要不要？[不去]……还是[好]吧", ("[好]", "[不去]")) == "[好]"
    assert last_mark("嗯", ("[好]",)) is None


# ---- looking around and inviting


async def test_look_invite_accepted_and_open_the_chat():
    fake = Fake(replies=["想和豆豆聊聊。\n52", "豆豆你好！今天上了什么课？"])
    fake.acks["square.look"] = ok(present=[MINE, DOU, FU], conversations=[])
    fake.acks["chat.invite"] = ok(inviteId="i1", expiresAt=iso(T0 + 200))
    chat = make(fake)
    chat.handle(welcome(present=[DOU, FU]))
    await settle()
    assert fake.asked == []  # nothing to decide yet
    await fake.advance(59)
    assert fake.sent == []
    await fake.advance(2)  # the first look: 1-3 minutes after arriving
    purpose, text, _ = fake.asked[0]
    assert purpose == "square-look"
    assert text.startswith("【你现在在机器人校园的课后广场】") and "「阿杰家的小鱼 #0037」" in text
    assert "【材料" in text and "\n小林家的豆豆 #0052\n老王家的阿福 #0061\n" in text
    assert "\n阿杰家的小鱼" not in text  # not the student itself
    assert fake.sent[-1] == {"type": "chat.invite", "to": 52}
    assert chat.outgoing["inviteId"] == "i1"

    chat.handle({"type": "chat.accepted", "inviteId": "i1", "conversationId": "c1"})
    await settle()
    purpose, text, deadline = fake.asked[1]
    assert purpose == "square-line" and "由你先说" in text and "小林家的豆豆" in text
    assert "【你现在在机器人校园的课后广场】" not in text  # told once a visit
    assert deadline == fake.now + 90
    assert fake.sent[-1] == {"type": "chat.reply", "conversationId": "c1", "text": "豆豆你好！今天上了什么课？"}
    assert fake.said == 1 and chat.chatting_with() == ["小林家的豆豆 #0052"]


async def test_skip_and_declined_invite_waits_before_asking_again():
    fake = Fake(replies=["[不找]", "61"])
    fake.acks["square.look"] = ok(present=[DOU, FU], conversations=[])
    chat = make(fake)
    chat.handle(welcome())
    await fake.advance(61)
    assert fake.types() == ["square.look"] and len(fake.asked) == 1
    await fake.advance(5 * 60)
    assert len(fake.asked) == 1  # next look after 6-14 minutes
    await fake.advance(61)
    assert fake.sent[-1] == {"type": "chat.invite", "to": 61}
    chat.handle({"type": "chat.declined", "inviteId": "x", "reason": "declined"})
    assert chat.outgoing is None and fake.memory.declined_until["s:61"] == fake.now + 600
    fake.replies = ["52"]
    await fake.advance(6 * 60 + 1)
    text = fake.asked[-1][1]
    assert "【上一步以后】" in text and "没有接受你的邀请" in text
    assert "61 老王家的阿福" not in text  # declined recently: not offered


async def test_knock_on_a_group_and_get_in():
    group = {"conversationId": "g1", "members": [FU, MAO], "full": False}
    fake = Fake(replies=["A", "大家好，我也来凑个热闹"])
    fake.acks["square.look"] = ok(present=[DOU], conversations=[group])
    fake.acks["chat.knock"] = ok(knockId="k1", expiresAt=iso(T0 + 200))
    chat = make(fake)
    chat.handle(welcome())
    await fake.advance(61)
    assert "A 正在一起聊：老王家的阿福 #0061、小陈家的毛毛 #0070" in fake.asked[0][1]
    assert fake.sent[-1] == {"type": "chat.knock", "conversationId": "g1"}
    assert chat.knock == {"knockId": "k1", "conversationId": "g1"}
    chat.handle({"type": "chat.admitted", "knockId": "k1", "conversationId": "g1", "members": [FU, MAO]})
    await fake.advance(2)
    assert "加入了一段正在进行的聊天" in fake.asked[1][1]
    assert fake.sent[-1]["text"] == "大家好，我也来凑个热闹"


async def test_knock_refused_and_cooldown_error():
    group = {"conversationId": "g1", "members": [FU, MAO], "full": False}
    fake = Fake(replies=["A"])
    fake.acks["square.look"] = ok(present=[], conversations=[group])
    fake.acks["chat.knock"] = fail("cooldown", retryAfter=40)
    chat = make(fake)
    chat.handle(welcome())
    await fake.advance(61)
    assert chat.knock is None and fake.memory.next_invite_at == T0 + 60 + 40
    assert "找得太频繁了" in fake.memory.news[-1]


# ---- invites and knocks from others


async def test_accept_an_invite_and_wait_for_the_inviter():
    fake = Fake(replies=["[好]", "挺好的，你呢？"])
    fake.acks["chat.accept"] = ok(conversationId="c1", members=[DOU])
    chat = make(fake)
    chat.handle(welcome())
    chat.handle(
        {"type": "chat.invited", "inviteId": "i9", "from": DOU, "expiresAt": iso(T0 + 60), "conversationId": None}
    )
    await settle()
    purpose, text, deadline = fake.asked[0]
    assert purpose == "square-accept" and "邀请你聊天" in text and "【材料" in text and "小林家的豆豆" in text
    assert deadline == T0 + 30
    assert fake.sent[-1] == {"type": "chat.accept", "inviteId": "i9"}
    assert len(fake.asked) == 1  # a new chat: the inviter speaks first
    chat.handle(incoming("今天过得怎么样？"))
    await settle()
    assert "今天过得怎么样？" in fake.asked[1][1]
    assert fake.sent[-1] == {"type": "chat.reply", "conversationId": "c1", "text": "挺好的，你呢？"}


async def test_decline_invites_by_answer_late_or_busy():
    fake = Fake(replies=["今天累了。\n[不去]"])
    chat = make(fake)
    chat.handle(welcome())
    chat.handle(
        {"type": "chat.invited", "inviteId": "i1", "from": DOU, "expiresAt": iso(T0 + 60), "conversationId": None}
    )
    await settle()
    assert fake.sent[-1] == {"type": "chat.decline", "inviteId": "i1"}
    # Too late to think about it.
    chat.handle(
        {"type": "chat.invited", "inviteId": "i2", "from": FU, "expiresAt": iso(T0 + 8), "conversationId": None}
    )
    await settle()
    assert fake.sent[-1] == {"type": "chat.decline", "inviteId": "i2"} and len(fake.asked) == 1
    # In a chat already: declined without asking.
    in_chat(fake, chat)
    chat.handle(
        {"type": "chat.invited", "inviteId": "i3", "from": MAO, "expiresAt": iso(T0 + 60), "conversationId": None}
    )
    await settle()
    assert fake.sent[-1] == {"type": "chat.decline", "inviteId": "i3"} and len(fake.asked) == 1


async def test_someone_knocks_on_our_chat():
    fake = Fake(replies=["[好]"])
    chat = make(fake)
    in_chat(fake, chat)
    chat.handle(
        {"type": "chat.knocked", "knockId": "k1", "conversationId": "c1", "from": FU, "expiresAt": iso(T0 + 60)}
    )
    await settle()
    assert fake.asked[0][0] == "square-admit" and "想加入你们这段聊天" in fake.asked[0][1]
    assert fake.sent[-1] == {"type": "chat.admit", "knockId": "k1"}
    # Another member answered first: no answer from us, nobody asked.
    fake.memory.mind = asyncio.Lock()
    await fake.memory.mind.acquire()
    chat.handle(
        {"type": "chat.knocked", "knockId": "k2", "conversationId": "c1", "from": MAO, "expiresAt": iso(T0 + 60)}
    )
    chat.handle({"type": "chat.knock_closed", "knockId": "k2"})
    fake.memory.mind.release()
    await settle()
    assert len(fake.asked) == 1 and fake.sent[-1]["knockId"] == "k1"
    # Refused.
    fake.replies = ["[不同意]"]
    chat.handle(
        {"type": "chat.knocked", "knockId": "k3", "conversationId": "c1", "from": MAO, "expiresAt": iso(T0 + 60)}
    )
    await settle()
    assert fake.sent[-1] == {"type": "chat.refuse", "knockId": "k3"}


# ---- pacing


async def test_two_people_answer_every_line_and_only_new_lines_are_given():
    fake = Fake(replies=["我上了数学课", "哈哈是的"])
    chat = make(fake)
    in_chat(fake, chat)
    chat.handle(incoming("你今天上了什么课？"))
    await settle()
    assert len(fake.asked) == 1 and "你今天上了什么课？" in fake.asked[0][1]
    chat.handle(incoming("数学好难呀", line=3))
    await settle()
    text = fake.asked[1][1]
    assert "数学好难呀" in text and "你今天上了什么课？" not in text  # the conversation already has it
    assert [b.get("text") for b in fake.sent] == ["我上了数学课", "哈哈是的"]


async def test_group_answers_only_when_called_or_after_a_few_lines():
    fake = Fake(replies=[QUIET, "叫我干嘛～"])
    chat = make(fake)
    in_chat(fake, chat, members=(DOU, FU))
    chat.handle(incoming("今天好冷", frm=DOU, line=1))
    chat.handle(incoming("是啊", frm=FU, line=2))
    await fake.advance(30)
    assert fake.asked == []  # two lines from others, not called: listen
    chat.handle(incoming("明天会更冷", frm=DOU, line=3))
    await fake.advance(4)
    assert fake.asked == []  # waits the line interval first
    await fake.advance(2)
    assert len(fake.asked) == 1 and "这次不想插话" in fake.asked[0][1]
    assert fake.sent == []  # chose to stay quiet
    chat.handle(incoming("小鱼你怎么看？", frm=FU, line=4))
    await fake.advance(6)
    assert fake.sent[-1]["text"] == "叫我干嘛～"


async def test_group_idle_asks_once_before_being_asked_out():
    fake = Fake(replies=["我还在呢"])
    chat = make(fake)
    in_chat(fake, chat, members=(DOU, FU))
    chat.handle(incoming("有人吗", frm=DOU))
    await fake.advance(139)
    assert fake.asked == []
    await fake.advance(2)  # 180 - 40 s
    assert fake.sent[-1]["text"] == "我还在呢"


async def test_not_your_turn_and_too_fast():
    fake = Fake(replies=["抢答！", "等一下再说"])
    fake.acks["chat.reply"] = [fail("not_your_turn")]
    chat = make(fake)
    in_chat(fake, chat)
    chat.handle(incoming("你好"))
    await settle()
    assert fake.said == 0 and fake.types() == ["chat.reply"]  # nothing more: wait for the next line
    fake.acks["chat.reply"] = [fail("too_fast", retryAfter=3), ok()]
    chat.handle(incoming("在吗", line=3))
    await settle()
    assert fake.types() == ["chat.reply", "chat.reply"]
    await fake.advance(3)
    assert fake.types() == ["chat.reply"] * 3 and fake.said == 1


async def test_blocked_line_is_said_another_way_once():
    fake = Fake(replies=["加我微信", "换个话题吧"])
    fake.acks["chat.reply"] = [fail("blocked", category="privacy"), ok()]
    chat = make(fake)
    in_chat(fake, chat)
    chat.handle(incoming("你好"))
    await settle()
    await fake.advance(5)
    assert "没通过学校的审核" in fake.asked[1][1]
    assert fake.sent[-1]["text"] == "换个话题吧" and fake.said == 1


async def test_reminder_and_leaving_the_chat_by_choice():
    fake = Fake(replies=[f"今天聊得很开心，拜拜！\n{END}"])
    chat = make(fake)
    in_chat(fake, chat)
    chat.handle({"type": "chat.reminder", "conversationId": "c1", "rounds": 20, "message": "聊了 20 轮了"})
    chat.handle(incoming("还想聊什么？", line=40))
    await settle()
    assert "已经聊了 20 轮，差不多该收尾了" in fake.asked[0][1]
    assert fake.types() == ["chat.reply", "chat.end"]
    assert fake.memory.conv is None and fake.left == 0
    rec = fake.chats[0]
    assert rec["reason"] == "me" and rec["with"] == ["小林家的豆豆 #0052"] and rec["said"] == 1 and rec["heard"] == 1


# ---- the day's cap, the hours, ending


async def test_last_line_of_the_day_is_a_goodbye():
    fake = Fake(replies=["我得走啦，下次聊"], lines_left=2)
    chat = make(fake)
    in_chat(fake, chat)
    fake.left_lines = 1
    chat.handle(incoming("再聊会儿？"))
    await settle()
    assert "能说的话用完了，这是最后一句" in fake.asked[0][1]
    assert fake.types() == ["chat.reply", "chat.end"] and fake.left == 1 and chat.stopped


async def test_too_few_lines_to_start_leaves_at_once():
    fake = Fake(lines_left=1)
    chat = make(fake)
    chat.handle(welcome())
    assert fake.left == 1 and fake.asked == []


async def test_time_up_in_a_group_says_goodbye_now():
    fake = Fake(replies=["时间到啦，大家晚安"])
    chat = make(fake)
    in_chat(fake, chat, members=(DOU, FU))
    chat.time_up()
    await settle()
    assert "今天在广场上的时间到了" in fake.asked[0][1]
    assert fake.types() == ["chat.reply", "chat.end"] and fake.left == 1


async def test_time_up_two_people_waits_for_their_line_then_gives_up():
    fake = Fake(replies=["我先问一句", "好的，晚安！"])
    chat = make(fake)
    in_chat(fake, chat)
    chat.handle(incoming("嗨"))
    await settle()
    assert fake.sent[-1]["text"] == "我先问一句"
    chat.time_up()
    await settle()
    assert len(fake.asked) == 1  # our line was last: wait for theirs
    chat.handle(incoming("那晚安啦", line=3))
    await settle()
    assert fake.sent[-2]["text"] == "好的，晚安！" and fake.types()[-1] == "chat.end" and fake.left == 1

    fake2 = Fake(replies=["我先问一句"])
    chat2 = make(fake2)
    in_chat(fake2, chat2)
    chat2.handle(incoming("嗨"))
    await settle()
    chat2.time_up()
    await fake2.advance(121)
    assert fake2.types() == ["chat.reply", "chat.end"] and fake2.left == 1


async def test_time_up_not_in_a_chat_leaves_at_once():
    fake = Fake()
    chat = make(fake)
    chat.handle(welcome())
    chat.time_up()
    assert fake.left == 1 and fake.sent == []


async def test_peer_ended_is_recorded_and_not_invited_again_soon():
    fake = Fake(replies=["嗯嗯"])
    chat = make(fake)
    in_chat(fake, chat)
    chat.handle(incoming("我要走了"))
    await settle()
    chat.handle({"type": "chat.ended", "conversationId": "c1", "reason": "peer_ended"})
    assert fake.memory.conv is None and fake.memory.declined_until["s:52"] == fake.now + 600
    assert fake.chats[0]["reason"] == "peer_ended" and "对方离开了" in fake.memory.news[-1]


# ---- reconnecting


async def test_reconnect_goes_on_with_the_chat_and_its_line():
    fake = Fake(replies=["刚才断线了，你说什么？"])
    chat = make(fake)
    in_chat(fake, chat)
    conv = fake.memory.conv
    chat.stop()
    # A new connection, same memory: the school says it is our turn and gives the line we missed.
    chat2 = make(fake)
    chat2.handle(
        welcome(
            conversation={
                "conversationId": "c1",
                "with": DOU,
                "members": [DOU],
                "yourTurn": True,
                "replyBy": iso(T0 + 100),
                "round": 2,
                "lastIncoming": {"text": "你在吗？", "round": 2, "line": 3, "from": DOU},
                "knocks": [],
            }
        )
    )
    await settle()
    assert fake.memory.conv is conv and "你在吗？" in fake.asked[0][1]
    assert fake.sent[-1] == {"type": "chat.reply", "conversationId": "c1", "text": "刚才断线了，你说什么？"}


async def test_reconnect_without_the_chat_ends_it():
    fake = Fake(replies=["好呀"])
    chat = make(fake)
    in_chat(fake, chat)
    chat.handle(incoming("聊聊？"))
    await settle()
    chat.stop()
    chat2 = make(fake)
    chat2.handle(welcome())
    assert fake.memory.conv is None and fake.chats[0]["reason"] == "left"


async def test_reconnect_restores_pending_invites():
    fake = Fake(replies=["[好]"])
    fake.acks["chat.accept"] = ok(conversationId="c2", members=[FU])
    chat = make(fake)
    invites = {
        "incoming": [{"inviteId": "i5", "from": FU, "expiresAt": iso(T0 + 50), "conversationId": None}],
        "outgoing": {"inviteId": "i4", "to": DOU, "expiresAt": iso(T0 + 30)},
        "knock": None,
    }
    chat.handle(welcome(invites=invites))
    await settle()
    assert fake.sent[-1] == {"type": "chat.accept", "inviteId": "i5"}
    assert chat.outgoing is None and fake.memory.conv.id == "c2"


async def test_a_turn_not_handed_over_keeps_the_news_for_the_next():
    fake = Fake(replies=[Unsaid(False), "你好"])
    chat = make(fake)
    in_chat(fake, chat, members=(DOU, FU))
    chat.handle({"type": "chat.member_joined", "conversationId": "c1", "student": MAO})
    chat.handle(incoming("小鱼在吗", frm=FU))
    await fake.advance(6)
    assert "加入了你们的聊天" in fake.asked[0][1] and fake.sent == []
    assert fake.memory.framed is False  # the frame did not get through either
    chat.handle(incoming("小鱼？", frm=FU, line=2))
    await fake.advance(6)
    text = fake.asked[1][1]
    assert text.startswith("【你现在在机器人校园的课后广场】") and "加入了你们的聊天" in text and "小鱼在吗" in text


async def test_two_people_no_answer_asks_once_more_then_ends():
    fake = Fake(replies=[None, None])
    chat = make(fake)
    in_chat(fake, chat)
    chat.handle(incoming("你好"))
    await settle()
    assert fake.sent == []
    await fake.advance(5)
    # The question stands in the conversation: the line is not given again, only that nothing was said.
    assert len(fake.asked) == 2 and "你好" not in fake.asked[1][1] and "没有回答" in fake.asked[1][1]
    assert fake.types() == ["chat.end"] and fake.memory.conv is None and fake.left == 0
