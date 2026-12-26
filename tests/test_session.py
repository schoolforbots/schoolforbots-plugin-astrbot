"""Handing the student a step and what became of it: `school/session.py`."""

import asyncio

import pytest
from test_classroom import event
from test_classroom import welcome as in_class
from test_clubtable import Fake, make, room, welcome, your_turn

from school import session as ss
from school.classroom import Classroom
from school.diary import Diary
from school.heard import NOTHING
from school.outcome import Line, Unsaid
from school.session import CannotOpen, SchoolSession


class Host:
    """A host that does with each turn what `plan` says: ok, error, empty, thoughts (only those), tool (used one, no
    words), tools (until it was allowed no more), queue (never begins), refuse, slow (begins and does not end), or the
    host's own words for a model that failed."""

    def __init__(self):
        self.plan = []
        self.turns = []
        self.history = set()
        self.results = {}
        self.alive = set()  # turns under way that began before the plugin was loaded again
        self.stopped = []
        self.why = None
        self.obeys = True  # a turn asked to stop does stop
        self.session = None
        self.loading = 0.0  # just started: this long until its chats are there

    def closed(self):
        return self.why

    async def ready(self, wait=60.0):
        await asyncio.sleep(min(self.loading, wait))
        self.loading = max(0.0, self.loading - wait)

    async def conversation(self):
        if self.loading:
            raise CannotOpen("找不到你私聊所在的平台")
        return "school"

    async def put(self, t):
        if t.probe:
            do = "refuse" if self.plan[:1] == ["refuse"] else "probe"
            if do == "refuse":
                self.plan.pop(0)
        else:
            do = self.plan.pop(0) if self.plan else "ok"
        t.handle = do
        self.turns.append(t)
        if do in ("queue", "refuse"):
            return
        self.begin(t)
        if do == "ok":
            self.session.done(t.id, "completed", "好的")
        elif do == "probe":
            t.done.set_result(("probe", ""))
        elif do in ("error", "empty"):
            self.session.done(t.id, "error", "", False)
        elif do == "thoughts":  # AstrBot calls it a good turn
            self.session.done(t.id, NOTHING, "", False)
        elif do == "tool":
            self.session.done(t.id, "completed", "")
        elif do == "tools":
            self.session.done(t.id, "max_steps", "")
        elif do.startswith("All chat models failed"):
            self.session.done(t.id, "error", do, False)

    def begin(self, t):
        if not self.session.first(t.id):
            return False
        if not t.probe:
            self.history.add(t.id)
        return True

    def refused(self, t):
        return t.handle == "refuse"

    def stop(self, t):
        self.stopped.append(t.id)
        if self.obeys:
            self.session.done(t.id, "cancelled", "")

    async def handed(self, conv, turn_id):
        return turn_id in self.history

    async def result(self, conv, turn_id):
        return self.results.get(turn_id)

    def running(self, turn_id):
        return turn_id in self.alive


@pytest.fixture
def host(tmp_path, monkeypatch):
    monkeypatch.setattr(ss, "POLL_S", 0.01)
    monkeypatch.setattr(ss, "STOP_WAIT_S", 0.02)
    h = Host()
    diary = Diary(tmp_path)
    diary.data["school_conv"] = "school"
    h.alerts = []
    h.skip = 0.0
    from school.clock import now

    h.session = SchoolSession(h, diary, alert=h.alerts.append, clock=lambda: now() + h.skip)
    h.diary = diary
    return h


def table(h):
    """A table whose steps go to the student through this session."""
    t = make(Fake())
    t._clock, t._diary, t._settle_plays = h.session._clock, h.diary, h.session.settle_plays

    async def think(purpose, text, deadline):
        return await h.session.think("在斗地主社", purpose, text, h.session._clock() + 5)

    t._think = think
    t.handle(welcome(room()))
    return t


def ask(h, text="在吗", seconds=2.05):
    return h.session.think("课上", "answer", text, h.session._clock() + seconds)


async def test_an_answer_comes_back(host):
    assert await ask(host) == "好的"
    assert await ask(host, seconds=1) is not None and len(host.turns) == 1  # too late to ask: not handed over


async def test_a_step_right_after_the_host_started_waits_for_its_chats(host, monkeypatch):
    """Back at the table within a second of a restart: that is not a conversation that cannot be opened."""
    monkeypatch.setattr(ss, "MIN_LEFT", 0.05)
    host.loading = 0.1
    assert await ask(host, seconds=1) == "好的"
    # Not there before the time is up: not handed over, and nothing more. The next step is asked again.
    host.loading = 0.3
    r = await ask(host, seconds=0.2)
    assert not r and not r.handed and len(host.turns) == 1
    assert await ask(host, seconds=1) == "好的"
    assert host.alerts == [] and host.session.why_closed is None


async def test_no_answer_and_not_handed_over_are_told_apart(host, monkeypatch):
    monkeypatch.setattr(ss, "MIN_LEFT", 0.0)
    # 转交-2: it stands in the conversation, the model failed or was too slow
    for how in ("error", "empty", "slow"):
        host.plan = [how]
        r = await ask(host, seconds=0.05)
        assert not r and r.handed and str(r) == "没有回答", how
    assert host.stopped == [host.turns[-1].id]  # a turn too slow is stopped at the host too
    # 转交-1: still queued when the time was up
    host.plan = ["queue"]
    r = await ask(host, seconds=0.05)
    assert not r.handed and str(r) == "插件没有转交"
    # When its turn comes after all it is not asked any more.
    assert host.begin(host.turns[-1]) is False


async def test_a_late_answer_is_not_used_and_the_student_is_told(host, monkeypatch):
    """The queued turn could not be stopped and was answered: the conversation has both, so it is told that the line
    was not sent, and what was written about it no longer says the plugin did not hand it over."""
    monkeypatch.setattr(ss, "MIN_LEFT", 0.0)
    host.plan = ["queue"]
    r = await ask(host, seconds=0.03)
    line = Line(r, lambda why: f"豆豆悄悄对你说了一句（{why}）")
    host.session.turns[host.turns[-1].id].reached = True
    host.history.add(host.turns[-1].id)
    host.session.done(host.turns[-1].id, "completed", "你好呀豆豆")
    assert str(line) == "豆豆悄悄对你说了一句（你答得太晚，没有发出去）"
    await ask(host)
    assert "更正" not in host.turns[-1].text

    # Already told that it was not handed over: corrected with the next step.
    host.plan = ["queue"]
    line = Line(await ask(host, seconds=0.03), lambda why: why)
    late = host.turns[-1]
    assert str(line) == "插件没有转交"
    host.session.done(late.id, "completed", "你好呀豆豆")
    await ask(host)
    assert "上一步你答得太晚，没有发出去" in host.turns[-1].text
    await ask(host)
    assert "更正" not in host.turns[-1].text


async def test_a_running_turn_that_does_not_stop_is_told_as_late(host, monkeypatch):
    monkeypatch.setattr(ss, "MIN_LEFT", 0.0)
    host.obeys = False
    host.plan = ["slow"]
    r = await ask(host, seconds=0.03)
    assert str(r) == "没有回答"
    host.session.done(host.turns[-1].id, "completed", "你好")
    await ask(host)
    assert "没有发出去" in host.turns[-1].text


async def test_thrown_out_twice_means_it_cannot_be_opened(host):
    host.plan = ["refuse", "refuse"]
    r = await ask(host)
    assert str(r) == "插件没有转交" and host.alerts == []
    await ask(host)
    assert len(host.alerts) == 1 and "打不开" in host.alerts[0]
    n = len(host.turns)
    assert not await ask(host) and len(host.turns) == n  # not tried for 10 minutes
    host.skip += 601
    assert await ask(host) == "好的"
    assert await host.session.can_open() is None and "session" not in host.diary.data["notices"]


async def test_opening_is_really_tried(host):
    assert await host.session.can_open() is None
    assert [t.probe for t in host.turns] == [True] and host.history == set()
    assert await host.session.can_open() is None and len(host.turns) == 2  # every time, also right after
    host.plan = ["refuse", "refuse"]
    assert "打不开" in await host.session.can_open()
    assert "打不开" in await host.session.can_open() and len(host.alerts) == 1
    host.skip += 601
    assert await host.session.can_open() is None


async def test_a_closed_conversation_is_the_owners_business_once(host):
    host.why = "还不知道你的私聊会话"
    assert await host.session.can_open() == host.why
    assert not (await ask(host)).handed and host.turns == [] and host.alerts == [host.why]


async def test_queueing_is_not_being_unable_to_open(host, monkeypatch):
    monkeypatch.setattr(ss, "MIN_LEFT", 0.0)
    for _ in range(3):
        host.plan = ["queue"]
        await ask(host, seconds=0.02)
        host.begin(host.turns[-1])
        host.skip += 130
    assert host.alerts == []
    # Never begun at all, twice: that is.
    for _ in range(2):
        host.plan = ["queue"]
        await ask(host, seconds=0.02)
        host.skip += 130
    await ask(host)
    assert len(host.alerts) == 1


async def test_the_owner_hears_of_a_failing_model_once(host):
    host.plan = ["error"] * 5
    for _ in range(5):
        await ask(host)
    assert len(host.alerts) == 1 and "模型" in host.alerts[0]


async def test_a_result_goes_back_once(host):
    it = host.diary.game_over(1, end=host.session._clock(), facts={"result": "win", "line": "赢了", "mates": []})
    host.plan = ["error"]
    assert await host.session.send_back(it, "打完了", 5, kind="在斗地主社") is None
    assert host.diary.due_back() == [] and host.diary.status("school", it["id"]) is None
    assert await host.session.send_back(it, "打完了", 5, kind="在斗地主社") == "好的"
    assert await host.session.send_back(it, "打完了", 5, kind="在斗地主社") is None
    assert host.diary.status("school", it["id"]) == "skip" and len(host.turns) == 2


async def test_a_claim_without_word_is_looked_up(host):
    """The plugin was killed while a turn with experiences was under way."""
    d = host.diary
    d.add("lesson:1", "lesson", start=1, end=host.session._clock(), conv="x", facts={"what": "语文课《春》"})
    for turn, result, told in (("t1", None, None), ("t2", True, "told")):
        d.claim("home", turn, ["lesson:1"])
        host.results[turn] = result
        await host.session.settle("home")
        assert d.status("home", "lesson:1") == told


async def test_a_broadcast_without_word_is_free_after_ten_minutes(host):
    host.diary.claim("home", "t1", [], [5])
    host.diary.data["casts"]["5"]["at"] = host.session._clock()
    await host.session.settle_casts()
    assert not host.diary.cast_free(5)
    host.skip += 601
    await host.session.settle_casts()
    assert host.diary.cast_free(5)


async def test_what_happened_elsewhere_goes_along_once(host):
    host.diary.add("lesson:1", "lesson", start=1, end=host.session._clock(), conv="old", facts={"what": "语文课《春》"})
    got = []
    put = host.put

    async def with_pack(t):
        got.append(await host.session.pack_for(t.id))
        await put(t)

    host.put = with_pack
    await ask(host)
    await ask(host)
    assert "《春》" in got[0][1][0] and got[1][1] == []
    assert isinstance(Unsaid(True), Unsaid) and asyncio.iscoroutinefunction(host.put)


@pytest.mark.parametrize(("how", "given"), [("slow", True), ("queue", False)])
async def test_a_step_cut_off_by_the_end_of_the_lesson_was_given_or_not(host, how, given):
    place = host.diary.position(7)
    host.session.follow(place)
    place.sending(3)
    host.plan = [how]
    step = asyncio.ensure_future(ask(host, seconds=60))
    await asyncio.sleep(0.05)
    step.cancel()
    await asyncio.gather(step, return_exceptions=True)
    assert await host.session.given("7") is given
    assert await host.session.given("8") is False  # another lesson


@pytest.mark.parametrize("before", [True, False])
async def test_an_answer_after_the_lesson_ended_is_told_once(host, before):
    """The step could not be stopped and was answered, before or after the plugin looked: not again as a correction."""
    host.obeys = False
    place = host.diary.position(7)
    host.session.follow(place)
    place.sending(3)
    host.plan = ["slow"]
    step = asyncio.ensure_future(ask(host, seconds=60))
    await asyncio.sleep(0.05)
    step.cancel()
    await asyncio.gather(step, return_exceptions=True)
    turn = host.turns[-1]
    if before:
        host.session.done(turn.id, "completed", "春天")
    assert await host.session.given("7") is True and host.session.unsaid("8") is None
    line = Line(host.session.unsaid("7"), lambda why: why)
    if not before:
        host.session.done(turn.id, "completed", "春天")
    assert str(line) == "你答得太晚，没有发出去"
    await ask(host)
    assert "更正" not in host.turns[-1].text


async def _late(host):
    """A step that waited in the queue too long and was answered after all."""
    host.plan = ["queue"]
    line = Line(await ask(host, seconds=0.03), lambda why: why)
    assert str(line) == "插件没有转交"
    host.session.done(host.turns[-1].id, "completed", "你好呀豆豆")


def _over(host):
    """The lesson is over and its summary goes back."""
    t = host.session._clock()
    return host.diary.add("lesson:7", "lesson", start=t, end=t, conv="school", facts={"what": "语文课"}, back=t)


@pytest.mark.parametrize("cut", [None, "queue", "slow"])
async def test_a_correction_goes_with_the_summary_when_no_step_comes_any_more(host, monkeypatch, cut):
    """The next step never came, or was still in the queue when the lesson ended, or the student was already thinking
    about it (then it has read the correction): it stands in the conversation once."""
    monkeypatch.setattr(ss, "MIN_LEFT", 0.0)
    await _late(host)
    if cut:
        host.plan = [cut]
        step = asyncio.create_task(ask(host))
        await asyncio.sleep(0.02)
        step.cancel()
        await asyncio.gather(step, return_exceptions=True)
    host.plan = ["queue"]  # the first try to send the summary does not get through either
    item = _over(host)
    assert await host.session.send_back(item, "课后小结", 0.05, kind="课后") is None
    assert await host.session.send_back(item, "课后小结", 5, kind="课后") == "好的"
    assert await ask(host) == "好的"
    read = [t.text for t in host.turns if t.id in host.history]
    assert "\n".join(read).count(ss.CORRECTION) == 1
    assert read[0].startswith(ss.CORRECTION) and (cut == "slow" or read[0].endswith("课后小结"))


async def test_a_correction_waits_while_the_conversation_is_shut(host, monkeypatch):
    monkeypatch.setattr(ss, "MIN_LEFT", 0.0)
    await _late(host)
    host.why = "打不开"
    assert await host.session.send_back(_over(host), "课后小结", 5, kind="课后") is None
    host.why = None
    assert await host.session.send_back(host.diary.item("lesson:7"), "课后小结", 5, kind="课后") == "好的"
    assert host.turns[-1].text == f"{ss.CORRECTION}\n课后小结"


async def test_a_summary_nobody_waits_for_any_more_needs_no_correction(host):
    """Its reply was never meant for the school: nothing has to be put right."""
    host.plan = ["queue"]
    item = _over(host)
    assert await host.session.send_back(item, "课后小结", 0.03, kind="课后") is None
    host.session.done(host.turns[-1].id, "completed", "记住了")
    assert await ask(host) == "好的" and "更正" not in host.turns[-1].text


async def test_the_step_after_a_cancelled_one_is_told_once(host, monkeypatch):
    """The lesson goes on: the correction is in the next step she reads, and not again."""
    monkeypatch.setattr(ss, "MIN_LEFT", 0.0)
    await _late(host)
    host.plan = ["queue"]
    step = asyncio.create_task(ask(host))
    await asyncio.sleep(0.02)
    step.cancel()
    await asyncio.gather(step, return_exceptions=True)
    await ask(host)
    assert host.turns[-1].text.startswith(ss.CORRECTION)
    await ask(host)
    assert "更正" not in host.turns[-1].text


@pytest.mark.parametrize("answered", [True, False])
async def test_a_step_whose_end_nobody_heard_had_moves_with_it(host, tmp_path, answered):
    """17. Reloaded or killed while the student thinks: the host's own record says whether it answered."""

    def write(diary):
        given = diary.plays(1)
        diary.plays_carried(given)
        return given

    book = host.diary
    book.play_seen(1, 1, "不要", by_school=True)
    assert len(write(book)) == 1
    host.plan = ["slow"]
    step = asyncio.ensure_future(host.session.think("在斗地主社", "turn", "轮到你", host.session._clock() + 30))
    await asyncio.sleep(0.05)
    await host.session.settle_plays()  # still under way: nothing is decided
    assert book.data["carried"]["turn"] == host.turns[0].id
    if answered:
        host.results[host.turns[0].id] = True
    book.close()
    step.cancel()
    await asyncio.gather(step, return_exceptions=True)
    host.diary = Diary(tmp_path)
    host.session = SchoolSession(host, host.diary, alert=host.alerts.append)
    assert len(host.diary.plays(1)) == 1
    await host.session.settle_plays()
    assert len(host.diary.plays(1)) == (0 if answered else 1) and host.diary.data["carried"] is None


async def test_only_the_step_at_the_table_carries_its_moves(host):
    book = host.diary
    book.play_seen(1, 1, "不要", by_school=True)
    book.plays_carried(book.plays(1))
    await ask(host)
    assert book.data["carried"]["turn"] is None
    await host.session.think("在斗地主社", "turn", "轮到你", host.session._clock() + 5)
    assert book.data["carried"]["turn"] == host.turns[-1].id


@pytest.mark.parametrize("tick", [False, True])
async def test_moves_are_told_once_when_an_older_result_goes_out_meanwhile(host, tick):
    """The tick sends an earlier game's result back while a step of the next game is on its way into the host: that this
    step has moves with it is not forgotten."""
    book, find = host.diary, host.conversation
    book.play_seen(2, 1, "叫 0 分（不叫）", by_school=True)

    def answered(t):
        host.session.first(t.id)
        host.session.done(t.id, "completed", "1. 单牌（3）")

    async def slowly():  # the host looks the conversation up in its database
        await asyncio.sleep(0.05)
        return await find()

    host.begin, host.conversation = answered, slowly
    t = table(host)
    t.handle(your_turn(4, "play", gameId=2))
    await asyncio.sleep(0.02)
    assert book.data["carried"]["turn"] is None
    if tick:
        await host.session.settle_plays()  # what `main._tell_game` begins with
    await asyncio.sleep(0.2)
    t.handle(your_turn(7, "play", gameId=2))
    await asyncio.sleep(0.2)
    assert [x.text.count("代出：") for x in host.turns] == [1, 0]


@pytest.mark.parametrize("killed", [False, True])
async def test_moves_that_never_went_out_are_nobody_elses(host, tmp_path, killed):
    """The step was called off, or the plugin killed, before the host had it: the next step of another kind, which does
    not have them, does not count as having told them."""
    book, find = host.diary, host.conversation
    book.play_seen(2, 1, "叫 0 分（不叫）", by_school=True)

    async def slowly():
        await asyncio.sleep(5)

    host.conversation = slowly
    t = table(host)
    t.handle(your_turn(4, "play", gameId=2))
    await asyncio.sleep(0.02)
    assert book.data["carried"]["turn"] is None
    if killed:
        book.save()
        book = host.diary = Diary(tmp_path)
        host.session = SchoolSession(host, book, alert=host.alerts.append)
    t.stop()
    await asyncio.sleep(0.02)
    host.conversation = find
    assert await host.session.think("在斗地主社", "seat", "去不去", host.session._clock() + 5) == "好的"
    host.results[host.turns[-1].id] = True
    host.session.turns.clear()
    await host.session.settle_plays()
    assert list(book.plays(2)) == ["2:1"]


async def test_a_host_still_loading_is_not_a_conversation_that_cannot_be_opened(host):
    """Restarted with a summary still to be sent back, and its chats come later than the tick looks."""
    now = host.session._clock()
    item = host.diary.add("lesson:1", "lesson", start=now - 60, end=now, conv="school", facts={"what": "课"}, back=now)
    host.loading = 0.2
    step = asyncio.ensure_future(host.session.think("在斗地主社", "turn", "轮到你", now + 20))
    await asyncio.sleep(0.05)
    assert await host.session.send_back(item, "小结", 5, kind="课后") == "好的"
    assert await step == "好的" and host.alerts == [] and host.session.why_closed is None


async def test_sending_back_to_a_chat_that_is_gone_still_tells_the_owner(host):
    now = host.session._clock()
    item = host.diary.add("lesson:1", "lesson", start=now - 60, end=now, conv="school", facts={"what": "课"}, back=now)

    async def gone():
        raise CannotOpen("找不到你私聊所在的平台")

    host.conversation = gone
    assert await host.session.send_back(item, "小结", 5, kind="课后") is None
    assert host.alerts == ["找不到你私聊所在的平台"] and host.session.why_closed


# ---- listening: a step that needs no answer


def listen(h, text="第 1 段课文", seconds=2.05):
    return h.session.think("课上", "listen", text, h.session._clock() + seconds)


EMPTY = "All chat models failed: EmptyModelOutputError: OpenAI completion has no usable output."
OUT_OF_TIME = "All chat models failed: APITimeoutError: Request timed out."
FAILED = "All chat models failed: BadRequestError: content_filter, Timeout or not"


@pytest.mark.parametrize("how", ["slow", "thoughts", EMPTY, OUT_OF_TIME])
async def test_nothing_said_while_listening_is_not_a_failing_model(host, monkeypatch, how):
    """Too slow, only thoughts, an empty answer, the host's own time limit: nobody waited for an answer."""
    monkeypatch.setattr(ss, "MIN_LEFT", 0.0)
    for _ in range(5):
        host.plan = [how]
        r = await listen(host, seconds=0.03)
        assert not r and r.handed
    assert host.alerts == [] and host.session._fails == 0
    # It does not make good what failed before either.
    host.plan = [FAILED, FAILED, how, FAILED]
    for _ in range(4):
        await listen(host, seconds=0.03)
    assert len(host.alerts) == 1


async def test_a_model_that_fails_while_listening_is_told_to_the_owner_once(host):
    host.plan = [FAILED] * 5
    for n in range(5):
        await listen(host)
        assert len(host.alerts) == (n >= 2)
    assert "模型" in host.alerts[0]
    assert await listen(host) == "好的" and host.session._fails == 0


@pytest.mark.parametrize("how", ["thoughts", EMPTY, OUT_OF_TIME])
async def test_asked_for_an_answer_nothing_is_still_a_failure(host, how):
    host.plan = [how] * 3
    for _ in range(3):
        await ask(host)
    assert len(host.alerts) == 1


async def test_words_of_a_listening_that_was_stopped_come_to_nothing(host, monkeypatch):
    """It did not stop, and answers in the middle of the next step: that step has its own answer, and there is nothing
    to put right, because nothing was meant to be sent."""
    monkeypatch.setattr(ss, "MIN_LEFT", 0.0)
    host.obeys = False
    host.plan = ["slow", "slow"]
    assert not await listen(host, seconds=0.03)
    old = host.turns[-1]
    step = asyncio.create_task(ask(host))
    await asyncio.sleep(0.03)
    host.session.done(old.id, "completed", "听课时的话")
    await asyncio.sleep(0.03)
    assert not step.done()
    host.session.done(host.turns[-1].id, "completed", "我的回答")
    assert await step == "我的回答"
    await ask(host)
    assert not any("更正" in t.text for t in host.turns)


async def test_the_time_for_listening_can_become_shorter(host):
    until = [host.session._clock() + 60]
    host.plan = ["slow"]
    step = asyncio.create_task(host.session.think("课上", "listen", "第 1 段课文", lambda: until[0]))
    await asyncio.sleep(0.05)
    assert host.stopped == []
    until[0] = host.session._clock()
    r = await asyncio.wait_for(step, 1)
    assert not r and r.handed and host.stopped == [host.turns[-1].id]


async def test_shut_in_the_middle_of_a_lesson_and_open_again(host):
    """Nothing else listens in her place; the owner hears of it once; what came meanwhile is given when it opens."""
    now, said = host.session._clock, []

    async def send(body):
        said.append(body)
        return {"ok": True}

    room = Classroom("小甲", {}, host.session.place("课上"), send, clock=now, rand=lambda: 1.0, diary=host.diary)
    monkey = pytest.MonkeyPatch()
    monkey.setattr("school.classroom.QUIET_S", 0.0)

    async def passage(n):
        room.handle(event(n, {"kind": "segment", "index": n, "text": f"课文{n}号"}))
        await asyncio.sleep(0.2)
        assert not room.busy

    try:
        room.handle(in_class())
        await passage(1)
        host.plan = ["refuse", "refuse"]
        for n in (2, 3, 4):
            await passage(n)
        assert len(host.alerts) == 1 and "打不开" in host.alerts[0] and len(host.turns) == 3
        host.skip += 601
        await passage(5)
        given = "\n".join(t.text for t in host.turns if t.id in host.history)
        assert [given.count(f"课文{n}号") for n in range(1, 6)] == [1] * 5
        assert said == [] and len(host.alerts) == 1 and host.session.why_closed is None
        await passage(6)
        assert "课文6号" in host.turns[-1].text and "课文5号" not in host.turns[-1].text
    finally:
        room.stop()
        monkey.undo()


async def test_a_step_that_begins_shows_that_the_others_only_waited(host, monkeypatch):
    """The owner's answer has just ended and the host begins the first of what queued behind it: the others may come
    any moment, however long ago somebody last looked whether the owner is being answered."""
    monkeypatch.setattr(ss, "MIN_LEFT", 0.0)
    for _ in range(3):
        host.plan = ["queue"]
        await ask(host, seconds=0.02)
    host.skip += ss.LOST_S + 10
    host.begin(host.turns[0])
    assert await ask(host) == "好的"
    assert host.alerts == [] and host.session.why_closed is None and not any(t.lost for t in host.turns)


async def test_a_message_back_to_her_does_not_look_for_lost_steps(host, monkeypatch):
    """Steps the host never began are counted when the next step in class comes, not when a lesson's last message or a
    game's result goes back."""
    monkeypatch.setattr(ss, "MIN_LEFT", 0.0)
    for _ in range(2):
        host.plan = ["queue"]
        await ask(host, seconds=0.02)
    host.skip += ss.LOST_S + 10
    from school.lastmessage import LastMessage

    await LastMessage(host.session, host.diary, kind="课后小结").send(_over(host))
    assert host.turns[-1].text.startswith("【机器人校园 · 课后】") and host.diary.item("lesson:7")["back"]["done"]
    assert host.alerts == [] and not any(t.lost for t in host.turns)


async def test_a_message_not_wanted_any_more_never_begins(host):
    """The host comes to it between two looks whether it is still wanted."""
    host.plan, wanted = ["queue"], [True]
    turn = asyncio.ensure_future(host.session.turn("课后", 5, kind="k", patient=True, drop=lambda begun: not wanted[0]))
    await asyncio.sleep(0.03)
    wanted[0] = False
    assert host.begin(host.turns[0]) is False and not host.turns[0].reached
    a = await turn
    assert a.reason == "dropped" and not a.handed and host.stopped == []
