"""The way back to a lesson the student was cut off from: she is in one place at a time, and what she missed is given to
her before the lesson's last message goes out. Played with the real attendance, club, square, classroom, session and
diary, put together as in `main.py`, on a loop whose time only moves when it waits. Only the school is not real."""

import asyncio

import pytest
from test_attendance import CAL, ENDS, STARTS, FakeStore
from test_classroom import event, welcome
from test_lastmessage import END, SUMMARY, Host
from test_long_answer import QUIET, RED, Loop

from school.attendance import Attendance
from school.classroom import Classroom
from school.clubgoing import ClubGoing
from school.diary import Diary
from school.lastmessage import LastMessage
from school.link import LinkEnd
from school.session import SchoolSession
from school.squaregoing import SquareGoing
from school.summaries import Summaries

LATER = "2026-12-06T12:00:00Z"
OVER = {"type": "closing", "reason": "session_over", "message": "x", "nextLessonAt": LATER}


class Connection:
    """To one place at school. `lasts`: how long it goes on when it is asked to end (a game is played to its end)."""

    room_id, session_id, last_seq = None, 7, 0

    def __init__(self, world, place, on_message, resume=None):
        self.world, self.place, self.on_message = world, place, on_message
        self.last_seq = (resume or {}).get("lastSeq") or 0
        self.ended, self.end, self.welcomed = asyncio.Event(), None, False

    async def run(self):
        x = self.world
        await asyncio.sleep(0.05)
        if self.place == "class" and x.classroom != "open":
            return LinkEnd(closing=OVER) if x.classroom == "closed" else LinkEnd()
        self.welcomed = True
        x.enter(self.place)
        try:
            if self.place == "class":
                x.connection = self
                self.on_message(welcome(online=RED))
                for seq, ev in x.events:
                    if seq > self.last_seq:
                        self.give(seq, ev, True)
            await self.ended.wait()
            if self.end is None and self.place != "class":
                await asyncio.sleep(x.goes_on)
        finally:
            x.leave(self.place)
        return self.end or LinkEnd(welcomed=True)

    def give(self, seq, ev, replayed=False):
        self.last_seq = seq
        self.on_message(event(seq, ev, replayed))

    async def send(self, body):
        return {"type": "ack", "ok": True, "result": {}}

    def close(self):
        self.ended.set()

    drop = close


class World:
    """`now`: seconds after the timetable says that the lesson is over."""

    def __init__(self, tmp_path, now, club=False, square=False):
        self.loop, self.path, self.before = asyncio.get_running_loop(), tmp_path, now
        self.store = FakeStore()
        self.store.student.square = {"on": square}
        self.games = 1 if club else 0
        self.classroom, self.events, self.connection = "open", [], None  # open, closed, down
        self.at_school = []  # summaries that can be fetched
        self.places, self.log, self.goes_on = [], [], 0.0
        self.alerts, self.asked, self.opening = [], [], 1
        self.opened = []  # where she was each time her conversation was opened for class
        self.host = Host(lambda purpose: (1.0, QUIET))
        self.begin()

    def clock(self):
        return ENDS + self.before + self.loop.time()

    async def until(self, after_end):
        await asyncio.sleep(max(0.0, ENDS + after_end - self.clock()))

    # ---- the school

    def enter(self, place):
        self.places.append(place)
        self.log.append((round(self.clock() - ENDS), place, tuple(self.places)))

    def leave(self, place):
        self.places.remove(place)

    async def request(self, method, path, **kw):
        await asyncio.sleep(0.05)
        self.asked.append(path)
        if path.startswith("/v1/me/clubs"):
            return {"member": True}
        return {
            "/v1/me": {"studentId": 12, "status": "active", "slot": "evening"},
            "/v1/school-calendar": {**CAL, "clubs": {"enabled": True, "closures": []}},
            "/v1/me/summaries": {"summaries": self.at_school},
        }[path]

    def teach(self, *texts):
        for text in texts:
            n = len(self.events) + 1
            self.events.append((n, {"kind": "dismissal"} if text == END else {"kind": "segment", "text": text}))
            if "class" in self.places:
                self.connection.give(*self.events[-1])

    def send_home(self):
        self.classroom = "closed"
        self.connection.end = LinkEnd(closing=OVER, welcomed=True)
        self.connection.close()

    # ---- the plugin

    def begin(self):
        self.diary = Diary(self.path, clock=self.clock)
        self.diary.data["school_conv"] = "school"
        self.diary.school_off = lambda: not self.store.student.enabled
        self.session = SchoolSession(self.host, self.diary, alert=self.alerts.append, clock=self.clock)
        self.host.session = self.session
        kw = {"clock": self.clock, "rand": lambda: 0.5}
        self.att = Attendance(
            self,
            self.store,
            max_rounds=5,
            make_classroom=self.make_classroom,
            can_open=self.open_for_class,
            diary=self.diary,
            elsewhere=lambda: "在别处" if self.clubs.table is not None or self.square.chat is not None else None,
            on_summary=self.summary,
            make_link=lambda *, key, resume, on_message: Connection(self, "class", on_message, resume),
            **kw,
        )
        self.summaries = Summaries(
            self.diary,
            fetch=self.att.fetch_summaries,
            kept=self.att.kept_summary,
            use=self.summary,
            comes=lambda: self.att.summary_comes,
            **kw,
        )
        self.last = LastMessage(
            self.session,
            self.diary,
            kind="课后小结",
            room=self.att.room_of,
            coming=self.summaries.coming,
            missing=self.att.catching_up,
        )
        kw |= {"think": self.think, "can_open": self.can_open, "diary": self.diary, "hours": lambda: None}
        kw |= {"lesson_at": self.att.next_doors}
        self.clubs = ClubGoing(
            self,
            self.store,
            busy=lambda: self.att.room is not None,
            games_per_day=lambda: self.games,
            make_link=lambda *, key, resume, on_message: Connection(self, "club", on_message),
            **kw,
        )
        self.square = SquareGoing(
            self,
            self.store,
            busy=lambda: self.att.room is not None or self.clubs.table is not None,
            make_link=lambda *, key, on_message: Connection(self, "square", on_message),
            **kw,
        )
        self.tasks = []

    def start(self):
        for x in (self.att, self.clubs, self.square):
            x.start()
        self.tasks = [asyncio.ensure_future(self.tick())]

    async def open_for_class(self):
        self.opened.append(tuple(self.places))
        await self.can_open()

    async def can_open(self):
        await asyncio.sleep(self.opening)

    async def think(self, purpose, text, deadline):
        return None

    def make_classroom(self, student, *, send, on_summary):
        return Classroom(
            "小鱼",
            {"question_chance": 0, "initiate_chance": 0},
            self.session.place("课上"),
            send,
            on_summary=on_summary,
            clock=self.clock,
            rand=lambda: 0.0,
            diary=self.diary,
            follow=self.session.follow,
        )

    def summary(self, s):
        self.diary.lesson_over(s["sessionId"])
        self.diary.summary(s["sessionId"], s["text"])

    async def tick(self):
        while True:
            await asyncio.sleep(3)
            self.diary.tick()
            if self.summaries.due():
                await self.summaries.look()
            for item in self.diary.due_back():
                await self.last.send(item)

    async def reload(self):
        """The plugin stops, as in `terminate`, and starts again."""
        for x in (self.att, self.clubs, self.square):
            await x.stop()
        await self.crash()

    async def crash(self):
        """All that was under way is gone; nothing more is written."""
        self.diary.close()
        self.att._stopped = self.clubs._stopped = self.square._stopped = True
        for t in (self.att._task, self.clubs._task, self.square._task, *self.tasks, *self.host.tasks):
            if t is not None:
                t.cancel()
        await asyncio.sleep(0)
        self.host.queue, self.host.tasks = asyncio.Lock(), []
        await asyncio.sleep(1)
        self.begin()
        self.start()

    async def turn(self, on):
        """`/school on` and `off`."""
        await self.att.set_enabled(on)
        self.clubs.poke()
        self.square.poke()

    async def off_and_on(self):
        await self.turn(False)
        await asyncio.sleep(1)
        await self.turn(True)

    # ---- what came of it

    def in_one_place(self):
        assert self.log and all(len(places) == 1 for *_, places in self.log), self.log

    def went(self, place):
        """When, in seconds after the timetable's end."""
        return [at for at, where, _ in self.log if where == place]

    @property
    def lasts(self):
        return [(at + self.before, text) for at, purpose, text in self.host.asked if purpose == "last"]

    def once(self, *whats):
        text = "\n".join(t for *_, t in self.host.asked)
        assert {w: text.count(w) for w in whats} == dict.fromkeys(whats, 1)


@pytest.fixture
def play(tmp_path):
    def run(scene, *args, **kw):
        async def whole():
            x = World(tmp_path, *args, **kw)
            try:
                await scene(x)
            finally:
                for loop in (x.att, x.clubs, x.square):
                    await loop.stop()
                for t in [*x.tasks, *x.host.tasks]:
                    t.cancel()
                await asyncio.sleep(0)

        loop = Loop()
        try:
            loop.run_until_complete(whole())
        finally:
            loop.close()

    return run


AGAIN = ["reload", "crash", "off_and_on"]
ELSEWHERE = ["club", "square"]


async def in_class(x, *texts):
    """In the classroom since a minute before the timetable's end; these passages have been taught."""
    x.start()
    await asyncio.sleep(12)
    assert x.places == ["class"]
    x.teach(*texts)


# ---- in one place at a time


@pytest.mark.parametrize("place", ELSEWHERE)
@pytest.mark.parametrize("how", AGAIN)
def test_the_teacher_goes_on_and_she_goes_back_to_class_and_nowhere_else(play, how, place):
    async def scene(x):
        await in_class(x, "课文1号")
        await x.until(60)
        await getattr(x, how)()
        await x.until(75)
        assert x.places == ["class"]  # nobody was elsewhere: back at once
        await x.until(400)
        x.teach("课文2号", END)
        x.in_one_place()
        assert not x.went(place) and x.lasts == []
        x.at_school = [{"sessionId": 7, "text": SUMMARY}]
        x.send_home()
        await x.until(900)
        x.in_one_place()
        assert x.places == [place]  # after class she goes there as ever
        x.once("课文1号", "课文2号", END, SUMMARY)

    play(scene, -60, **{place: True})


async def elsewhere_with_a_lesson_to_go_back_to(x, place, goes_on):
    """At the table or on the square, for whatever reason; and she was cut off from a lesson half a minute ago."""
    x.classroom, x.goes_on = "down", goes_on
    x.start()
    await asyncio.sleep(20)
    assert x.places == [place]
    x.classroom = "open"
    x.teach("课文1号")
    x.diary.lesson_begins(7, what="语文课《春》", teacher="王", start=STARTS, ends=ENDS)
    x.diary.lesson_cut()
    x.diary.heard("lesson:7", "")  # else nobody can say that the summary has no classmates' words


@pytest.mark.parametrize("place", ELSEWHERE)
@pytest.mark.parametrize("goes_on, back", [(100, True), (280, True), (300, False), (1000, False)])
def test_turned_on_again_while_elsewhere_she_leaves_there_first(play, place, goes_on, back):
    """Within five minutes she goes back to the lesson; later it is over, and she is told so once."""

    async def scene(x):
        await elsewhere_with_a_lesson_to_go_back_to(x, place, goes_on)
        await x.off_and_on()
        left = x.clock() - ENDS + goes_on
        await x.until(left - 5)
        assert x.places == [place] and x.went("class") == []
        await x.until(left + 15)
        assert (x.places == ["class"]) is back and bool(x.went("class")) is back
        if back:
            x.teach(END)
            x.send_home()
        await x.until(3000)
        x.in_one_place()
        assert (place,) not in x.opened
        assert len(x.lasts) == 1 and (back or 320 <= x.lasts[0][0] <= 345)
        x.once(*(["课文1号"] if back else []), END)

    play(scene, 0, **{place: True})


@pytest.mark.parametrize("place", ELSEWHERE)
@pytest.mark.parametrize("goes_on, back", [(150, True), (1000, False)])
def test_the_summary_is_there_before_she_has_left_the_table_or_the_square(play, place, goes_on, back):
    """The lesson is over then. What she missed is still in the classroom, but not for ever."""

    async def scene(x):
        await elsewhere_with_a_lesson_to_go_back_to(x, place, goes_on)
        x.teach(END)
        x.at_school = [{"sessionId": 7, "text": SUMMARY}]
        await x.off_and_on()
        at = x.clock() - ENDS
        await x.until(3000)
        x.in_one_place()
        ((when, text),) = x.lasts
        assert at + (150 if back else 290) <= when <= at + (170 if back else 320)
        assert ("课文1号" in text) is back
        x.once(END, SUMMARY)

    play(scene, 0, **{place: True})


@pytest.mark.parametrize("place", ELSEWHERE)
@pytest.mark.parametrize("how", ["reload", "crash"])
def test_loaded_again_while_elsewhere_the_visit_does_not_go_on(play, how, place):
    async def scene(x):
        await elsewhere_with_a_lesson_to_go_back_to(x, place, 0)
        await getattr(x, how)()
        await x.until(290)
        x.in_one_place()
        assert x.places == ["class"] and len(x.went(place)) == 1

    play(scene, 0, **{place: True})


@pytest.mark.parametrize("place", ELSEWHERE)
@pytest.mark.parametrize("why", ["away", "five minutes", "next lesson"])
def test_when_she_does_not_go_back_nothing_keeps_her_from_the_club_and_the_square(play, place, why):
    async def scene(x):
        x.diary.lesson_begins(7, what="语文课《春》", teacher="王", start=STARTS, ends=ENDS)
        x.diary.lesson_cut(away=why == "away")
        x.classroom = "closed" if why == "next lesson" else "down"
        assert x.att.next_doors() == (None if why == "away" else STARTS)
        x.start()
        await asyncio.sleep(10)
        assert (x.places == [place]) is (why == "away")
        await asyncio.sleep(300)  # then they look again: every five minutes, every two
        if why == "five minutes":
            assert x.places == [] and x.att.next_doors() != STARTS
            await asyncio.sleep(400)
        assert x.places == [place]
        x.in_one_place()

    play(scene, 10, **{place: True})


@pytest.mark.parametrize("place", ELSEWHERE)
def test_she_sat_down_somewhere_while_her_conversation_was_opened(play, place):
    async def scene(x):
        seat, opened = {"taken": False}, []

        async def can_open():
            opened.append(1)
            seat["taken"] = True

        x.att._can_open = can_open
        x.att._elsewhere = lambda: "在别处" if seat["taken"] else None
        x.start()
        await x.until(-30)
        assert opened and x.places == []
        seat["taken"] = False
        await x.until(-20)
        assert x.places == ["class"]

    play(scene, -60)


def test_a_lesson_begins_while_the_club_is_asked_whether_she_may_come(play):
    async def scene(x):
        ask = x.request

        async def request(method, path, **kw):
            if path.startswith("/v1/me/clubs"):
                await asyncio.sleep(10)
            return await ask(method, path, **kw)

        x.request = request
        await in_class(x)
        await asyncio.sleep(40)
        assert x.places == ["class"] and not x.went("club")
        x.in_one_place()

    play(scene, -60, club=True)


@pytest.mark.parametrize("hint", [None, STARTS])  # after the lesson before, the school said that this one is next
@pytest.mark.parametrize("shut", [0, 90, 1000])  # for how long her conversation cannot be opened
def test_turned_on_again_when_her_conversation_cannot_be_opened(play, shut, hint):
    """The school is asked now and then, not without a pause. She goes back as soon as it can be opened; after five
    minutes the lesson is over, and that is given once and in time."""

    async def scene(x):
        await in_class(x, "课文1号")
        x.att._hint = hint
        await x.until(30)
        await x.turn(False)
        at, asked, opens = x.clock() - ENDS, len(x.asked), x.att._can_open

        async def can_open():
            await asyncio.sleep(0.05)
            return "打不开" if x.clock() - ENDS < at + shut else await opens()

        x.att._can_open = can_open
        await x.turn(True)
        await x.until(at + 120)
        assert len(x.asked) - asked <= 10
        await x.until(at + 160)
        assert (x.places == ["class"]) is (shut < 1000)
        await x.until(at + 290)
        assert x.lasts == []
        if shut < 1000:
            x.teach("课文2号", END)
            x.at_school = [{"sessionId": 7, "text": SUMMARY}]
            x.send_home()
        await x.until(3000)
        ((when, _),) = x.lasts
        assert shut < 1000 or at + 300 <= when <= at + 310
        x.once("课文1号", *(["课文2号", SUMMARY] if shut < 1000 else []), END)

    play(scene, -60)


# ---- what she missed comes first


@pytest.mark.parametrize("over", ["before", "after"])
@pytest.mark.parametrize("how, opening", [*((how, 8) for how in AGAIN), ("crash", 90)])
def test_what_she_had_not_heard_yet_is_given_before_the_lesson_goes_back(play, how, opening, over):
    """The plugin stops a second after a passage, before or after the end; the summary can be fetched at once, sooner
    than the host has opened her conversation."""

    async def scene(x):
        await in_class(x, "课文1号")
        x.opening = opening
        await x.until(60)
        x.teach("课文2号", *([END] if over == "after" else []))
        await asyncio.sleep(1)
        x.at_school = [{"sessionId": 7, "text": SUMMARY}]
        if over == "before":
            missed = [{"kind": "segment", "text": "课文3号"}, {"kind": "dismissal"}]  # while she is away
            x.events += [(len(x.events) + n, ev) for n, ev in enumerate(missed, 1)]
        await getattr(x, how)()
        at = x.clock() - ENDS
        await x.until(at + opening + 20)
        ((when, text),) = x.lasts
        assert when <= at + opening + 12 and text.index("课文2号") < text.index(END) < text.index(SUMMARY)
        await x.until(3000)
        assert len(x.lasts) == 1
        x.once("课文1号", "课文2号", *(["课文3号"] if over == "before" else []), END, SUMMARY)

    play(scene, -60)


@pytest.mark.parametrize("early", [60, 600])
def test_the_teacher_ended_the_lesson_before_the_timetable(play, early):
    async def scene(x):
        await in_class(x, "课文1号")
        await asyncio.sleep(10)
        x.teach("课文2号", END)
        await asyncio.sleep(1)
        x.at_school = [{"sessionId": 7, "text": SUMMARY}]
        await x.crash()
        await asyncio.sleep(30)
        assert len(x.lasts) == 1
        x.once("课文1号", "课文2号", END, SUMMARY)

    play(scene, -early)


@pytest.mark.parametrize("how", AGAIN)
@pytest.mark.parametrize("classroom", ["closed", "down"])
@pytest.mark.parametrize("over", ["before", "after"])
def test_there_is_no_way_back_so_it_goes_without_what_she_missed(play, how, classroom, over):
    async def scene(x):
        await in_class(x, "课文1号")
        await x.until(60)
        x.teach("课文2号", *([END] if over == "after" else []))
        await asyncio.sleep(1)
        x.at_school = [{"sessionId": 7, "text": SUMMARY}]
        x.classroom = classroom
        await getattr(x, how)()
        at = x.clock() - ENDS
        await x.until(3000)
        ((when, text),) = x.lasts
        kept = how == "off_and_on" and over == "after"  # still in the classroom of before, which heard the end
        assert when <= at + (15 if classroom == "closed" or kept else 75)
        assert classroom == "closed" or kept or when >= at + 55
        assert END in text and SUMMARY in text and text.count("课文2号") == (how == "off_and_on")
        x.once("课文1号", END, SUMMARY)

    play(scene, -60)


@pytest.mark.parametrize("classroom", ["open", "closed", "down"])
def test_cut_off_when_the_summary_can_be_fetched(play, classroom):
    """Without loading it again: what was taught meanwhile is given too, as long as the classroom has it."""

    async def scene(x):
        await in_class(x, "课文1号")
        await x.until(60)
        x.classroom, x.connection.end = "down", LinkEnd(code=1006, welcomed=True)
        x.connection.close()
        await asyncio.sleep(1)
        x.teach("课文2号", END)
        x.at_school = [{"sessionId": 7, "text": SUMMARY}]
        await asyncio.sleep(9)
        assert x.lasts == [] and x.diary.item("lesson:7")["body"] == SUMMARY
        x.classroom, at = classroom, x.clock() - ENDS
        await x.until(3000)
        ((when, text),) = x.lasts
        assert when <= at + 70 and ("课文2号" in text) is (classroom == "open")
        x.once("课文1号", END, SUMMARY)

    play(scene, -60)


def test_she_is_let_in_again_while_the_last_message_waits_for_the_host(play):
    async def scene(x):
        await in_class(x, "课文1号")
        await x.until(60)
        x.teach("课文2号", END)
        await asyncio.sleep(1)
        ready = x.loop.time() + 20

        async def wait_for_it(wait=60.0):
            await asyncio.sleep(max(0.0, ready - x.loop.time()))

        x.host.ready, x.opening = wait_for_it, 8
        x.at_school = [{"sessionId": 7, "text": SUMMARY}]
        await x.crash()
        await x.until(3000)
        assert len(x.lasts) == 1
        x.once("课文1号", "课文2号", END, SUMMARY)

    play(scene, -60)


def test_turned_off_on_the_way_back_and_on_again(play):
    async def scene(x):
        await in_class(x, "课文1号")
        await x.until(60)
        x.classroom, x.connection.end = "down", LinkEnd(code=1006, welcomed=True)
        x.connection.close()
        await asyncio.sleep(1)
        x.teach("课文2号", END)
        x.at_school = [{"sessionId": 7, "text": SUMMARY}]
        await asyncio.sleep(9)
        assert x.att.catching_up("lesson:7") and x.att.next_doors() < x.clock()
        await x.turn(False)
        assert not x.att.catching_up("lesson:7") and x.att.next_doors() is None
        x.classroom = "open"
        await asyncio.sleep(100)
        assert x.lasts == []
        await x.turn(True)
        await x.until(3000)
        assert len(x.lasts) == 1
        x.once("课文1号", "课文2号", END, SUMMARY)

    play(scene, -60)


def test_all_of_it_was_given_already_so_nobody_goes_back(play):
    async def scene(x):
        await in_class(x, "课文1号")
        await x.until(60)
        x.teach("课文2号", END)
        x.connection.on_message(
            {"type": "chat.incoming", "conversationId": "c", "from": RED[0], "text": "拜拜", "lastLine": True}
        )
        await asyncio.sleep(3)  # her last line took all of it along
        x.at_school = [{"sessionId": 7, "text": SUMMARY}]
        await x.reload()
        await x.until(3000)
        assert len(x.went("class")) == 1 and len(x.lasts) == 1
        x.once("课文1号", "课文2号", END, SUMMARY)

    play(scene, -60)
