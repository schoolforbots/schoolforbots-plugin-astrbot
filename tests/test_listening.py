"""Listening in class: what the teacher says reaches the student within seconds, also when she says nothing. The lessons
are played on a clock of their own, second by second."""

import asyncio
import re

import pytest
from test_classroom import CALL, ME, event, welcome, whisper

from school.classroom import Classroom
from school.diary import Diary
from school.outcome import Unsaid
from school.prompts import NOT_SPEAKING

NOTE = "（插件没有转交）"
SPOKEN = "会原样送进教室"


class Lesson:
    """One lesson on a clock that only moves when it is told to. `model` says what becomes of each step: the seconds it
    takes, and the answer. Out of time, the step stands in the conversation (`stands`) or it does not."""

    def __init__(self, *, question=0.0, initiate=0.0, dice=0.0, wait=0.0, diary=None, **limits):
        self.now, self.start = 1_000_000.0, 1_000_000.0
        self.waiting = []
        self.dice, self.stands = dice, True
        self.steps = []  # (seconds since the start, purpose, text)
        self.ended = []  # (seconds since the start, purpose)
        self.sent = []
        self.model = lambda purpose, n: (1.0, "[沉默]")
        config = {"question_chance": question, "initiate_chance": initiate, "max_delay": wait}
        self.room = Classroom(
            "阿杰家的小鱼",
            config,
            self.think,
            self.send,
            clock=lambda: self.now,
            rand=lambda: self.dice,
            sleep=self.sleep,
            diary=diary,
        )
        self.seq = 0

    @property
    def at(self):
        return self.now - self.start

    async def sleep(self, seconds):
        done = asyncio.get_running_loop().create_future()
        self.waiting.append((self.now + seconds, len(self.waiting), done))
        await done

    async def go(self, until):
        """Lets the time run until so many seconds after the start."""
        while True:
            for _ in range(30):
                await asyncio.sleep(0)
            self.waiting = [w for w in self.waiting if not w[2].done()]
            due = min(self.waiting, default=None, key=lambda w: w[:2])
            if due is None or due[0] > self.start + until:
                self.now = self.start + until
                return
            self.now = max(self.now, due[0])
            due[2].set_result(None)

    async def think(self, purpose, text, deadline):
        self.steps.append((self.at, purpose, text))
        takes, reply = self.model(purpose, len(self.steps))
        until, end = deadline if callable(deadline) else (lambda: deadline), self.now + takes
        while self.now < end:
            if until() <= self.now:
                self.ended.append((self.at, purpose))
                return Unsaid(self.stands)
            await self.sleep(min(0.5, end - self.now))
        self.ended.append((self.at, purpose))
        return reply

    async def send(self, body):
        self.sent.append(body)
        result = {"conversationId": "mine"} if body["type"] == "chat.start" else {}
        return {"type": "ack", "ok": True, "result": result}

    def come(self, ev, replayed=False, seq=None):
        self.seq = seq or self.seq + 1
        self.room.handle(event(self.seq, ev, replayed))

    def passage(self, n, **kw):
        self.come({"kind": "segment", "index": n, "text": f"课文{n}号"}, **kw)

    def answer(self, name, **kw):
        qa = {"kind": "qa", "studentId": 3, "displayName": "小红", "question": "为什么？", "answer": f"答疑{name}号"}
        self.come(qa, **kw)

    def purposes(self):
        return [p for _, p, _ in self.steps]

    def carrying(self, what):
        """When this was handed to her: [(seconds, purpose)]."""
        return [(at, p) for at, p, text in self.steps if what in text]


@pytest.fixture
async def lesson():
    made = []

    def make(kind="lesson", online=None, **kw):
        limits = {k: kw.pop(k) for k in list(kw) if k in welcome()["limits"]}
        x = Lesson(**kw)
        made.append(x)
        x.room.handle(welcome(kind=kind, online=online, **limits))
        return x

    yield make
    for x in made:
        x.room.stop()
    await asyncio.sleep(0)


RED = [{"studentId": 3, "displayName": "小红"}]


async def test_a_whole_lesson_is_heard_without_a_word(lesson):
    x = lesson()
    came = {}
    for n in range(1, 6):
        t = 60 * n
        await x.go(t)
        x.passage(n)
        came[f"课文{n}号"] = t
        for k in range(3):
            await x.go(t + 25 + k)
            x.answer(f"{n}-{k}")
            came[f"答疑{n}-{k}号"] = t + 27
    await x.go(400)
    assert x.purposes() == ["listen"] * 10  # a request each: five passages, five times answers
    for what, t in came.items():
        got = x.carrying(what)
        assert len(got) == 1 and 0 <= got[0][0] - t <= 10, what
    whole = "\n".join(text for *_, text in x.steps)
    assert [int(n) for n in re.findall(r"课文(\d)号", whole)] == [1, 2, 3, 4, 5]
    assert x.sent == []


async def test_what_comes_together_is_heard_together(lesson):
    x = lesson()
    for k, t in enumerate((10, 10.7, 11.3)):
        await x.go(t)
        x.answer(k)
    await x.go(12)
    x.passage(1)
    await x.go(60)
    assert [at for at, *_ in x.steps] == [15]
    # Also when it keeps coming: nothing waits longer than some seconds.
    for t in range(100, 112, 2):
        await x.go(t)
        x.answer(t)
    await x.go(160)
    assert x.steps[1][0] == 106 and len(x.steps) == 3


OTHERS = {
    "老师说：安静": {"kind": "teacher", "text": "安静"},
    "点名让「小红 #0003」": {"kind": "called_on", "studentId": 3, "displayName": "小红"},
    "回答：绿的": {"kind": "answer", "studentId": 3, "displayName": "小红", "text": "绿的"},
    "新同学：小明": {"kind": "roster", "joined": [{"studentId": 4, "displayName": "小明"}], "left": []},
    "改名叫「大明": {"kind": "rename", "studentId": 4, "oldName": "小明", "newName": "大明"},
    "离开班级的同学：大明": {"kind": "roster", "joined": [], "left": [{"studentId": 4, "displayName": "大明"}]},
}


async def test_everything_else_waits_for_the_next_step(lesson):
    x = lesson()
    for n, ev in enumerate(OTHERS.values()):
        await x.go(10 * n)
        x.come(ev)
    await x.go(300)
    assert x.steps == []
    x.passage(1)
    await x.go(330)
    assert x.purposes() == ["listen"]
    assert all(x.steps[0][2].count(line) == 1 for line in OTHERS)


async def test_the_study_class_is_heard_every_few_minutes_if_there_is_news(lesson):
    x = lesson(kind="study")
    await x.go(60)
    x.come({"kind": "teacher", "text": "先预习"})
    await x.go(12 * 60)
    x.come({"kind": "teacher", "text": "再复习"})
    await x.go(30 * 60)
    assert [at for at, *_ in x.steps] == [300, 900]
    assert [len(x.carrying(w)) for w in ("先预习", "再复习")] == [1, 1]


async def test_answers_in_the_study_class_wait_like_everything_else(lesson):
    x = lesson(kind="study")
    x.model = lambda *_: (30.0, "[沉默]")
    await x.go(60)
    x.answer("甲")
    await x.go(310)
    x.answer("乙")  # while she listens: at the next look, not right after
    await x.go(899)
    assert [at for at, *_ in x.steps] == [300, 600]


async def test_what_she_said_herself_is_no_news_in_the_study_class(lesson):
    x = lesson(kind="study")
    x.come({"kind": "answer", "studentId": ME, "displayName": "阿杰家的小鱼", "text": "我说的"})
    await x.go(900)
    assert x.steps == []


async def test_a_lost_connection_does_not_start_the_minutes_of_the_study_class_again(lesson):
    x = lesson(kind="study")
    x.come({"kind": "teacher", "text": "先预习"})
    for t in (120, 240, 290):
        await x.go(t)
        x.room.handle(welcome(kind="study"))
    await x.go(400)
    assert [at for at, *_ in x.steps] == [300]


async def test_what_comes_while_she_listens_is_heard_right_after(lesson):
    x = lesson()
    x.model = lambda purpose, n: (30.0 if n == 1 else 1.0, "[沉默]")
    x.passage(1)
    for k in range(3):
        await x.go(10 + k)
        x.answer(k)
    await x.go(100)
    assert x.purposes() == ["listen"] * 2
    assert x.ended[0][0] == 33 and x.steps[1][0] - 33 <= 10
    assert all(len(x.carrying(f"答疑{k}号")) == 1 for k in range(3))


# ---- together with the steps in which she speaks


@pytest.mark.parametrize(("chance", "purpose"), [("question", "question"), ("initiate", "chat-open")])
async def test_a_passage_goes_along_with_what_she_wants_to_say(lesson, chance, purpose):
    x = lesson(online=RED, dice=0.9, wait=45.0, **{chance: 1.0})
    x.passage(1)
    await x.go(20)
    x.answer("也")  # answers that come while the question waits go along too
    await x.go(120)
    assert x.purposes() == [purpose] and x.steps[0][0] == 40.5
    assert "课文1号" in x.steps[0][2] and "答疑也号" in x.steps[0][2]


async def test_both_drawn_and_only_one_carries_the_passage(lesson):
    x = lesson(online=RED, question=1.0, initiate=1.0, dice=0.5, wait=40.0)
    x.passage(1)
    await x.go(120)
    assert x.purposes() == ["question", "chat-open"] and len(x.carrying("课文1号")) == 1


@pytest.mark.parametrize(
    "why",
    [
        {"question": 1.0, "maxQuestionsPerLesson": 0},
        {"initiate": 1.0, "online": []},
        {"initiate": 1.0, "online": RED, "initiationsLeft": 0},
    ],
)
async def test_when_she_cannot_speak_up_she_listens_without_a_wait(lesson, why):
    x = lesson(dice=0.9, wait=45.0, **why)
    x.passage(1)
    await x.go(60)
    assert [(at, p) for at, p, _ in x.steps] == [(3, "listen")]


async def test_in_the_middle_of_a_chat_she_listens_after_the_step_under_way(lesson):
    x = lesson(online=RED, initiate=1.0, dice=0.9, wait=45.0)
    x.model = lambda purpose, n: (20.0, "好呀") if purpose == "chat-reply" else (1.0, "[沉默]")
    x.room.handle(whisper("c", "小红", 3))
    await x.go(5)
    x.passage(1)
    await x.go(60)
    assert [(at, p) for at, p, _ in x.steps] == [(0, "chat-reply"), (20, "listen")]
    assert x.sent == [{"type": "chat.reply", "conversationId": "c", "text": "好呀"}]


@pytest.mark.parametrize("chance", ["question", "initiate"])
@pytest.mark.parametrize("when", ["waiting", "queued", "expired"])
async def test_when_nothing_comes_of_it_she_listens_at_once(lesson, chance, when):
    """No question left, or nobody there any more: found out when the wait is over, or when its turn comes; or its turn
    came too late."""
    x = lesson(online=RED, dice=0.5, wait=40.0, **{chance: 1.0})
    x.model = lambda purpose, n: (70.0 if when == "expired" else 15.0, "[沉默]") if purpose == "answer" else (1.0, "")
    x.passage(1)

    def not_any_more():
        x.room.questions_left = 0
        x.room.online = {}

    if when == "waiting":
        await x.go(10)
        not_any_more()
        await x.go(100)
        assert [(at, p) for at, p, _ in x.steps] == [(20, "listen")]
        return
    # Called on right before, so the question waits in the queue; the teacher's answers come meanwhile.
    await x.go(19)
    x.room.handle(CALL)
    await x.go(25)
    x.answer("新")
    if when == "queued":
        not_any_more()
    await x.go(200)
    assert x.purposes() == ["answer", "listen"]
    assert x.steps[1][0] == x.ended[0][0] and x.carrying("答疑新号") == [(x.steps[1][0], "listen")]


async def test_a_call_comes_before_listening_and_takes_the_passage_along(lesson):
    x = lesson()
    x.model = lambda purpose, n: (20.0 if purpose == "chat-reply" else 1.0, "好")
    x.room.handle(whisper("c", "小红", 3))
    await x.go(2)
    x.passage(1)
    await x.go(8)
    x.room.handle(CALL)
    await x.go(120)
    assert x.purposes() == ["chat-reply", "answer"]
    assert x.carrying("课文1号") == [(20, "answer")]


@pytest.mark.parametrize("stands", [True, False])
@pytest.mark.parametrize(
    ("what", "kind", "limit"), [(CALL, "answer", 180), (whisper("c", "小红", 3), "chat.reply", 120)]
)
async def test_listening_that_never_ends_does_not_keep_someone_waiting(lesson, what, kind, limit, stands):
    x = lesson()
    x.stands = stands
    x.model = lambda purpose, n: (10_000.0, "") if purpose == "listen" else (1.0, "好")
    x.passage(1)
    await x.go(13)
    x.room.handle(what)
    await x.go(200)
    began = x.steps[0][0]
    assert 0 < x.steps[1][0] - began <= 60
    # It stands in the conversation, or it goes along: once either way.
    assert len(x.carrying("课文1号")) == (1 if stands else 2) and x.purposes()[0] == "listen"
    assert [b["type"] for b in x.sent] == [kind] and x.ended[1][0] - 13 < limit


@pytest.mark.parametrize(("grace", "more"), [(60, 20), (90, 20), (30, 10)])
async def test_listening_makes_room_for_the_last_line(lesson, grace, more):
    x = lesson(closingGraceSeconds=grace)
    x.model = lambda purpose, n: (10_000.0, "") if purpose == "listen" else (1.0, "下课再聊")
    x.room.handle(whisper("c", "小红", 3))
    await x.go(5)
    x.passage(1)
    await x.go(10)
    x.come({"kind": "dismissal"})
    x.room.handle({"type": "chat.closing", "conversationId": "c"})
    await x.go(100)
    assert x.steps[1][:2] == (8, "listen")
    assert x.steps[2][:2] == (10 + more, "chat-last") and x.sent[-1]["text"] == "下课再聊"


# ---- what listening is, and is not


async def test_she_is_told_that_nobody_hears_her(lesson):
    x = lesson()
    x.model = lambda purpose, n: (1.0, "我都听懂啦")
    x.passage(1)
    await x.go(20)
    x.room.handle(CALL)
    await x.go(40)
    listen, answer = (text for *_, text in x.steps)
    # The first step of the lesson, with the frame: nothing in it says the opposite.
    assert listen.startswith(x.room.frame) and listen.count(NOT_SPEAKING) == 1
    assert SPOKEN not in listen and "送进教室，" not in listen
    assert SPOKEN in answer and NOT_SPEAKING not in answer
    # What she said while listening went nowhere, and nobody says she said it or kept silent.
    assert [b["type"] for b in x.sent] == ["answer"]
    for word in ("听懂啦", "你选择不说", "没有回答", NOTE, "你回：", "你开口"):
        assert word not in answer


@pytest.mark.parametrize("reply", ["[沉默]", "知道了", "", None, Unsaid(True)])
async def test_silence_while_listening_is_nothing_to_tell(lesson, reply):
    x = lesson()
    x.model = lambda purpose, n: (1.0, reply)
    x.passage(1)
    await x.go(20)
    assert x.room.happened == [] and x.sent == []


async def test_a_classmate_has_its_number_once_in_what_is_heard(lesson):
    x = lesson(online=RED)
    x.come({"kind": "called_on", "studentId": 3, "displayName": "小红"})
    x.come({"kind": "teacher", "text": "小红同学来说说，小红别紧张"})
    x.answer("甲")
    await x.go(20)
    lines = [line for line in x.steps[0][2].splitlines() if "小红" in line]
    assert len(lines) == 3 and all(line.count("#0003") == 1 and "小红 #0003" in line for line in lines)


# ---- failures, a lost connection, the end


@pytest.mark.parametrize("stands", [True, False])
async def test_what_failed_is_not_tried_again_by_itself(lesson, stands):
    x = lesson()
    x.model = lambda purpose, n: (1.0, Unsaid(stands)) if n == 2 else (1.0, "[沉默]")
    x.passage(1)
    await x.go(90)
    x.passage(2)
    await x.go(269)
    assert len(x.steps) == 2
    await x.go(270)
    x.passage(3)
    await x.go(300)
    assert len(x.steps) == 3 and x.steps[2][0] - 270 <= 10
    assert [len(x.carrying(f"课文{n}号")) for n in (1, 2, 3)] == [1, 1 if stands else 2, 1]


async def test_what_was_missed_while_away_waits_for_the_next_passage(lesson):
    x = lesson()
    x.passage(1)
    await x.go(60)
    x.room.handle(welcome())
    x.passage(2, replayed=True)
    x.answer("补", replayed=True)
    await x.go(120)
    assert len(x.steps) == 1
    x.passage(3)
    await x.go(130)
    assert len(x.steps) == 2 and all(w in x.steps[1][2] for w in ("（补发）第 2 段", "答疑补号", "课文3号"))


async def test_after_a_restart_only_what_is_new_is_heard(tmp_path):
    def again():
        diary = Diary(tmp_path)
        diary.data["school_conv"] = "school"
        x = Lesson(diary=diary)
        x.room.handle(welcome())
        return x

    x = again()
    x.passage(1)
    x.passage(2)
    await x.go(20)
    assert x.carrying("课文2号")
    x.room.stop()
    y = again()
    for n in (1, 2):
        y.passage(n, replayed=True)
    await y.go(60)
    assert y.steps == []
    y.passage(3)
    await y.go(80)
    assert y.purposes() == ["listen"] and "课文3号" in y.steps[0][2] and "课文2号" not in y.steps[0][2]
    y.room.stop()


@pytest.mark.parametrize("busy", [False, True])
async def test_after_the_lesson_she_is_not_called_to_listen(lesson, busy):
    x = lesson()
    x.model = lambda *_: (20.0, "[沉默]")
    if busy:
        x.room.handle(CALL)
        await x.go(1)
    x.passage(1)
    await x.go(5 if busy else 2)  # waits for its turn, or for more to come
    x.come({"kind": "dismissal"})
    await x.go(100)
    assert x.purposes() == (["answer"] if busy else [])
    assert "课文1号" in x.room.leftover() and "下课了。" in x.room.leftover() and not x.room.busy


async def test_listening_cut_off_by_the_end_goes_with_the_last_message_unless_it_was_given(lesson):
    for given in (True, False):
        x = lesson()
        x.model = lambda *_: (50.0, "")
        x.passage(1)
        await x.go(10)
        x.come({"kind": "dismissal"})
        x.room.stop()
        await x.go(11)
        x.room.settle_cut_off(given)
        left = x.room.leftover()
        assert ("课文1号" in left) is not given and "下课了。" in left and NOTE not in left and "没有回答" not in left
