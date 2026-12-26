"""What counts as having told the student something, at every place that writes it down: AstrBot calls the turn a good
one, and something came back (words, or a tool it used) to a request that carried it. `school/heard.py`."""

import asyncio
from types import SimpleNamespace

import pytest
from test_clubtable import your_turn
from test_session import ask, host, table  # noqa: F401 - a fixture

from school import session as ss
from school.diary import Diary
from school.heard import NOTHING, WELL, came_back, in_history, stands, told_by
from school.session import FAILS_ALERT, SchoolSession

NOTE = "【机器人校园 · 你在别处的事】上了一节课《春》"
CALL = [{"id": "1", "function": {"name": "use_school"}}]


def user(text, *notes):
    return {"role": "user", "content": [{"type": "text", "text": t} for t in (text, *notes)]}


def says(text=None, *, think=None, calls=None):
    parts = [{"type": k, k: v} for k, v in (("think", think), ("text", text)) if v]
    return {"role": "assistant", "content": parts or None, "tool_calls": calls}


TOOL = [says(calls=CALL), {"role": "tool", "content": "成功", "tool_call_id": "1"}]
THOUGHTS = says(think="想一想")

# what a turn wrote into the conversation, how it ended, and whether that told the student
TURNS = {
    "words": ([says("好的")], "completed", True),
    "error": ([], "failed", False),
    "stopped": ([], "cancelled", False),
    "nothing at all": ([says()], "failed", False),
    "blank": ([says("  \n")], "completed", False),
    "only thoughts": ([THOUGHTS], "completed", False),
    "length, thoughts": ([says(think="想到一半")], "completed", False),
    "length, nothing": ([], "failed", False),
    "only a tool": ([*TOOL, THOUGHTS], "completed", True),
    "tool, then an error": (TOOL, "failed", False),
    "until no more steps": ([*TOOL * 3, THOUGHTS], "max_steps", True),
    "words, then stopped": ([says("我先"), *TOOL], "cancelled", False),
}


def objects(m):
    """As AstrBot has them while the turn runs."""
    if isinstance(m, dict):
        return SimpleNamespace(**{k: objects(v) for k, v in m.items()})
    return [objects(x) for x in m] if isinstance(m, list) else m


@pytest.mark.parametrize("live", [True, False])
@pytest.mark.parametrize("what", TURNS)
def test_while_the_turn_runs(what, live):
    """1. - 3. The experiences, where it is, and broadcasts: owner's chat, class, club, square."""
    wrote, end, told = TURNS[what]
    messages = [{"role": "system", "content": "你是小甲"}, user("早"), says("早呀"), user("在吗", NOTE), *wrote]
    back = came_back([objects(m) for m in messages] if live else messages, [NOTE])
    assert (back and end in WELL) is told


@pytest.mark.parametrize("what", TURNS)
def test_from_the_history_after_a_restart(what):
    """7. and 8. What was attached is not kept there; the status is AstrBot's."""
    wrote, end, told = TURNS[what]
    status = {"max_steps": "completed"}.get(end, end)
    before = [("message.appended", {"turn_id": "t0", "message": m}) for m in (user("早"), says("早呀"))]
    events = [*before, ("turn.finished", {"turn_id": "t0", "status": "completed"})]
    events += [("message.appended", {"turn_id": "t1", "message": m}) for m in (user("在吗"), *wrote)]
    assert told_by(events, "t1") is None  # still under way, or killed
    events.append(("turn.finished", {"turn_id": "t1", "status": status}))
    assert told_by(events, "t1") is told and told_by(events, "t0") is True and told_by(events, "t2") is None


def test_nothing_attached_is_nothing_told():
    assert came_back([user("在吗"), says("在")], []) is False
    assert came_back([user("在吗"), says("在")], [""]) is False
    assert came_back([], [NOTE]) is False


def test_two_messages_of_the_owner_in_one_turn():
    """10. The first request had it, came back with thoughts only, and the second has both: words count. Words that came
    back before it was there, or for a request that no longer had it, do not."""
    first, second = user("在吗", NOTE), user("怎么不说话")
    assert came_back([first, THOUGHTS, second, says("在的")], [NOTE])
    assert came_back([first, says("在的"), second, THOUGHTS], [NOTE])
    assert not came_back([first, THOUGHTS, second, THOUGHTS], [NOTE])
    assert not came_back([user("在吗"), says("在的"), second | user("还在吗", NOTE), THOUGHTS], [NOTE])
    assert not came_back([user("（前面的话已压缩）"), second, says("在的")], [NOTE])


def test_the_same_note_of_an_earlier_turn_does_not_count():
    assert not came_back([user("在吗", NOTE), says("在的"), user("再说一次", NOTE), THOUGHTS], [NOTE])


@pytest.mark.parametrize("kept", [True, False])
def test_the_host_made_the_conversation_shorter_in_the_middle(kept):
    """The history says whether what this turn began with was still there."""
    rest = [user("（前面的话已压缩）"), *([user("在吗")] if kept else [])]
    events = [
        ("message.appended", {"turn_id": "t1", "message": user("在吗")}),
        ("context.rebased", {"turn_id": "t1", "messages": [{"id": "x", "message": m} for m in rest]}),
        ("message.appended", {"turn_id": "t1", "message": says("在的")}),
        ("turn.finished", {"turn_id": "t1", "status": "completed"}),
    ]
    assert told_by(events, "t1") is kept


def test_a_payload_the_host_threw_away_is_not_a_word():
    assert told_by([("message.appended", {}), ("context.rebased", {}), ("turn.finished", {})], "t1") is None


# the places at school, with what the host does with the turn: see `Host` in test_session.py

PLANS = {"error": False, "empty": False, "thoughts": False, "slow": False, "queue": False, "tool": True, "tools": True}
plans = pytest.mark.parametrize("plan", PLANS)


@pytest.fixture
def quick(monkeypatch):
    monkeypatch.setattr(ss, "MIN_LEFT", 0.0)


@plans
@pytest.mark.parametrize("place", ["课上", "在斗地主社", "在课后广场"])
async def test_an_experience_along_with_a_step(host, quick, plan, place):  # noqa: F811
    """3. Class, the card table and the square."""
    host.diary.add("lesson:1", "lesson", start=1, end=host.session._clock(), conv="old", facts={"what": "语文课《春》"})
    got, begin = [], host.begin

    def attach(t):  # what the hook in main.py does when the turn begins
        ok = begin(t)
        host.session.diary.claim("school", t.id, ids := host.session.diary.for_school("school").ids())
        got.append(ids)
        return ok

    host.begin, host.plan = attach, [plan]
    for _ in range(3):
        await host.session.think(place, "turn", "轮到你", host.session._clock() + 0.05)
    want = [["lesson:1"], []] if PLANS[plan] else [["lesson:1"], ["lesson:1"], []]
    if plan == "queue":  # never began: nothing went out with it
        want = want[1:]
    assert got[: len(want)] == want


@plans
async def test_the_moves_made_for_it(host, quick, plan):  # noqa: F811
    """4. Along with a step at the card table."""
    host.diary.play_seen(1, 1, "不要", by_school=True)
    host.diary.plays_carried(host.diary.plays(1))
    host.plan = [plan]
    reply = await host.session.think("在斗地主社", "turn", "轮到你", host.session._clock() + 0.05)
    host.diary.carried_settled(isinstance(reply, str))  # as the table does
    assert (host.diary.plays(1) == {}) is PLANS[plan]


async def test_moves_a_request_did_not_have_are_told_again(host):  # noqa: F811
    host.diary.play_seen(1, 1, "不要", by_school=True)
    host.diary.plays_carried(host.diary.plays(1))
    host.plan = ["slow"]
    step = asyncio.ensure_future(host.session.think("在斗地主社", "turn", "轮到你", host.session._clock() + 5))
    await asyncio.sleep(0.02)
    host.session.done(host.turns[-1].id, "completed", "1", False)
    assert await step == "1"
    host.diary.carried_settled(True)
    assert len(host.diary.plays(1)) == 1


@plans
@pytest.mark.parametrize("kind", ["lesson", "game"])
async def test_a_summary_or_a_result_sent_back(host, quick, plan, kind):  # noqa: F811
    """5. and 6. Sent again until something comes back; the moves of the game go with its result."""
    d, end = host.diary, host.session._clock()
    if kind == "game":
        d.game_begins(1, [])
        d.play_seen(1, 1, "不要", by_school=True)
        it = d.game_over(1, end=end, facts={"result": "win", "line": "赢了", "mates": []})
    else:
        it = d.add("lesson:1", "lesson", start=1, end=end, conv="school", facts={"what": "语文课《春》"}, back=end)
    host.plan = [plan]
    got = [await host.session.send_back(it, "结束了", 0.05, kind="课后小结") for _ in range(3)]
    if PLANS[plan]:
        assert got == ["", None, None] and len(host.turns) == 1
    else:
        assert got == [None, "好的", None] and len(host.turns) == 2
    assert it["back"]["done"] and d.plays(1) == {}


# 12. a step at school


async def test_only_thoughts_is_no_answer(host):  # noqa: F811
    host.plan = ["thoughts", "tool", "thoughts"]
    first, second, third = [await ask(host) for _ in range(3)]
    assert str(first) == str(third) == "没有回答" and first.handed and second == ""


async def test_only_thoughts_three_times_in_a_row_is_told_to_the_owner(host):  # noqa: F811
    host.plan = ["thoughts"] * (FAILS_ALERT - 1) + ["ok"] + ["thoughts"] * FAILS_ALERT
    for _ in range(FAILS_ALERT * 2 - 1):
        await ask(host)
    assert host.alerts == []
    await ask(host)
    assert len(host.alerts) == 1 and "没有内容" in host.alerts[0]


# a turn that ends only after the time was up


@pytest.mark.parametrize("told", [False, True])
async def test_the_end_of_a_turn_that_did_not_stop(host, quick, told):  # noqa: F811
    """Its result is not sent again while it may still be answered. Then: words told it, only thoughts did not."""
    it = host.diary.game_over(1, end=host.session._clock(), facts={"result": "win", "line": "赢了", "mates": []})
    host.plan, host.obeys = ["slow"], False
    assert await host.session.send_back(it, "打完了", 0.05, kind="在斗地主社") is None
    turn = host.turns[0].id
    host.alive.add(turn)
    assert await host.session.send_back(it, "打完了", 0.05, kind="在斗地主社") is None and len(host.turns) == 1
    host.alive.clear()
    host.session.done(turn, *(("completed", "赢啦") if told else (NOTHING, "", False)))
    assert await host.session.send_back(it, "打完了", 5, kind="在斗地主社") == (None if told else "好的")
    assert len(host.turns) == (1 if told else 2) and it["back"]["done"]


# a turn under way when the plugin was loaded again


@pytest.mark.parametrize("place", ["home", "school"])
@pytest.mark.parametrize("told", [False, True])
async def test_the_plugin_was_loaded_again_meanwhile(host, tmp_path, place, told):  # noqa: F811
    """AstrBot goes on with the turn: what went along with it is not told a second time as long as it may be answered,
    and the new instance hears its end."""
    host.diary.add("lesson:1", "lesson", start=1, end=host.session._clock(), conv="old", facts={"what": "语文课《春》"})
    host.diary.claim(place, "t1", ["lesson:1"], [5] if place == "home" else [])
    host.diary.close()
    d = host.diary = Diary(tmp_path)
    s = host.session = SchoolSession(host, d, alert=host.alerts.append)
    host.alive.add("t1")
    await s.settle(place)
    await s.settle_casts()
    assert d.status(place, "lesson:1") == "claimed"
    host.alive.clear()
    if place == "school":
        s.done("t1", "completed" if told else NOTHING, "好的" if told else "", told)
    else:
        d.finish("t1", told)
        assert d.cast_free(5) is not told
    await s.settle(place)
    assert d.status(place, "lesson:1") == ("told" if told else None)


async def test_a_turn_of_before_that_is_just_ending_is_waited_for(host, monkeypatch):  # noqa: F811
    monkeypatch.setattr(ss, "STOP_WAIT_S", 0.5)
    d = host.diary
    d.add("lesson:1", "lesson", start=1, end=host.session._clock(), conv="x", facts={"what": "语文课《春》"})
    d.claim("home", "t1", ["lesson:1"])
    host.alive.add("t1")
    asyncio.get_running_loop().call_later(0.05, host.results.__setitem__, "t1", False)
    await host.session.settle("home")
    assert d.status("home", "lesson:1") is None


async def test_at_the_table_it_uses_a_tool_and_says_nothing(host):  # noqa: F811
    """4. The whole way: the school's turn, the session and the next step."""
    host.diary.play_seen(2, 1, "叫 0 分（不叫）", by_school=True)
    host.plan = ["tool"]
    t = table(host)
    t.handle(your_turn(4, "play", gameId=2))
    await asyncio.sleep(0.05)
    t.handle(your_turn(7, "play", gameId=2))
    await asyncio.sleep(0.05)
    assert [x.text.count("代出：叫 0 分") for x in host.turns[:2]] == [1, 0]


# ---- whether a step stands in the conversation


def added(i, turn, m):
    return (i, "message.appended", {"turn_id": turn, "message": m})


def again(i, turn, *messages):
    return (i, "context.rebased", {"turn_id": turn, "messages": [{"id": k, "message": m} for k, m in messages]})


EARLIER = [added("e1", "t0", user("第 1 段")), added("e2", "t0", says("[沉默]"))]
STEP = user("第 2 段", "记忆")
HISTORIES = {
    "added": ([added("e3", "t1", STEP)], True),
    "answered": ([added("e3", "t1", STEP), added("e4", "t1", says("好"))], True),
    "never begun": ([], False),
    "only an answer": ([added("e4", "t1", says("好"))], False),
    # Another plugin changed what was said before: the host writes everything again, the step at the end.
    "written again with it": ([again("e3", "t1", ("n1", user("第一段")), ("e2", says("[沉默]")), ("n3", STEP))], True),
    "written again, then an answer": (
        [again("e3", "t1", ("n1", user("第一段")), ("n3", STEP)), added("e4", "t1", says("好"))],
        True,
    ),
    # Later: kept, changed a little, taken out to make it shorter, everything thrown away.
    "kept": ([added("e3", "t1", STEP), again("e5", "t2", ("e3", STEP), ("n6", user("第 3 段")))], True),
    "kept, a note changed": ([added("e3", "t1", STEP), again("e5", "t1", ("n9", user("第 2 段", "短记录")))], True),
    "shortened": ([added("e3", "t1", STEP), again("e5", "t2", ("n7", user("前面的摘要")))], False),
    "written again with it, then shortened": (
        [again("e3", "t1", ("n3", STEP)), again("e5", None, ("n7", user("前面的摘要")))],
        False,
    ),
    "reset": ([added("e3", "t1", STEP), again("e5", None)], False),
    "written again before it": ([again("e3", "t9", ("e1", user("第 1 段"))), added("e4", "t1", STEP)], True),
    "written again by another turn": ([again("e3", "t9", ("e1", user("第 1 段")))], False),
}


@pytest.mark.parametrize("what", HISTORIES)
def test_whether_a_step_stands_in_the_conversation(what):
    events, there = HISTORIES[what]
    assert stands([*EARLIER, *events], "t1") is there


@pytest.mark.parametrize("what", HISTORIES)
async def test_it_is_looked_up_in_every_kind_of_record_the_host_keeps(what):
    """The host gives its records one type at a time, the latest first."""
    events, there = HISTORIES[what]
    records = [
        SimpleNamespace(seq=n, event_id=i, type=kind, payload=p) for n, (i, kind, p) in enumerate([*EARLIER, *events])
    ]

    async def of_type(kind):
        return [r for r in reversed(records) if r.type == kind]

    assert await in_history(of_type, "t1") is there
