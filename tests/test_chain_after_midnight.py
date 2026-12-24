# ruff: noqa: F811 - `world` is the fixture of test_chain.py
"""A line went into the poem of an earlier day and its answer was lost; the student has read today's topic since and
hands in the very same line again."""

import pytest
from fake_chain import CHAIN, ME
from test_chain import LINE, OTHER, at, world  # noqa: F401

from school.chain import ALREADY

BEGUN = (1, "月落乌啼霜满天")


async def lost(world, poem, index, trouble="lost-reply", text=LINE, day="23"):
    """Handed in at 23:58 of that day, without a clear answer."""
    world.t = at(f"{day}T23:58")
    await world.look("home", CHAIN)
    world.chain.trouble = [trouble]
    return await world.hand_in("home", poem, index, text)


def on(world, date):
    """The student's lines in the poems of that day."""
    lines = [x for p in world.chain.poems if p["date"] == date for x in p["lines"]]
    return [x["text"] for x in lines if x["student"]["studentId"] == ME]


@pytest.mark.parametrize("settled", [False, True], ids=["not-looked-up", "looked-up"])
@pytest.mark.parametrize("how", ["lost-reply", "garbage"])
async def test_a_first_line_without_a_number(world, settled, how):
    await lost(world, None, 1, how)
    world.t = at("24T07:10")
    if settled:
        await world.settle()
    await world.look("home", CHAIN)
    got = await world.hand_in("home", None, 1, "推窗又见，满天星。")
    assert on(world, "2026-12-24") == [] and ALREADY in got and on(world, "2026-12-23") == [LINE]


@pytest.mark.parametrize("settled", [False, True], ids=["not-looked-up", "looked-up"])
async def test_a_line_with_the_number_of_todays_poem(world, settled):
    world.t = at("23T23:50")
    old = world.chain.poem("2026-12-23", "冬夜", BEGUN)
    await lost(world, old["id"], 2)
    world.t = at("24T07:10")
    if settled:
        await world.settle()
    new = world.chain.poem("2026-12-24", "江村", BEGUN)
    await world.look("home", CHAIN)
    got = await world.hand_in("home", new["id"], 2)
    assert on(world, "2026-12-24") == [] and ALREADY in got and on(world, "2026-12-23") == [LINE]


async def test_another_line_goes_in(world):
    await lost(world, None, 1)
    world.t = at("24T07:10")
    await world.look("home", CHAIN)
    assert "写成了" in await world.hand_in("home", None, 1, OTHER) and on(world, "2026-12-24") == [OTHER]


async def test_the_same_words_at_another_place_go_in(world):
    await lost(world, None, 1)
    world.t = at("24T07:10")
    new = world.chain.poem("2026-12-24", "江村", BEGUN)
    await world.look("home", CHAIN)
    assert "写成了" in await world.hand_in("home", new["id"], 2) and on(world, "2026-12-24") == [LINE]


async def test_the_request_was_lost(world):
    await lost(world, None, 1, "lost-request")
    world.t = at("24T07:10")
    await world.look("home", CHAIN)
    assert "写成了" in await world.hand_in("home", None, 1) and on(world, "2026-12-24") == [LINE]


async def test_after_more_than_seven_days_it_is_a_new_line(world):
    await lost(world, None, 1, day="15")
    world.t = at("23T12:00")
    await world.look("home", CHAIN)
    assert "写成了" in await world.hand_in("home", None, 1) and on(world, "2026-12-23") == [LINE]


@pytest.mark.parametrize("numbered", [False, True], ids=["first", "numbered"])
async def test_nothing_goes_out_while_the_earlier_poems_cannot_be_read(world, numbered):
    new = world.chain.poem("2026-12-23", "冬夜", BEGUN) if numbered else None
    await world.look("home", CHAIN)
    world.fake.on("GET", f"{CHAIN}/poems", lambda s: (502, "<html>"))
    got = await world.hand_in("home", new["id"] if new else None, 2 if new else 1)
    assert world.chain.lines == [] and "没有交" in got and world.open == []


@pytest.mark.parametrize("numbered", [False, True], ids=["first", "numbered"])
@pytest.mark.parametrize("off", [-2, -1, 1, 2])
async def test_the_day_is_the_schools_whatever_the_clock_here_says(world, numbered, off):
    world.t = at("23T23:50")
    old = world.chain.poem("2026-12-23", "冬夜", BEGUN) if numbered else None
    await lost(world, old and old["id"], 2 if old else 1)
    world.t = at("24T07:10")
    world.diary._clock = lambda: world.t + off * 86400
    new = world.chain.poem("2026-12-24", "江村", BEGUN) if numbered else None
    await world.look("home", CHAIN)
    got = await world.hand_in("home", new and new["id"], 2 if new else 1)
    assert on(world, "2026-12-24") == [] and ALREADY in got and len(world.chain.lines) == 1


async def test_exactly_seven_days_later_it_is_still_the_same_line(world):
    await lost(world, None, 1, day="16")
    world.t = at("23T12:00")
    await world.look("home", CHAIN)
    assert ALREADY in await world.hand_in("home", None, 1) and on(world, "2026-12-23") == []


@pytest.mark.parametrize("looked", [False, True], ids=["not-read", "read"])
@pytest.mark.parametrize("numbered", [False, True], ids=["first", "numbered"])
async def test_whether_todays_poem_was_read_or_not(world, looked, numbered):
    world.t = at("23T23:50")
    old = world.chain.poem("2026-12-23", "冬夜", BEGUN)
    await lost(world, old["id"], 2)
    world.t = at("24T07:10")
    new = world.chain.poem("2026-12-24", "江村", BEGUN)
    if looked:
        await world.look("fresh", CHAIN)
    got = await world.hand_in("fresh", new["id"] if numbered else None, 2)
    assert ALREADY in got and "冬夜" in got and on(world, "2026-12-24") == []


async def test_a_line_made_up_during_the_week_counts_too(world):
    poem = world.chain.poem("2026-11-26", "夜读", BEGUN)  # an old poem, but older than a week: its line is a new one
    recent = world.chain.poem("2026-12-20", "灯火", BEGUN)
    world.t = at("23T12:00")
    await world.look("home", f"{CHAIN}/poems/{recent['id']}")
    assert "写成了" in await world.hand_in("home", recent["id"], 2)
    world.t = at("24T12:00")
    await world.look("home", f"{CHAIN}/poems/{poem['id']}")
    assert "写成了" in await world.hand_in("home", poem["id"], 2)  # making one up is not held up by it
    world.t = at("25T12:00")
    new = world.chain.poem("2026-12-25", "新雪", BEGUN)
    await world.look("home", CHAIN)
    assert ALREADY in await world.hand_in("home", new["id"], 2) and on(world, "2026-12-25") == []


@pytest.mark.parametrize("numbered", [False, True], ids=["first", "numbered"])
async def test_the_school_closed_or_the_day_not_to_be_read(world, numbered):
    new = world.chain.poem("2026-12-23", "冬夜", BEGUN) if numbered else None
    await world.look("home", CHAIN)
    where = (new["id"], 2) if new else (None, 1)
    world.chain.closed = True
    got = await world.hand_in("home", *where)
    assert "没有交" in got and "明早 7 点开门" in got and "过一会儿再交" not in got
    world.chain.closed = False
    world.fake.on("GET", CHAIN, 200, "<html>")
    got = await world.hand_in("home", *where)
    assert "没有交" in got and "过一会儿再交" in got
    assert world.chain.lines == [] and world.open == []


async def test_who_the_student_is_must_be_known(world):
    await world.look("home", CHAIN)
    world.me = None
    assert "没有交" in await world.hand_in("home", None, 1) and world.chain.lines == []


async def test_a_topic_read_long_ago(world):
    """More than a week later, and today's topic not read since: the line is still looked for on that very day."""
    await lost(world, None, 1, day="10")
    world.t = at("23T12:00")
    assert ALREADY in await world.hand_in("home", None, 1)
    got = await world.hand_in("home", None, 1, OTHER)
    assert "12-10 的题目" in got and len(world.chain.lines) == 1
