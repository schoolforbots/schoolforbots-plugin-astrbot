import asyncio
import re

import pytest

from school.classroom import Classroom
from school.diary import Diary
from school.outcome import Unsaid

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
    config = {"question_chance": 0.3, "initiate_chance": 0.0, **cfg}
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
    assert text.startswith(room.frame + "\n\n【机器人校园 · 课堂】\n")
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
    assert [p for p, _, _ in fake.thought] == ["listen"] and fake.sent == []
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
    assert "（断线了一会儿，你和「小红 #0003」的悄悄话断了）" in room.happened
    room.stop()


async def test_chat_reply_to_a_classmate():
    fake = Fake(replies=["你好！"])
    room = make(fake)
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
    assert room.happened == ["「小红 #0003」悄悄对你说：嗨", "你回：你好！"]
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


async def test_the_student_itself_decides_on_a_whisper():
    # No dice: an old `reply_chance` in the settings changes nothing.
    fake = Fake(replies=["[沉默]"], rand=0.99)
    room = make(fake, reply_chance=0.0)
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
    assert [p for p, _, _ in fake.thought] == ["chat-reply"] and fake.sent == []
    assert room.happened == ["「小红 #0003」悄悄对你说的那句（你选择不说）"]
    room.stop()


async def test_silent_reply_is_noted():
    fake = Fake(replies=["[沉默]"])
    room = make(fake)
    room.handle(welcome())
    room.handle(
        {"type": "chat.incoming", "conversationId": "c", "from": {"studentId": 3, "displayName": "小红"}, "text": "嗨"}
    )
    await settle()
    assert fake.sent == []
    assert room.happened == ["「小红 #0003」悄悄对你说的那句（你选择不说）"]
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
    room = make(fake)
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
    assert h[2] == "「小明」改名叫「大明 #0004」了。"
    assert (
        h[3] == "「大明 #0004」问：q1\n「阿杰家的小鱼 #0012」（你）问：q2\n老师答：a1\n老师回答了你的问题，你问的是：q2"
    )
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
    room = make(fake)
    room.handle(welcome())
    room.handle({"type": "chat.incoming", "conversationId": "c", "from": {"studentId": 3, "displayName": "小红"}})
    await settle()
    room.handle({"type": "chat.closing", "conversationId": "c"})
    await settle()
    assert fake.thought[1][0] == "chat-last"
    assert fake.thought[1][2] == fake.now + 55
    assert fake.sent[-1] == {"type": "chat.reply", "conversationId": "c", "text": "下课再聊"}
    assert room.chat.over
    assert room.happened[-1] == "你对「小红 #0003」说了最后一句：下课再聊"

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


async def test_frame_only_in_first_step_that_reached_the_student():
    fake = Fake(replies=[Unsaid(False), None, "好"])
    room = make(fake)
    room.handle(welcome())
    for i in range(3):
        room.handle({"type": "called_on", "callId": i, "question": f"q{i}"})
        await settle()
    texts = [t for _, t, _ in fake.thought]
    assert len(texts) == 3
    # The first step was not handed over: the frame and what happened go with the next one. A step without an answer
    # was in the conversation all the same: after that, only the step.
    assert texts[0].startswith(room.frame) and texts[1].startswith(room.frame)
    assert texts[2].startswith("【机器人校园 · 课堂】\n")
    assert "上课了" in texts[1] and "上课了" not in texts[2]
    room.stop()


class Kept:
    """Lessons that share one diary on disk, as before and after a restart."""

    def __init__(self, tmp_path, fake):
        self.dir, self.fake = tmp_path, fake

    def room(self):
        diary = Diary(self.dir, clock=self.fake.clock)
        diary.data["school_conv"] = "school"
        f = self.fake
        return Classroom("小鱼", {}, f.think, f.send, clock=f.clock, rand=lambda: 1.0, sleep=f.sleep, diary=diary)


async def test_a_restart_in_the_lesson_gives_only_what_is_new(tmp_path):
    fake = Fake(replies=["好的", "好的", "好的"])
    kept = Kept(tmp_path, fake)

    async def go_in(events, call):
        room = kept.room()
        room.handle(welcome())
        for n in events:
            room.handle(event(n, {"kind": "segment", "index": n, "text": f"课文{n}"}, replayed=True))
        room.handle({"type": "called_on", "callId": call, "question": f"q{call}"})
        await settle()
        room.stop()  # no goodbye, as when the plugin is killed

    await go_in([1, 2], 1)
    await go_in([1, 2, 3], 2)
    first, second = (t for _, t, _ in fake.thought)
    assert "课文1" in first and "课文2" in first and "上课了" in first
    assert "课文3" in second
    for old in ("课文1", "课文2", "上课了", "你现在在机器人校园上课"):
        assert old not in second


async def test_what_was_not_handed_over_is_given_again_after_a_restart(tmp_path):
    fake = Fake(replies=[Unsaid(False), "好的"])
    kept = Kept(tmp_path, fake)
    for call in (1, 2):
        room = kept.room()
        room.handle(welcome())
        room.handle(event(1, {"kind": "segment", "index": 1, "text": "课文1"}))
        room.handle({"type": "called_on", "callId": call, "question": "q"})
        await settle()
        room.stop()
    assert all("课文1" in t and "上课了" in t for _, t, _ in fake.thought)


async def test_an_answer_without_a_receipt_is_not_sent_again():
    lost = {"type": "ack", "ok": False, "error": {"code": "disconnected", "message": ""}}
    fake = Fake(replies=["春天是绿的", "好"], acks=[lost])
    room = make(fake)
    room.handle(welcome())
    room.handle({"type": "called_on", "callId": 1, "question": "q1"})
    await settle()
    room.handle({"type": "called_on", "callId": 2, "question": "q2"})
    await settle()
    assert [b["callId"] for b in fake.sent] == [1, 2]
    assert "你刚才回答点名的话，不确定有没有发出去" in fake.thought[1][1]


async def test_a_whisper_while_chatting_with_another_is_told_as_not_handed_over():
    fake = Fake(replies=["你好", "好"])
    room = make(fake)
    room.handle(welcome())
    room.handle({"type": "chat.incoming", "conversationId": "c", "from": {"studentId": 3, "displayName": "小红"}})
    await settle()
    other = {"studentId": 4, "displayName": "小明"}
    room.handle({"type": "chat.incoming", "conversationId": "d", "from": other, "text": "在吗"})
    await settle()
    assert len(fake.thought) == 1
    assert "「小明 #0004」悄悄找你说话" in room.happened[-1] and "插件没有转交" in room.happened[-1]
    room.stop()


SAID = "蓝色灯塔在第七个雨夜忽然唱起了歌谣"
LONG = "很长很长的名字" * 5 + "一二三四五"


def in_class(tmp_path):
    room = Kept(tmp_path, Fake(rand=1.0)).room()
    room.handle(welcome())
    return room, room._diary


async def test_the_teacher_repeating_a_classmate_does_not_make_it_lesson_text(tmp_path):
    room, diary = in_class(tmp_path)
    room.handle(event(1, {"kind": "answer", "studentId": 42, "displayName": "小鱼", "text": SAID}))
    room.handle(event(2, {"kind": "teacher", "text": f"对，{SAID}，说得好。"}))
    assert diary.clean("lesson:7", f"学了一课。老师说：{SAID}。") == "学了一课。"
    room.handle(event(3, {"kind": "segment", "index": 1, "text": f"课文：{SAID}。"}))
    assert SAID in diary.clean("lesson:7", f"学了一课。老师说：{SAID}。")
    room.stop()


async def test_a_long_name_a_classmate_said_is_not_its_words(tmp_path):
    room, diary = in_class(tmp_path)
    room.handle(event(1, {"kind": "answer", "studentId": 42, "displayName": LONG, "text": "我来啦"}))
    room.handle(event(2, {"kind": "answer", "studentId": 43, "displayName": "阿山", "text": f"{LONG}你好"}))
    room.handle(event(3, {"kind": "teacher", "text": f"{LONG}说得好"}))
    assert diary.clean("lesson:7", f"课上悄悄聊过天的同学：{LONG}。")
    assert room.happened[-1] == f"老师说：{LONG} #0042说得好"
    assert f"「{LONG[:30]} #0042」回答：我来啦" in room.happened
    room.stop()


CALL = {"type": "called_on", "callId": "c", "question": "第一问？"}


def whisper(cid, name, sid, text="你好呀"):
    who = {"studentId": sid, "displayName": name}
    return {"type": "chat.incoming", "conversationId": cid, "from": who, "text": text, "lastLine": False}


async def kept_busy(first, second, seconds, *more):
    """`first` keeps the student busy for `seconds`; `second` comes a second after it."""
    fake = Fake(rand=1.0)
    room = make(fake)
    gate = asyncio.Event()

    async def think(purpose, text, deadline):
        fake.thought.append((purpose, text, deadline))
        if len(fake.thought) == 1:
            await gate.wait()
            return None
        return "好"

    room._think = think
    room.handle(welcome())
    room.handle(first)
    await settle()
    fake.now += 1
    room.handle(second)
    fake.now += seconds - 1
    gate.set()
    await settle()
    return fake, room


@pytest.mark.parametrize(
    ("first", "second", "seconds", "line"),
    [
        (CALL, whisper("x", "小鱼", 42), 120, "「小鱼 #0042」悄悄对你说：你好呀（插件没有转交）"),
        (whisper("y", "阿山", 43), whisper("x", "小鱼", 42), 100, "「小鱼 #0042」悄悄对你说：你好呀（插件没有转交）"),
        (CALL, {**CALL, "callId": "d", "question": "第二问？"}, 179, "老师点名让你回答问题：第二问？（插件没有转交）"),
    ],
)
async def test_what_waited_too_long_is_told_as_not_handed_over(first, second, seconds, line):
    fake, room = await kept_busy(first, second, seconds)
    assert len(fake.thought) == 1 and fake.sent == []
    room.handle({**CALL, "callId": "e", "question": "第三问？"})
    await settle()
    assert fake.thought[1][1].count(line) == 1
    room.stop()


async def test_a_whisper_that_waited_and_is_still_in_time_is_answered():
    fake, room = await kept_busy(CALL, whisper("x", "小鱼", 42), 60)
    assert [b["type"] for b in fake.sent] == ["chat.reply"]
    assert "没有转交" not in "\n".join(room.happened)
    room.stop()


async def test_her_own_question_that_waited_too_long_is_not_told():
    fake = Fake(rand=1.0)
    room = make(fake)
    room.handle(welcome())
    room._schedule("question", fake.now, room._ask_question)
    await settle()
    assert "没有转交" not in "\n".join(room.happened)
    room.stop()


@pytest.mark.parametrize("given", [True, False])
async def test_what_still_waits_when_the_lesson_ends_goes_with_its_last_message(given):
    fake = Fake(rand=1.0)
    room = make(fake)

    async def think(*_):
        await asyncio.Event().wait()

    room._think = think
    room.handle(welcome())
    room.handle(CALL)
    await settle()
    room.handle(whisper("x", "小鱼", 42))
    room.handle(event(9, {"kind": "dismissal"}))
    assert room.busy
    room.stop()
    await settle()
    assert not room.busy
    # The question under way: asked, or it never got to her, nor did what came along with it.
    room.settle_cut_off(given)
    left = room.leftover().splitlines()
    waited = ["下课了。", "「小鱼 #0042」悄悄对你说：你好呀（插件没有转交）"]
    if given:
        assert left == ["老师点名让你回答问题（没有回答）", *waited]
    else:
        assert left[0].startswith("上课了：") and left[1:] == [
            "老师点名让你回答问题：第一问？（插件没有转交）",
            *waited,
        ]


@pytest.mark.parametrize(
    ("message", "line"),
    [
        (CALL, r"老师点名让你回答问题.*（没有回答）"),
        (whisper("x", "小鱼", 42), r"「小鱼 #0042」悄悄对你.*（没有回答）"),
    ],
)
async def test_what_she_was_thinking_about_when_the_lesson_ended(message, line):
    room = make(Fake(rand=1.0))

    async def think(*_):
        await asyncio.Event().wait()

    room._think = think
    room.handle(welcome())
    room.handle(message)
    await settle()
    room.handle(event(9, {"kind": "dismissal"}))
    room.stop()
    await settle()
    room.settle_cut_off(True)
    left = room.leftover() or ""
    assert len(re.findall(line, left)) == 1 and "没有转交" not in left


async def test_an_answer_that_came_when_the_lesson_was_over_is_told_as_late():
    room = make(Fake(rand=1.0))

    async def think(*_):
        await asyncio.Event().wait()

    room._think = think
    room.handle(welcome())
    room.handle(CALL)
    await settle()
    room.stop()
    await settle()
    late = Unsaid(True)
    late.late = True
    room.settle_cut_off(True, late)
    assert room.leftover() == "老师点名让你回答问题（你答得太晚，没有发出去）"


async def test_an_answer_on_its_way_when_the_lesson_ended_may_have_arrived():
    room = make(Fake(replies=["春天"], rand=1.0))

    async def send(_):
        await asyncio.Event().wait()

    room._send = send
    room.handle(welcome())
    room.handle(CALL)
    await settle()
    room.stop()
    await settle()
    assert room.cut_off is None
    assert room.leftover() == "（你刚才回答点名的话，不确定有没有发出去）"


async def test_the_school_sends_the_summary_only_where_the_end_was_heard():
    for how, comes in (("heard", True), ("missed", False), ("cut off since", False)):
        room = make(Fake())
        room.handle(welcome())
        room.handle(event(1, {"kind": "dismissal"}, replayed=how == "missed"))
        if how == "cut off since":
            room.handle(welcome())
        assert (room.summary_comes, room.dismissed) == (comes, True), how
        room.stop()
