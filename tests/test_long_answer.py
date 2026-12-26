"""The host lets one turn at a time into the owner's chat, and the student's steps at school wait in the same queue. So
a long answer to the owner keeps her from hearing the lesson for minutes: nothing is wrong then, nothing is lost, and
nothing is given twice. The lessons are played with the real session, on a loop whose time only moves when it waits."""

import asyncio
import re

import pytest
from test_classroom import event, welcome

from school.classroom import Classroom
from school.diary import Diary
from school.session import SchoolSession

QUIET = "[沉默]"
RED = [{"studentId": 3, "displayName": "小红"}]


class Loop(asyncio.SelectorEventLoop):
    """Its clock jumps to whatever comes next."""

    def __init__(self):
        super().__init__()
        self.at = 0.0
        select = self._selector.select

        def jump(timeout=None):
            self.at += max(0.0, timeout or 0.0)
            return select(0)

        self._selector.select = jump

    def time(self):
        return self.at


class OneAtATime:
    """A host with one queue for the owner's answers and the school's steps."""

    def __init__(self, model):
        self.queue = asyncio.Lock()
        self.model = model  # purpose -> (the seconds it takes, the answer)
        self.asked = []  # (when, purpose, text): what the model got
        self.history = set()
        self.tasks = []
        self.refusing = False
        self.unheeding = False  # neither begins a step nor says so
        self.takes = 0.0  # this long to begin a turn, also one nobody waits for any more
        self.answers = {}  # turns of the owner: None, or what the history says when they are over
        self.tries = []  # (when, turn) of what the school handed over
        self.slow_history = 0.0  # begun, but this long until it stands in the history and the model is asked
        self.why = None
        self.session = None

    def busy(self, seconds, known=True, recorded=True):
        """The owner is being answered; not `known`: something else keeps the chat busy, the plugin is not told; not
        `recorded`: the history never has its end."""

        async def answer():
            async with self.queue:
                turn = f"owner-{len(self.tasks)}"
                if known:
                    self.answers[turn] = None
                    await self.session.settle("home", turn)
                await asyncio.sleep(seconds)
                self.answers[turn] = True if recorded else None

        self.tasks.append(asyncio.ensure_future(answer()))

    def running(self, turn_id):
        """The host drops a turn that is over whenever it tidies up, which may be never."""
        return turn_id in self.answers

    async def result(self, conv, turn_id):
        assert conv == "home"
        return self.answers[turn_id]

    def closed(self):
        return self.why

    async def ready(self, wait=60.0):
        pass

    async def conversation(self):
        return "school"

    async def put(self, t):
        t.handle = {"stop": asyncio.Event(), "refused": self.refusing}
        self.tries.append((asyncio.get_running_loop().time(), t))
        if not (self.refusing or self.unheeding):
            self.tasks.append(asyncio.ensure_future(self._run(t)))

    async def _run(self, t):
        async with self.queue:
            await asyncio.sleep(self.takes)
            if not self.session.first(t.id):
                return
            stop = asyncio.ensure_future(t.handle["stop"].wait())
            if self.slow_history:
                await asyncio.wait({stop}, timeout=self.slow_history)
            if not stop.done():
                self.history.add(t.id)
                purpose = purpose_of(t.text)
                self.asked.append((asyncio.get_running_loop().time(), purpose, t.text))
                seconds, reply = self.model(purpose)
                await asyncio.wait({stop}, timeout=seconds)
            if stop.done():
                self.session.done(t.id, "cancelled", "")
            else:
                stop.cancel()
                self.session.done(t.id, "completed", reply)

    def refused(self, t):
        return t.handle["refused"]

    def stop(self, t):
        t.handle["stop"].set()

    async def handed(self, conv, turn_id):
        return turn_id in self.history


NOW = {
    "听课": "listen",
    "老师点名": "answer",
    "这一段讲完了": "question",
    "你可以找同学": "chat-open",
    "同学「": "chat-reply",
}


def purpose_of(text):
    now = text.rsplit("【现在】", 1)[1]
    return next(p for begin, p in NOW.items() if now.startswith(begin))


class Class:
    def __init__(self, tmp_path, *, kind="lesson", question=0.0, initiate=0.0, model=None):
        self.loop = asyncio.get_running_loop()
        self.alerts, self.sent, self.seq = [], [], 0
        speaks = {
            "listen": QUIET,
            "question": "为什么呀？",
            "answer": "我会",
            "chat-open": "在吗",
            "chat-reply": "在呀",
        }
        self.host = OneAtATime(model or (lambda purpose: (1.0, speaks[purpose])))
        clock = lambda: 1_000_000.0 + self.loop.time()  # noqa: E731
        diary = Diary(tmp_path)
        self.host.session = self.session = SchoolSession(self.host, diary, alert=self.alerts.append, clock=clock)
        self.config = {"question_chance": question, "initiate_chance": initiate, "max_delay": 0.0}
        self.room = Classroom(
            "小鱼", self.config, self.session.place("课上"), self.send, clock=clock, rand=lambda: 0.0, diary=diary
        )
        self.room.handle(welcome(kind=kind, online=RED))

    async def send(self, body):
        self.sent.append((self.loop.time(), body))
        return {"type": "ack", "ok": True, "result": {"conversationId": "mine"} if body["type"] == "chat.start" else {}}

    async def until(self, seconds):
        await asyncio.sleep(seconds - self.loop.time())

    def come(self, ev, replayed=False):
        self.seq += 1
        self.room.handle(event(self.seq, ev, replayed))

    def passage(self, n, replayed=False):
        self.come({"kind": "segment", "index": n, "text": f"课文{n}号"}, replayed)

    def answers(self, n):
        self.come({"kind": "qa", "studentId": 3, "displayName": "小红", "question": "为什么？", "answer": f"答疑{n}号"})

    def call(self, i):
        self.room.handle({"type": "called_on", "callId": i, "question": f"{i}的问题？"})

    def whisper(self, i):
        who = {"studentId": 3, "displayName": "小红"}
        self.room.handle({"type": "chat.incoming", "conversationId": i, "from": who, "text": f"{i}的悄悄话"})

    async def teach(self, start, end):
        """A passage a minute, and answers 25 seconds after each."""
        n = 0
        while start + 60 * n < end:
            await self.until(start + 60 * n)
            self.passage(n)
            await self.until(start + 60 * n + 25)
            self.answers(n)
            n += 1
        return [f"{what}{i}号" for i in range(n) for what in ("课文", "答疑")]

    def answered(self, i):
        """When the answer to this call reached the school."""
        return [at for at, b in self.sent if b.get("callId") == i]

    def purposes(self):
        return [p for _, p, _ in self.host.asked]

    def times(self, what):
        return sum(text.count(what) for *_, text in self.host.asked)


@pytest.fixture
def play(tmp_path):
    """Runs a lesson: `play(scene, **how the class is)`."""

    def run(scene, **kw):
        async def whole():
            x = Class(tmp_path, **kw)
            try:
                await scene(x)
            finally:
                x.room.stop()
                for t in x.host.tasks:
                    t.cancel()
                await asyncio.sleep(0)

        loop = Loop()
        try:
            loop.run_until_complete(whole())
        finally:
            loop.close()

    return run


@pytest.mark.parametrize("minutes", [3, 4, 5, 10])
def test_the_lesson_goes_on_during_a_long_answer_to_the_owner(play, minutes):
    async def scene(x):
        x.host.busy(60 * minutes)
        end = 60.0 * minutes
        said = await x.teach(5, end)
        assert x.host.asked == [] or x.host.asked[0][0] >= end
        await x.until(end + 60)
        assert 0 <= x.host.asked[0][0] - end <= 10
        assert {w: x.times(w) for w in said} == dict.fromkeys(said, 1)
        whole = "\n".join(text for *_, text in x.host.asked)
        assert [int(n) for n in re.findall(r"课文(\d+)号", whole)] == list(range(minutes))
        x.call("后来")
        await x.until(end + 90)
        assert x.alerts == [] and x.answered("后来") and x.session.why_closed is None

    play(scene)


@pytest.mark.parametrize("at", [200, 60])
def test_called_on_during_a_long_answer_to_the_owner(play, at):
    async def scene(x):
        x.host.busy(300)
        lesson = asyncio.ensure_future(x.teach(5, 290))
        await x.until(at)
        x.call("点名")
        said = await lesson
        await x.until(360)
        x.call("后来")
        await x.until(400)
        # The first one is too old when it is her turn; that is no reason to tell the owner that something is wrong.
        assert [t <= at + 180 for t in x.answered("点名")] == ([True] if at == 200 else [])
        assert x.answered("后来") and x.alerts == []
        assert {w: x.times(w) for w in said} == dict.fromkeys(said, 1)

    play(scene)


@pytest.mark.parametrize("takes", [0.0, 0.5])
@pytest.mark.parametrize(
    "minutes, calls, whispers",
    [(6, [20, 100], []), (6, [], [20, 100]), (10, [20, 100, 300], []), (5, [250], [20, 100])],
)
def test_no_number_of_steps_that_wait_behind_the_owner_means_that_something_is_wrong(
    play, minutes, calls, whispers, takes
):
    """`takes`: the host needs a moment for each of them when the owner has been answered at last."""

    async def scene(x):
        x.host.takes = takes
        x.host.busy(60 * minutes)
        end = 60.0 * minutes
        lesson = asyncio.ensure_future(x.teach(5, end))
        for at, come in sorted(
            [(at, x.call) for at in calls] + [(at, x.whisper) for at in whispers], key=lambda c: c[0]
        ):
            await x.until(at)
            come(f"第{at}秒")
        said = await lesson
        await x.until(end + 60)
        x.call("后来")
        await x.until(end + 120)
        assert x.alerts == [] and x.session.why_closed is None and x.answered("后来")
        assert [bool(x.answered(f"第{at}秒")) for at in calls] == [at + 180 > end for at in calls]
        assert all(t <= at + 180 for at in calls for t in x.answered(f"第{at}秒"))
        assert {w: x.times(w) for w in said} == dict.fromkeys(said, 1)

    play(scene)


@pytest.mark.parametrize("after", [0.1, 1.0, 3.0])
def test_called_on_just_when_the_owner_has_been_answered(play, after):
    """The host is still going through what queued meanwhile."""

    async def scene(x):
        x.host.takes = 1.5
        x.host.busy(400)
        for at in (20, 100):
            await x.until(at)
            x.call(f"第{at}秒")
        await x.until(400 + after)
        x.call("刚答完")
        await x.until(450)
        assert x.alerts == [] and x.answered("刚答完")

    play(scene)


@pytest.mark.parametrize("come", ["call", "whisper"])
def test_listening_does_not_make_the_school_give_up_sooner(play, come):
    """Something the plugin knows nothing of keeps the chat busy. Listening asks for a turn every minute; what else
    waits is not looked at more often for that."""

    async def scene(x):
        x.host.busy(360, known=False)
        lesson = asyncio.ensure_future(x.teach(5, 360))
        for at in (20, 100):
            await x.until(at)
            getattr(x, come)(f"第{at}秒")
        await lesson
        await x.until(420)
        x.call("后来")
        await x.until(450)
        assert x.alerts == [] and x.answered("后来")

    play(scene)


def test_steps_nobody_begins_are_told_though_the_end_of_the_owners_answer_is_not_known(play):
    """A step that begins shows that the owner's answer is over."""

    async def scene(x):
        x.host.busy(60, recorded=False)
        await x.until(20)
        x.call("先答的")
        await x.until(100)
        assert x.answered("先答的")
        x.host.unheeding = True
        for at in range(100, 600, 80):
            await x.until(at)
            x.call(f"第{at}秒")
        assert len(x.alerts) == 1 and "打不开" in x.alerts[0]

    play(scene)


def test_steps_nobody_begins_are_told_though_the_owner_talks_all_the_time(play):
    async def scene(x):
        x.host.unheeding = True
        for at in range(0, 900, 45):
            x.loop.call_later(at, x.host.busy, 20)
        for at in range(38, 700, 90):  # some while the owner is answered, some a while after
            await x.until(at)
            x.call(f"第{at}秒")
            await x.until(at + 40)
            x.whisper(f"第{at}秒")
        assert len(x.alerts) == 1 and "打不开" in x.alerts[0]

    play(scene)


@pytest.mark.parametrize("owner", [None, (0, 60), (0, 330), (200, 60)])
def test_steps_nobody_begins_are_told_once_though_the_owner_is_answered(play, owner):
    """The host does not begin them and does not refuse them either. `owner`: answered from then on, for so long."""

    async def scene(x):
        x.host.unheeding = True
        if owner:
            asyncio.get_running_loop().call_later(owner[0], x.host.busy, owner[1])
        lesson = asyncio.ensure_future(x.teach(5, 900))
        for at in range(20, 900, 80):
            await x.until(at)
            x.call(f"第{at}秒")
            if x.alerts:
                break
        assert len(x.alerts) == 1 and "打不开" in x.alerts[0]
        # Without the owner the third call finds two that were never begun; with it one more call at the most.
        assert at <= (sum(owner) if owner else 0) + 420
        shut = x.loop.time()
        await x.until(shut + 500)
        x.call("还关着")
        await x.until(shut + 590)
        assert [t for t, _ in x.host.tries if t > shut] == [] and len(x.alerts) == 1
        lesson.cancel()

    play(scene)


@pytest.mark.parametrize("how", ["listen", "question", "chat-open", "answer", "chat-reply"])
def test_what_went_along_with_a_step_whose_turn_never_came_is_heard_as_soon_as_possible(play, how):
    """No more passages come that could take it along."""

    async def scene(x):
        x.host.busy(250)
        if how == "answer":
            x.call("点名")
        elif how == "chat-reply":
            x.whisper("悄悄")
        x.passage(1)
        await x.until(400)
        assert x.purposes() == ["listen"] and x.host.asked[0][0] <= 260
        assert x.times("课文1号") == 1 and x.alerts == []

    play(scene, question=float(how == "question"), initiate=float(how == "chat-open"))


def test_passages_given_again_that_went_along_with_a_call_whose_turn_never_came(play):
    async def scene(x):
        x.host.busy(250)
        x.passage(1, replayed=True)
        x.passage(2, replayed=True)
        await x.until(10)
        x.call("点名")
        await x.until(400)
        assert x.purposes() == ["listen"] and x.host.asked[0][0] <= 260
        assert [x.times(f"课文{n}号") for n in (1, 2)] == [1, 1]

    play(scene)


def test_answers_that_come_while_she_asks_are_heard_as_soon_as_she_has(play):
    async def scene(x):
        x.passage(1)
        await x.until(10)
        x.answers(1)
        await x.until(100)
        (asked, first), (heard, then) = [(at, p) for at, p, _ in x.host.asked]
        assert (first, then) == ("question", "listen") and asked + 20 <= heard <= asked + 21
        assert [x.times(w) for w in ("课文1号", "答疑1号")] == [1, 1]

    play(scene, question=1.0, model=lambda purpose: (20.0, "为什么呀？" if purpose == "question" else QUIET))


def test_listening_the_host_refused_once_is_not_tried_again_by_itself(play):
    async def scene(x):
        x.host.refusing = True
        x.passage(1)
        await x.until(5)
        x.host.refusing = False
        await x.until(300)
        assert len(x.host.tries) == 1 and x.host.asked == [] and x.alerts == []
        x.passage(2)
        await x.until(320)
        assert x.purposes() == ["listen"] and [x.times(f"课文{n}号") for n in (1, 2)] == [1, 1]

    play(scene)


def test_its_turn_came_too_late_to_ask_the_model(play):
    async def scene(x):
        x.host.slow_history = 1.0
        x.passage(1)  # listening from the third second, for 55 seconds
        x.host.busy(57.5)
        await x.until(200)
        assert x.purposes() == ["listen"] and x.times("课文1号") == 1

    play(scene)


@pytest.mark.parametrize("how", ["listen", "answer"])
def test_a_model_that_got_it_and_never_answers_is_not_asked_again(play, how):
    async def scene(x):
        if how == "answer":
            x.call("点名")
        x.passage(1)
        await x.until(600)
        assert x.purposes().count("listen") == (how == "listen") and x.purposes().count("answer") == (how == "answer")
        x.passage(2)
        await x.until(700)
        assert [x.times(w) for w in ("课文1号", "课文2号")] == [1, 1]

    play(scene, model=lambda purpose: (10_000.0, QUIET))


@pytest.mark.parametrize("how", ["refused", "closed"])
def test_kept_out_by_the_host_is_told_once_and_not_tried_again_and_again(play, how):
    async def scene(x):
        tries = []
        put, closed = x.host.put, x.host.closed

        async def seen(t):
            tries.append(t)
            await put(t)

        def look():
            tries.append("look")
            return closed()

        x.host.put, x.host.closed = seen, look
        if how == "refused":
            x.host.refusing = True
        else:
            x.host.why = "学校会话打不开"
        x.passage(1)
        await x.until(60)
        x.passage(2)
        await x.until(100)
        assert len(x.alerts) == 1 and "打不开" in x.alerts[0]
        before = len(tries)
        x.call("点名")
        await x.until(500)
        assert len(tries) == before and len(x.alerts) == 1 and x.host.asked == []
        x.host.refusing, x.host.why = False, None
        await x.until(720)
        x.passage(3)
        await x.until(740)
        assert [x.times(f"课文{n}号") for n in (1, 2, 3)] == [1, 1, 1] and len(x.alerts) == 1

    play(scene)


@pytest.mark.parametrize("how", ["refused", "closed"])
def test_kept_out_while_the_owner_is_answered_is_told_all_the_same(play, how):
    async def scene(x):
        x.host.busy(360)
        await x.until(10)
        x.host.refusing, x.host.why = how == "refused", "学校会话打不开" if how == "closed" else None
        for n in range(1, 6):
            x.passage(n)
            x.call(f"第{n}次")
            await x.until(10 + 30 * n)
        assert len(x.alerts) == 1 and "打不开" in x.alerts[0] and x.session.why_closed
        assert x.host.asked == [] and len(x.host.tries) == (2 if how == "refused" else 0)

    play(scene)


def test_after_the_lesson_nobody_listens_when_the_owner_has_been_answered(play):
    async def scene(x):
        x.host.busy(300)
        x.passage(1)
        await x.until(200)
        x.come({"kind": "dismissal"})
        await x.until(500)
        assert x.host.asked == [] and x.alerts == []
        assert "课文1号" in x.room.leftover()

    play(scene)


def teacher(text):
    return {"kind": "teacher", "text": text}


def test_the_study_class_what_comes_while_she_opens_a_chat_waits_for_the_next_look(play):
    async def scene(x):
        await x.until(60)
        x.come(teacher("先预习"))
        await x.until(310)  # she has been asked at 300
        x.come(teacher("再复习"))
        await x.until(590)
        assert x.purposes() == ["chat-open"] and x.times("先预习") == 1
        x.config["initiate_chance"] = -1.0
        await x.until(700)
        assert [(round(at), p) for at, p, _ in x.host.asked] == [(300, "chat-open"), (600, "listen")]
        assert x.times("再复习") == 1

    play(scene, kind="study", initiate=1.0, model=lambda purpose: (20.0, QUIET))


def test_the_study_class_a_chat_that_does_not_come_about_and_she_listens_at_once(play):
    async def scene(x):
        x.come(teacher("先预习"))
        await x.until(299)
        x.host.busy(80)  # longer than a chat may wait to be opened
        await x.until(500)
        assert x.purposes() == ["listen"] and x.host.asked[0][0] <= 390 and x.times("先预习") == 1

    play(scene, kind="study", initiate=1.0)


def test_the_study_class_listening_whose_turn_never_came_waits_for_the_next_look(play):
    async def scene(x):
        x.come(teacher("先预习"))
        await x.until(299)
        x.host.busy(100)
        await x.until(700)
        assert [(round(at), p) for at, p, _ in x.host.asked] == [(600, "listen")]
        assert x.times("先预习") == 1 and x.alerts == []

    play(scene, kind="study")


def test_the_study_class_a_whisper_whose_turn_never_came_and_the_news_waits_for_the_next_look(play):
    async def scene(x):
        x.host.busy(170)  # longer than a whisper waits, and over well before the next look
        await x.until(5)
        x.come(teacher("先预习"))
        await x.until(20)
        x.whisper("悄悄")
        await x.until(700)
        assert [(round(at), p) for at, p, _ in x.host.asked] == [(300, "listen")]
        assert x.times("先预习") == 1 and x.alerts == []

    play(scene, kind="study")
