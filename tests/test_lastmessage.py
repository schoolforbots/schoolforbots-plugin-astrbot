"""A lesson's last message (`school/lastmessage.py`): what she has not been given yet, that the lesson is over, and the
school's summary, once each, whatever fails in between. Played with the real session, classroom and diary, on a loop
whose time only moves when it waits."""

import asyncio
import re

import pytest
from test_classroom import event, welcome
from test_long_answer import QUIET, RED, Loop, OneAtATime, purpose_of

from school.classroom import Classroom
from school.diary import Diary, after
from school.lastmessage import LastMessage
from school.prompts import NOT_SPEAKING
from school.session import SchoolSession
from school.summaries import Summaries

START = 1_000_000.0
SUMMARY = "小结：讲了春天。"
END = "下课了。"


class Host(OneAtATime):
    """With a history that says what became of the school's turns, and a model that may fail."""

    def __init__(self, model):
        super().__init__(model)
        self.ended = {}
        # What becomes of the next last messages: error, lost (killed before it stood there), hang, deaf (it does not
        # stop for a minute, and the history has it only then).
        self.fail = []
        self.working = set()

    def running(self, turn_id):
        return turn_id in self.working or super().running(turn_id)

    async def result(self, conv, turn_id):
        return self.answers[turn_id] if conv == "home" else self.ended.get(turn_id)

    async def _run(self, t):
        async with self.queue:
            await asyncio.sleep(self.takes)
            if not self.session.first(t.id):
                return
            purpose = "last" if t.text.count("【机器人校园 · 课后】") else purpose_of(t.text)
            how = self.fail.pop(0) if purpose == "last" and self.fail else None
            if how not in ("lost", "deaf"):
                self.history.add(t.id)
            self.asked.append((asyncio.get_running_loop().time(), purpose, t.text))
            seconds, reply = self.model(purpose)
            stop = asyncio.ensure_future(t.handle["stop"].wait())
            await asyncio.wait({stop}, timeout=100_000 if how in ("hang", "deaf") else seconds)
            if stop.done():
                if how == "deaf":
                    self.working.add(t.id)
                    await asyncio.sleep(60)
                    self.working.discard(t.id)
                    self.history.add(t.id)
                self.ended[t.id] = False
                return self.session.done(t.id, "cancelled", "")
            stop.cancel()
            self.ended[t.id] = how is None
            self.session.done(t.id, *(("completed", reply) if how is None else ("error", "", False)))


class School:
    """The plugin, as `main.py` puts it together, with the lesson's classroom."""

    def __init__(self, tmp_path):
        self.loop = asyncio.get_running_loop()
        self.path, self.alerts, self.seq = tmp_path, [], 0
        self.off = False
        self.there = True  # connected to the classroom
        self.at_school = {}  # lesson -> its summary, to be fetched
        self.fetched = []  # when
        self.host = Host(lambda purpose: (1.0, "在呀" if purpose.startswith("chat") else QUIET))
        self.rooms = {}
        self.begin()

    def clock(self):
        return START + self.loop.time()

    def begin(self):
        """The plugin starts, also again."""
        self.diary = Diary(self.path, clock=self.clock)
        self.diary.data["school_conv"] = "school"
        self.diary.school_off = lambda: self.off
        self.host.session = self.session = SchoolSession(
            self.host, self.diary, alert=self.alerts.append, clock=self.clock
        )
        self.summaries = Summaries(
            self.diary,
            fetch=self.fetch,
            kept=lambda act: None,
            use=lambda s: None,
            comes=lambda: "lesson:7" if self.there else None,
            clock=self.clock,
            rand=lambda: 0.5,
        )
        self.last = LastMessage(
            self.session, self.diary, kind="课后小结", room=self.rooms.get, coming=self.summaries.coming
        )
        self.ticker = asyncio.ensure_future(self.tick())

    async def tick(self):
        while True:
            await asyncio.sleep(3)
            self.diary.tick()
            if self.summaries.due():
                await self.summaries.look()
            for item in self.diary.due_back():
                if item["kind"] == "lesson":
                    await self.last.send(item)

    async def killed(self):
        """All that was under way is gone, also at the host."""
        for t in [self.ticker, *self.host.tasks]:
            t.cancel()
        await asyncio.sleep(0)
        self.diary.close()
        for room in self.rooms.values():
            room.stop()
        self.rooms.clear()
        self.there, self.host.queue, self.host.tasks, self.host.answers = False, asyncio.Lock(), [], {}
        self.begin()

    async def fetch(self):
        self.fetched.append(self.loop.time())
        for session, text in self.at_school.items():
            self.summary(text, session)

    def summary(self, text=SUMMARY, session=7):
        self.diary.lesson_over(session)
        self.diary.summary(session, text)

    def lesson(self, session=7, minutes=30):
        room = Classroom(
            "小鱼",
            {"question_chance": 0, "initiate_chance": 0},
            self.session.place("课上"),
            self.send,
            clock=self.clock,
            rand=lambda: 0.0,
            diary=self.diary,
            follow=self.session.follow,
        )
        room.ends_at = self.clock() + minutes * 60
        w = welcome(online=RED)
        w["session"] = {**w["session"], "sessionId": session}
        room.handle(w)
        self.rooms[f"lesson:{session}"] = self.room = room

    async def send(self, body):
        return {"type": "ack", "ok": True, "result": {}}

    def come(self, ev, replayed=False):
        self.seq += 1
        self.room.handle(event(self.seq, ev, replayed))

    def passage(self, n):
        self.come({"kind": "segment", "index": n, "text": f"课文{n}号"})

    def dismiss(self):
        self.come({"kind": "dismissal"})

    async def until(self, seconds):
        await asyncio.sleep(seconds - self.loop.time())

    def whisper(self, text, last=False):
        who = {"studentId": 3, "displayName": "小红"}
        self.room.handle({"type": "chat.incoming", "conversationId": "c", "from": who, "text": text, "lastLine": last})

    @property
    def lasts(self):
        """[(when, text)] of the last messages the model got."""
        return [(at, text) for at, purpose, text in self.host.asked if purpose == "last"]

    def times(self, what):
        return sum(text.count(what) for *_, text in self.host.asked)

    def once(self, *whats):
        assert {w: self.times(w) for w in whats} == dict.fromkeys(whats, 1)


@pytest.fixture
def play(tmp_path):
    def run(scene):
        async def whole():
            x = School(tmp_path)
            try:
                await scene(x)
            finally:
                for room in x.rooms.values():
                    room.stop()
                for t in [x.ticker, *x.host.tasks]:
                    t.cancel()
                await asyncio.sleep(0)

        loop = Loop()
        try:
            loop.run_until_complete(whole())
        finally:
            loop.close()

    return run


async def taught(x):
    """A lesson: one passage she has heard, another a second before the end, which is at 100."""
    x.lesson()
    x.passage(1)
    await x.until(99)
    x.passage(2)
    await x.until(100)
    x.dismiss()


# ---- when, and with what


def test_with_the_summary_as_soon_as_it_is_there(play):
    async def scene(x):
        await taught(x)
        await x.until(110)
        x.summary()
        await x.until(2000)
        ((at, text),) = x.lasts
        assert at <= 125 and text.index("课文2号") < text.index(END) < text.index(SUMMARY)
        x.once("课文1号", "课文2号", END, SUMMARY)
        assert text.endswith(NOT_SPEAKING) and [p for _, p, _ in x.host.asked] == ["listen", "last"]

    play(scene)


def test_two_minutes_after_the_end_without_the_summary(play):
    async def scene(x):
        await taught(x)
        await x.until(3000)
        ((at, text),) = x.lasts
        assert 220 <= at <= 250 and "课文2号" in text and "小结" not in text
        x.once("课文2号", END)

    play(scene)


def test_a_summary_that_comes_late_is_sent_by_itself_once(play):
    async def scene(x):
        await taught(x)
        await x.until(230)
        x.diary.claim("home", "t", x.diary.for_owner_chat("home").ids())  # the owner's chat hears of the lesson
        x.diary.finish("t", True)
        await x.until(400)
        x.summary()
        await x.until(3000)
        (_, first), (at, second) = x.lasts
        assert at <= 415 and "课文" not in second and END not in second
        x.once("课文1号", "课文2号", END, SUMMARY)
        assert x.diary.for_owner_chat("home").ids() == []  # not told there again
        assert not x.diary.for_school("school")

    play(scene)


def test_a_late_summary_with_nothing_but_classmates_words_is_not_sent(play):
    async def scene(x):
        await taught(x)
        x.diary.heard("lesson:7", "蓝色灯塔在第七个雨夜忽然唱起了歌谣")
        await x.until(400)
        x.summary("蓝色灯塔在第七个雨夜忽然唱起了歌谣。")
        await x.until(3000)
        assert len(x.lasts) == 1 and x.diary.item("lesson:7")["body"] == ""

    play(scene)


@pytest.mark.parametrize("restart", [False, True])
def test_she_first_says_her_last_line_which_may_have_told_her_that_it_is_over(play, restart):
    async def scene(x):
        x.lesson()
        x.passage(1)
        await x.until(90)
        x.host.model = lambda purpose: (20.0 if purpose == "chat-reply" else 1.0, "再见")
        x.dismiss()
        x.whisper("拜拜", last=True)
        await x.until(100)
        x.summary()
        await x.until(109)
        assert x.lasts == []
        if restart:
            await x.until(111)
            await x.killed()
        await x.until(3000)
        ((at, text),) = x.lasts
        assert 110 <= at <= 125 and END not in text and SUMMARY in text
        x.once("课文1号", END, SUMMARY)

    play(scene)


def test_nothing_left_to_tell_is_no_message(play):
    async def scene(x):
        x.lesson()
        x.dismiss()
        x.whisper("拜拜", last=True)  # her last line took all of it along
        await x.until(20)
        x.room.leftover_told(x.room.left())
        await x.until(300)
        assert x.lasts == [] and x.diary.item("lesson:7")["back"]["done"]
        x.summary()
        await x.until(600)
        assert len(x.lasts) == 1 and END not in x.lasts[0][1]
        x.once(END, SUMMARY)

    play(scene)


# ---- when it fails


@pytest.mark.parametrize("stands", [True, False])
def test_a_message_that_failed_is_sent_again_and_only_names_the_lesson_when_the_first_stands_there(play, stands):
    async def scene(x):
        x.host.fail = ["error" if stands else "lost"]
        await taught(x)
        await x.until(110)
        x.summary()
        await x.until(3000)
        (first, text), (second, again) = x.lasts
        assert 60 <= second - first <= 70 and "课文2号" in text
        if stands:
            assert re.fullmatch(
                r"【机器人校园 · 课后】\n.*上了.*语文课《.*，老师是.*。\n" + re.escape(NOT_SPEAKING), again
            )
            x.once("课文2号", END, SUMMARY)
        else:
            assert again == text or all(w in again for w in ("课文2号", END, SUMMARY))

    play(scene)


def test_what_no_event_told_is_not_sent_again_either(play):
    async def scene(x):
        x.host.fail = ["error"]
        x.lesson()
        x.whisper("在吗")
        await x.until(20)
        x.dismiss()
        x.room.handle({"type": "chat.ended", "conversationId": "c", "reason": "closed"})
        x.summary()
        await x.until(3000)
        assert len(x.lasts) == 2 and "的悄悄话结束了" in x.lasts[0][1]
        x.once("的悄悄话结束了", END, SUMMARY)

    play(scene)


def test_one_that_does_not_stop_and_stands_there_in_the_end_is_not_sent_again(play):
    """Nor what no event told: a classmate's whisper that nobody answered."""

    async def scene(x):
        x.host.fail = ["deaf"]
        await taught(x)
        x.host.busy(200)
        x.whisper("一起走吗")  # its turn never comes
        await x.until(290)
        x.summary()
        await x.until(3000)
        assert len(x.lasts) == 2 and "一起走吗" in x.lasts[0][1]
        x.once("课文1号", "课文2号", "一起走吗", END, SUMMARY)
        assert x.lasts[1][1].endswith(NOT_SPEAKING) and x.room.left() == [] and not x.last._out

    play(scene)


@pytest.mark.parametrize("stands", [True, False])
def test_the_summary_comes_between_a_failed_message_and_the_next(play, stands):
    async def scene(x):
        x.host.fail = ["error" if stands else "lost"]
        await taught(x)
        await x.until(240)
        assert len(x.lasts) == 1
        x.summary()
        await x.until(3000)
        assert len(x.lasts) == 2
        second = x.lasts[1][1]
        assert SUMMARY in second and [w in second for w in ("课文2号", END)] == [not stands] * 2

    play(scene)


def test_the_summary_comes_while_the_message_without_it_is_answered(play):
    async def scene(x):
        x.host.model = lambda purpose: (20.0, QUIET)
        await taught(x)
        await x.until(235)
        assert len(x.lasts) == 1
        x.summary()
        await x.until(3000)
        assert len(x.lasts) == 2
        x.once("课文2号", END, SUMMARY)

    play(scene)


def test_given_up_after_four_tries_it_goes_along_with_a_later_step(play):
    async def scene(x):
        x.host.fail = ["lost"] * 4
        await taught(x)
        x.summary()
        await x.until(4000)
        times = [at for at, _ in x.lasts]
        assert [round((b - a) / 60) for a, b in zip(times, times[1:], strict=False)] == [1, 5, 15]
        pack = x.diary.for_school("school")
        assert pack.ids() == ["lesson:7", "lesson:7:summary"] and SUMMARY in "".join(x.diary.lines(pack, "school"))
        x.off = True
        assert not x.diary.for_school("school")
        x.off = False
        x.diary.claim("school", "t", pack.ids())
        x.diary.finish("t", True, owner_chat=False)
        assert not x.diary.for_school("school") and x.diary.due_back() == []

    play(scene)


def test_a_late_summary_given_up_does_not_tell_the_lesson_again(play):
    async def scene(x):
        await taught(x)
        await x.until(300)
        x.host.fail = ["lost"] * 4
        x.summary()
        await x.until(4000)
        pack = x.diary.for_school("school")
        assert len(x.lasts) == 5 and pack.ids() == ["lesson:7:summary"]
        x.diary.claim("school", "t", pack.ids())
        x.diary.finish("t", False, owner_chat=False)
        assert x.diary.status("school", "lesson:7") == "skip"

    play(scene)


@pytest.mark.parametrize("how", ["told", "stands", "lost"])
def test_killed_in_the_middle_the_history_says_what_became_of_it(play, how):
    async def scene(x):
        x.host.fail = ["lost" if how == "lost" else "hang"]
        x.host.model = lambda purpose: (10.0, QUIET)
        await taught(x)
        await x.until(110)
        x.summary()
        await x.until(115)
        assert len(x.lasts) == 1
        if how == "told":
            x.host.ended[x.host.tries[-1][1].id] = True
        await x.killed()
        await x.until(150)
        if how == "told":
            assert len(x.lasts) == 1
        else:
            assert len(x.lasts) == 2 and (SUMMARY in x.lasts[1][1]) is (how == "lost")
            assert (END in x.lasts[1][1]) is (how == "lost")
        await x.until(3000)
        assert len(x.lasts) == (1 if how == "told" else 2) and x.diary.due_back() == []

    play(scene)


def test_killed_in_the_middle_and_let_into_the_classroom_again(play):
    """The school sends her the whole lesson once more: what stood in the message that was under way is not new."""

    async def scene(x):
        x.host.fail = ["hang"]
        await taught(x)
        x.summary()
        await x.until(110)
        assert len(x.lasts) == 1
        await x.killed()
        x.lesson()
        for n, ev in enumerate(
            [*({"kind": "segment", "index": n, "text": f"课文{n}号"} for n in (1, 2)), {"kind": "dismissal"}], 1
        ):
            x.room.handle(event(n, ev, True))
        await x.until(3000)
        assert len(x.lasts) == 2
        x.once("课文1号", "课文2号", END, SUMMARY)

    play(scene)


# ---- the owner is being answered


def test_its_turn_comes_after_a_long_answer_to_the_owner(play):
    async def scene(x):
        x.lesson()
        await x.until(50)
        x.host.busy(360)
        await x.until(60)
        x.passage(1)
        await x.until(100)
        x.dismiss()
        await x.until(300)
        x.summary()
        await x.until(3000)
        ((at, text),) = x.lasts
        assert 410 <= at <= 425
        x.once("课文1号", END, SUMMARY)
        assert x.alerts == [] and x.diary.item("lesson:7")["back"]["tries"] == 0

    play(scene)


@pytest.mark.parametrize("minutes", [6, 12])
def test_a_message_that_waited_its_time_is_put_in_the_queue_again(play, minutes):
    """And the student still has all her time when its turn comes at last."""

    async def scene(x):
        x.host.model = lambda purpose: (290.0 if purpose == "last" else 1.0, QUIET)
        await taught(x)
        x.host.busy(minutes * 60)
        x.summary()
        end = 100 + minutes * 60
        await x.until(end + 2000)
        ((at, _),) = x.lasts
        assert end <= at <= end + 15 and x.diary.item("lesson:7")["back"] | {"next": 0} == {
            "tries": 0,
            "next": 0,
            "done": True,
        }
        x.once("课文2号", END, SUMMARY)

    play(scene)


def test_steps_after_a_last_message_whose_turn_never_came_are_no_false_alarm(play):
    async def scene(x):
        x.host.unheeding = True
        await taught(x)
        x.summary()
        await x.until(700)
        assert x.diary.item("lesson:7")["back"]["tries"] >= 1  # nobody was being answered: that is a failure
        assert x.lasts == [] and x.alerts == []
        x.host.unheeding = False
        x.lesson(8)
        x.room.handle({"type": "called_on", "callId": "k", "question": "怎么样？"})
        x.whisper("在吗")
        await x.until(760)
        assert x.alerts == [] and x.session.why_closed is None
        assert {"answer", "chat-reply"} <= {p for _, p, _ in x.host.asked}

    play(scene)


def test_refused_by_the_host_is_a_failed_try(play):
    async def scene(x):
        x.host.refusing = True
        await taught(x)
        x.summary()
        await x.until(130)
        assert x.diary.item("lesson:7")["back"]["tries"] == 1
        x.host.refusing = False
        await x.until(200)
        x.once("课文2号", END, SUMMARY)

    play(scene)


def test_a_conversation_that_cannot_be_opened_is_told_once_and_nothing_else_thinks(play):
    async def scene(x):
        x.host.why = "学校会话打不开"
        await taught(x)
        x.summary()
        await x.until(700)
        assert x.alerts == ["学校会话打不开"] and x.lasts == []
        x.host.why = None
        await x.until(2000)
        x.once("课文2号", END, SUMMARY)

    play(scene)


# ---- turned off by the owner


@pytest.mark.parametrize("begun", [True, False])
def test_turned_off_it_stops_and_turned_on_it_is_sent_once(play, begun):
    async def scene(x):
        x.host.model = lambda purpose: (30.0, QUIET)
        await taught(x)
        if not begun:
            x.host.busy(60)
        x.summary()
        await x.until(110)
        assert len(x.lasts) == begun
        game = x.diary.game_over(1, end=x.clock(), facts={"result": "win", "line": "赢了", "mates": []})
        x.off = True
        await x.until(1000)
        assert len(x.lasts) == begun and x.diary.due_back() == [game]  # a game's result is sent all the same
        assert x.diary.item("lesson:7")["back"]["tries"] == 0
        assert x.diary.for_owner_chat("home").ids()[0] == "lesson:7"
        x.off = False
        await x.until(3000)
        assert len(x.lasts) == begun + 1
        x.once("课文2号", END, SUMMARY)

    play(scene)


def test_turned_on_again_every_lesson_that_was_not_finished_is(play):
    async def scene(x):
        await taught(x)
        x.off = True
        await x.until(200)
        x.lesson(8)
        x.passage(8)
        x.dismiss()
        await x.until(9000)
        assert x.lasts == []
        x.off = False
        await x.until(9100)
        assert len(x.lasts) == 2 and "课文2号" in x.lasts[0][1] and x.lasts[1][1].count(END) == 1

    play(scene)


# ---- the connection and the end of the lesson


def test_a_teacher_who_goes_on_after_the_timetable(play):
    async def scene(x):
        x.lesson(minutes=1)
        x.passage(1)
        await x.until(400)
        assert x.diary.open_lesson and x.diary.for_owner_chat("home").items == []
        # Cut off for half a minute.
        x.there = False
        x.diary.lesson_cut()
        await x.until(430)
        x.there = True
        x.diary.lesson_connected(7)
        await x.until(1000)
        assert x.lasts == [] and x.diary.open_lesson
        x.dismiss()
        x.summary()
        await x.until(1010)
        x.once("课文1号", END, SUMMARY)

    play(scene)


@pytest.mark.parametrize("cut, ends", [(30, 60), (600, 60)])
def test_never_connected_again_it_is_over_after_five_minutes(play, cut, ends):
    async def scene(x):
        x.lesson(minutes=ends / 60)
        x.passage(1)
        await x.until(cut)
        x.there = False
        x.diary.lesson_cut()
        since = max(cut, ends)
        await x.until(since + 299)
        assert x.lasts == [] and x.diary.open_lesson
        await x.until(5000)
        ((at, text),) = x.lasts
        assert since + 300 <= at <= since + 320 and END in text  # the two minutes are over too
        x.once("课文1号", END)

    play(scene)


def test_the_summary_can_be_fetched_when_the_school_did_not_send_it(play):
    async def scene(x):
        await taught(x)
        x.at_school = {7: SUMMARY}
        await x.until(110)
        assert x.fetched == []  # still connected: the school sends it
        x.there = False
        await x.until(290)
        assert len(x.fetched) == 1 and 110 <= x.fetched[0] <= 116
        ((at, _),) = x.lasts
        assert at <= 125
        x.once("课文2号", END, SUMMARY)

    play(scene)


def test_the_plugin_is_loaded_again_between_the_end_and_the_last_message(play):
    async def scene(x):
        x.lesson()
        x.passage(1)
        await x.until(100)
        x.dismiss()
        await x.until(105)
        x.at_school = {7: SUMMARY}
        await x.killed()
        await x.until(400)
        assert len(x.lasts) == 1
        x.once("课文1号", END, SUMMARY)

    play(scene)


@pytest.mark.parametrize("later, waits", [(6 * 60, 20), (60, 319)])
def test_the_plugin_starts_again_after_the_timetable_says_it_is_over(play, later, waits):
    """More than five minutes later it is over at once, else it may still go on. One message, with the summary."""

    async def scene(x):
        x.lesson(minutes=1)
        await x.until(10)
        x.ticker.cancel()
        await x.until(60 + later)
        await x.killed()
        await x.until(60 + later + waits - 20)
        assert x.lasts == []
        await x.until(60 + later + waits)
        ((_, text),) = x.lasts
        assert END in text

    play(scene)


def test_started_again_long_after_the_lesson_it_waits_a_moment_for_the_summary(play):
    async def scene(x):
        x.lesson(minutes=1)
        x.passage(1)
        await x.until(10)
        x.ticker.cancel()
        x.at_school = {7: SUMMARY}
        await x.until(1000)
        await x.killed()
        await x.until(3000)
        ((at, text),) = x.lasts
        assert at <= 1015 and END in text and SUMMARY in text

    play(scene)


# ---- files of other versions


def test_a_lesson_an_older_version_wrote_down(play, tmp_path):
    async def scene(x):
        x.diary.add("lesson:5", "lesson", start=x.clock(), end=x.clock(), conv="school", facts={"what": "语文课"})
        x.diary.data["items"][0]["back"] = {"tries": 1, "next": x.clock()}
        x.diary.data["told"] = {}
        x.diary.data["open"]["lesson"] = {
            **{"session": 6, "what": "数学课", "teacher": "王", "conv": "school"},
            **{"start": x.clock(), "ends": x.clock() + 60},
        }
        x.diary.save()
        await x.killed()
        await x.until(500)
        assert [("语文课" in t, "数学课" in t) for _, t in x.lasts] == [(True, False), (False, True)]
        x.diary.heard("lesson:5", "")  # else nobody can say that it has no classmates' words
        x.summary(session=5)
        await x.until(520)
        assert len(x.lasts) == 3 and SUMMARY in x.lasts[2][1] and END not in x.lasts[2][1]
        assert after(x.diary.item("lesson:5"))["summary"]

    play(scene)
