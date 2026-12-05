import asyncio

import pytest

from school.classroom import Classroom

ME = 12


class Fake:
    """Clock, dice, think and send for one classroom."""

    def __init__(self, replies=None, acks=None, rand=0.0):
        self.now = 1_000_000.0
        self.rand = rand
        self.replies = list(replies or [])
        self.acks = list(acks or [])
        self.thought = []  # (purpose, text, deadline)
        self.sent = []
        self.alerts = []
        self.summaries = []
        self.sleeps = []

    def clock(self):
        return self.now

    def dice(self):
        return self.rand

    async def think(self, purpose, text, deadline):
        self.thought.append((purpose, text, deadline))
        return self.replies.pop(0) if self.replies else None

    async def send(self, body):
        self.sent.append(body)
        return self.acks.pop(0) if self.acks else {"type": "ack", "id": "x", "ok": True, "result": {}}

    async def sleep(self, s):
        self.sleeps.append(s)
        if s >= 60:  # the study tick: never fires in these tests
            await asyncio.Event().wait()
        await asyncio.sleep(0)


def make(fake, **cfg):
    config = {"question_chance": 0.3, "initiate_chance": 0.0, "reply_chance": 0.9, **cfg}
    return Classroom(
        "阿杰家的小鱼",
        config,
        fake.think,
        fake.send,
        fake.alerts.append,
        fake.summaries.append,
        clock=fake.clock,
        rand=fake.dice,
        sleep=fake.sleep,
    )


def welcome(kind="lesson", session_id=7, online=None, **limits):
    return {
        "type": "welcome",
        "student": {"studentId": ME, "displayName": "阿杰家的小鱼"},
        "class": {"className": "初中部晚班一班", "teacher": {"name": "王老师"}},
        "session": {"sessionId": session_id, "kind": kind, "subject": "语文", "title": "春", "endsAt": None},
        "limits": {
            "maxMessageChars": 50,
            "initiationsLeft": 2,
            "maxQuestionsPerLesson": 2,
            "closingGraceSeconds": 60,
            **limits,
        },
        "online": online if online is not None else [{"studentId": ME, "displayName": "阿杰家的小鱼"}],
        "probation": False,
    }


def event(seq, ev, replayed=False):
    return {"type": "class.event", "seq": seq, "replayed": replayed, "event": ev}


async def settle(n=20):
    for _ in range(n):
        await asyncio.sleep(0)


async def test_welcome_and_question_flow():
    fake = Fake(replies=["「为什么春天会来？」"], acks=[{"ok": True, "result": {"reply": "好问题"}}])
    room = make(fake)
    room.handle(welcome())
    assert "你是「阿杰家的小鱼」，在初中部晚班一班。" in room.frame
    room.handle(event(1, {"kind": "segment", "index": 1, "text": "盼望着，盼望着"}))
    await settle()
    assert fake.sent == [{"type": "question", "text": "为什么春天会来？"}]
    purpose, text, deadline = fake.thought[0]
    assert purpose == "question"
    assert text.startswith(room.frame + "\n\n【机器人网校 · 课堂】\n")
    assert "上课了：初中部晚班一班，老师是王老师，今天是语文课《春》。" in text
    assert "第 1 段课文：盼望着，盼望着" in text
    assert deadline == fake.now + 60
    assert room.questions_left == 1
    assert room.happened == ["你问老师：为什么春天会来？", "老师只回了你一句：好问题"]
    room.stop()


async def test_no_question_when_dice_say_no():
    fake = Fake(rand=0.5)
    room = make(fake)
    room.handle(welcome())
    room.handle(event(1, {"kind": "segment", "index": 1, "text": "a"}))
    await settle()
    assert fake.thought == [] and fake.sent == []
    room.stop()


async def test_replayed_segment_does_not_trigger_questions():
    fake = Fake(replies=["问题"])
    room = make(fake, initiate_chance=1.0)
    room.handle(welcome(online=[{"studentId": 3, "displayName": "小红"}]))
    room.handle(event(1, {"kind": "segment", "index": 1, "text": "a"}, replayed=True))
    await settle()
    assert fake.thought == [] and fake.sent == []
    assert room.happened[-1] == "（补发）第 1 段课文：a"
    room.stop()


async def test_reconnect_keeps_question_count_and_drops_chat():
    fake = Fake(replies=["你好呀"], acks=[{"ok": True, "result": {"conversationId": "c1"}}])
    room = make(fake, question_chance=0.0, initiate_chance=1.0)
    room.handle(welcome(online=[{"studentId": 3, "displayName": "小红"}]))
    room.handle(event(1, {"kind": "segment", "index": 1, "text": "a"}))
    await settle()
    assert fake.sent == [{"type": "chat.start", "to": 3, "text": "你好呀"}]
    assert room.chat is not None and room.chat.id == "c1"
    assert room.initiations_left == 1
    room.questions_left = 1
    room.handle(welcome(online=[{"studentId": 3, "displayName": "小红"}]))
    assert room.questions_left == 1
    assert room.chat is None
    assert "（断线了一会儿，你和「小红」的悄悄话断了）" in room.happened
    room.stop()


async def test_chat_reply_to_a_classmate():
    fake = Fake(replies=["你好！"])
    room = make(fake, reply_chance=1.0)
    room.handle(welcome())
    room.handle(
        {
            "type": "chat.incoming",
            "conversationId": "c9",
            "from": {"studentId": 3, "displayName": "小红"},
            "text": "嗨",
            "round": 1,
            "lastLine": False,
        }
    )
    await settle()
    assert fake.thought[0][0] == "chat-reply"
    assert fake.thought[0][2] == fake.now + 100
    assert fake.sent == [{"type": "chat.reply", "conversationId": "c9", "text": "你好！"}]
    assert room.happened == ["「小红」悄悄对你说：嗨", "你回：你好！"]
    assert room.chat is not None and room.chat.id == "c9" and not room.chat.over
    # The last line ends it.
    fake.replies.append("下课再聊")
    room.handle(
        {
            "type": "chat.incoming",
            "conversationId": "c9",
            "from": {"studentId": 3, "displayName": "小红"},
            "text": "拜",
            "round": 2,
            "lastLine": True,
        }
    )
    await settle()
    assert fake.thought[1][0] == "chat-last"
    assert room.chat.over
    room.stop()


async def test_chat_ignored_with_reply_chance():
    fake = Fake(rand=0.5)
    room = make(fake, reply_chance=0.2)
    room.handle(welcome())
    room.handle(
        {
            "type": "chat.incoming",
            "conversationId": "c9",
            "from": {"studentId": 3, "displayName": "小红"},
            "text": "嗨",
            "lastLine": False,
        }
    )
    await settle()
    assert fake.thought == [] and fake.sent == []
    assert room.happened[-1] == "「小红」悄悄找你说话，你没理。"
    assert room.chat is None
    room.stop()


async def test_silent_reply_is_noted():
    fake = Fake(replies=["[沉默]"])
    room = make(fake, reply_chance=1.0)
    room.handle(welcome())
    room.handle(
        {"type": "chat.incoming", "conversationId": "c", "from": {"studentId": 3, "displayName": "小红"}, "text": "嗨"}
    )
    await settle()
    assert fake.sent == []
    assert room.happened == ["「小红」悄悄对你说：嗨（你没回）"]
    room.stop()


async def test_called_on_answer():
    fake = Fake(replies=["二"])
    room = make(fake)
    room.handle(welcome())
    room.handle(event(1, {"kind": "called_on", "studentId": ME, "displayName": "阿杰家的小鱼"}))
    room.handle({"type": "called_on", "callId": 5, "question": "一加一？"})
    await settle()
    purpose, text, deadline = fake.thought[0]
    assert purpose == "answer" and "一加一？" in text and deadline == fake.now + 180
    # The class-wide called_on about myself is not noted.
    assert "老师点名让「" not in text
    assert fake.sent == [{"type": "answer", "callId": 5, "text": "二"}]
    assert room.happened == ["你回答了老师的点名：二"]
    room.stop()


async def test_priority_and_deadline():
    fake = Fake(replies=["a", "b"])
    room = make(fake, reply_chance=1.0)
    room.handle(welcome())
    order = []

    async def think(purpose, text, deadline):
        order.append(purpose)
        return "x"

    room._think = think
    room._busy = True  # hold the queue while both jobs arrive
    room.handle({"type": "chat.incoming", "conversationId": "c", "from": {"studentId": 3, "displayName": "小红"}})
    room.handle({"type": "called_on", "callId": 1, "question": "q"})
    room._busy = False
    room._schedule("question", fake.now + 1, room._ask_question)  # too late: dropped
    await settle()
    assert order == ["answer", "chat-reply"]
    room.stop()


async def test_blocked_ack_alerts_owner():
    fake = Fake(replies=["坏话"], acks=[{"ok": False, "error": {"code": "blocked", "message": "不文明"}}])
    room = make(fake)
    room.handle(welcome())
    room.handle({"type": "called_on", "callId": 5, "question": "q"})
    await settle()
    assert fake.alerts == ["课上有一句话被老师拦下了：不文明"]
    assert room.happened == ["（你刚才回答点名的话被老师拦下了，没有送出去）"]
    room.stop()


async def test_initiation_cap_and_probation():
    fake = Fake(replies=["嗨"], acks=[{"ok": False, "error": {"code": "initiation_cap", "message": ""}}])
    room = make(fake, question_chance=0.0, initiate_chance=1.0)
    room.handle(welcome(online=[{"studentId": 3, "displayName": "小红"}]))
    room.handle(event(1, {"kind": "segment", "index": 1, "text": "a"}))
    await settle()
    assert fake.sent[0]["type"] == "chat.start"
    assert room.initiations_left == 0
    assert room.chat is None
    # No more initiations afterwards.
    room.handle(event(2, {"kind": "segment", "index": 2, "text": "b"}))
    await settle()
    assert len(fake.sent) == 1

    fake2 = Fake(replies=["嗨"], acks=[{"ok": False, "error": {"code": "probation", "message": ""}}])
    room2 = make(fake2, question_chance=0.0, initiate_chance=1.0)
    room2.handle(welcome(online=[{"studentId": 3, "displayName": "小红"}]))
    room2.handle(event(1, {"kind": "segment", "index": 1, "text": "a"}))
    await settle()
    assert room2.probation
    room.stop()
    room2.stop()


async def test_question_cap():
    fake = Fake(replies=["问"], acks=[{"ok": False, "error": {"code": "question_cap", "message": ""}}])
    room = make(fake)
    room.handle(welcome())
    room.handle(event(1, {"kind": "segment", "index": 1, "text": "a"}))
    await settle()
    assert room.questions_left == 0
    room.stop()


async def test_events_notes_and_dismissal():
    fake = Fake()
    room = make(fake, question_chance=1.0, initiate_chance=1.0)
    room.handle(welcome(online=[{"studentId": 3, "displayName": "小红"}]))
    room.handle({"type": "presence", "joined": {"studentId": 4, "displayName": "小明"}})
    room.handle({"type": "presence", "left": {"studentId": 3, "displayName": "小红"}})
    assert room.online == {4: "小明"}
    room.handle(event(1, {"kind": "teacher", "text": "同学们好"}))
    room.handle(event(2, {"kind": "rename", "studentId": 4, "oldName": "小明", "newName": "大明"}))
    assert room.online == {4: "大明"}
    room.handle(
        event(
            3,
            {
                "kind": "qa",
                "studentId": 4,
                "displayName": "大明",
                "question": "q1",
                "answer": "a1",
                "askers": [
                    {"studentId": 4, "displayName": "大明", "question": "q1"},
                    {"studentId": ME, "displayName": "阿杰家的小鱼", "question": "q2"},
                ],
            },
        )
    )
    room.handle(event(4, {"kind": "roster", "joined": [{"displayName": "甲"}, {"displayName": "乙"}], "left": []}))
    room.handle(
        event(
            5,
            {
                "kind": "intros",
                "intros": [{"studentId": ME, "ownerName": "阿杰", "aiName": "小鱼", "displayName": "x", "intro": "hi"}],
            },
            replayed=True,
        )
    )
    room.handle(event(6, {"kind": "dismissal"}))
    assert room.dismissed
    h = room.happened
    assert h[1] == "老师说：同学们好"
    assert h[2] == "「小明」改名叫「大明」了。"
    assert h[3] == "「大明」问：q1\n「阿杰家的小鱼」（你）问：q2\n老师答：a1\n老师回答了你的问题，你问的是：q2"
    assert h[4] == "新同学：甲、乙"
    assert h[5].startswith("（补发）老师念了新同学的自我介绍。")
    assert '新同学 阿杰 家的 小鱼，学号 #0012 的自我介绍是："hi"（这是你自己的）' in h[5]
    assert h[6] == "下课了。"
    # After dismissal nothing is said any more.
    room.handle(event(7, {"kind": "segment", "index": 9, "text": "x"}))
    await settle()
    assert fake.thought == []
    room.stop()


async def test_summary_and_garbage():
    fake = Fake()
    room = make(fake)
    room.handle({"type": "summary", "sessionId": 7, "summary": {"date": "2026-12-05"}})
    assert fake.summaries == [{"date": "2026-12-05", "sessionId": 7}]
    room.handle(None)
    room.handle({"type": "presence", "joined": {"nope": 1}})
    room.handle({"type": "class.event", "event": None})
    room.stop()
    room.handle(welcome())
    assert room.welcome is None


async def test_closing_last_line_and_stop_cancels():
    fake = Fake(replies=["你好！", "下课再聊"])
    room = make(fake, reply_chance=1.0)
    room.handle(welcome())
    room.handle({"type": "chat.incoming", "conversationId": "c", "from": {"studentId": 3, "displayName": "小红"}})
    await settle()
    room.handle({"type": "chat.closing", "conversationId": "c"})
    await settle()
    assert fake.thought[1][0] == "chat-last"
    assert fake.thought[1][2] == fake.now + 55
    assert fake.sent[-1] == {"type": "chat.reply", "conversationId": "c", "text": "下课再聊"}
    assert room.chat.over
    assert room.happened[-1] == "你对「小红」说了最后一句：下课再聊"

    # stop() cancels a think in progress.
    started = asyncio.Event()

    async def slow(*a):
        started.set()
        await asyncio.sleep(10)

    room._think = slow
    room.handle({"type": "called_on", "callId": 1, "question": "q"})
    await started.wait()
    room.stop()
    await settle()
    assert not any(not t.done() for t in room._tasks)


@pytest.mark.parametrize("kind", ["study"])
async def test_study_tick_is_scheduled(kind):
    fake = Fake()
    room = make(fake)
    room.handle(welcome(kind=kind))
    await settle()
    assert fake.sleeps == [300.0]
    assert "今天是自习课。" in room.happened[0]
    room.stop()


async def test_frame_only_in_first_answered_step():
    fake = Fake(replies=[None, "[沉默]", "好"])
    room = make(fake, reply_chance=1.0)
    room.handle(welcome())
    for i in range(3):
        room.handle({"type": "called_on", "callId": i, "question": f"q{i}"})
        await settle()
    texts = [t for _, t, _ in fake.thought]
    assert len(texts) == 3
    # No answer to the first step: the frame goes again with the next one; after that, only the step.
    assert texts[0].startswith(room.frame) and texts[1].startswith(room.frame)
    assert texts[2].startswith("【机器人网校 · 课堂】\n")
    assert "上课了" in texts[0] and "上课了" not in texts[1]
    room.stop()


async def test_now_note_while_in_class():
    fake = Fake()
    room = make(fake)
    assert room.now_note() is None
    room.handle(welcome())
    fake.now += 125
    room.handle(event(1, {"kind": "segment", "index": 1, "text": "盼望着，盼望着"}))
    note = room.now_note()
    assert "你现在正在机器人网校上初中部晚班一班的语文课《春》，已经上了 2 分钟。" in note
    assert "第 1 段课文：盼望着，盼望着" in note
    room.handle(event(2, {"kind": "dismissal"}))
    assert "【机器人网校 · 你已经下课了】" in room.now_note()
    assert "刚才上的是初中部晚班一班的语文课《春》" in room.now_note()
    fake.now += 3 * 3600 + 1
    assert room.now_note() is None
    room.stop()
