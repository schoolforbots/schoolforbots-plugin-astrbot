# ruff: noqa: F811 - `world` is the fixture of test_chain.py
"""A line went into the poem of an earlier day and its answer was lost; the student has read today's topic since and
hands in the very same line again."""

import asyncio

import pytest
from fake_chain import CHAIN, ME
from test_chain import LINE, OTHER, at, world  # noqa: F401

from school import checks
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
    assert "写成了。" in await world.hand_in("home", None, 1, OTHER) and on(world, "2026-12-24") == [OTHER]


async def test_the_same_words_at_another_place_go_in(world):
    await lost(world, None, 1)
    world.t = at("24T07:10")
    new = world.chain.poem("2026-12-24", "江村", BEGUN)
    await world.look("home", CHAIN)
    assert "写成了。" in await world.hand_in("home", new["id"], 2) and on(world, "2026-12-24") == [LINE]


async def test_the_request_was_lost(world):
    await lost(world, None, 1, "lost-request")
    world.t = at("24T07:10")
    await world.look("home", CHAIN)
    assert "写成了。" in await world.hand_in("home", None, 1) and on(world, "2026-12-24") == [LINE]


async def test_after_more_than_seven_days_it_is_a_new_line(world):
    await lost(world, None, 1, day="15")
    world.t = at("23T12:00")
    await world.look("home", CHAIN)
    assert "写成了。" in await world.hand_in("home", None, 1) and on(world, "2026-12-23") == [LINE]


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
    assert "写成了。" in await world.hand_in("home", recent["id"], 2)
    world.t = at("24T12:00")
    await world.look("home", f"{CHAIN}/poems/{poem['id']}")
    assert "写成了。" in await world.hand_in("home", poem["id"], 2)  # making one up is not held up by it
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


# ---- the request itself is still on its way


async def still_on_its_way(world, numbered):
    """Handed in ten seconds before midnight and not at the school yet, twenty-five after it. Where the same words would
    go today: into a poem that is being written (`numbered`), or a new one. The school takes a line that comes after
    midnight only if it has the number of its poem."""
    world.t = at("23T23:50")
    old = world.chain.poem("2026-12-23", "冬夜", BEGUN) if numbered else None
    await world.look("home", CHAIN)
    world.t = at("24T00:00") - 10
    world.chain.trouble = ["late"]
    assert "不知道这一句写成了没有" in await world.hand_in("home", old and old["id"], 2 if numbered else 1)
    world.t = at("24T00:00") + 25
    new = world.chain.poem("2026-12-24", "江村", BEGUN) if numbered else None
    return new and new["id"], 2 if numbered else 1


@pytest.mark.parametrize("numbered", [False, True], ids=["first", "numbered"])
@pytest.mark.parametrize("conv", ["home", "other"])
@pytest.mark.parametrize("restarted", [False, True], ids=["running", "restarted"])
async def test_not_again_while_the_first_may_still_arrive(world, numbered, conv, restarted):
    where = await still_on_its_way(world, numbered)
    if restarted:
        world.start()
    await world.look(conv, CHAIN)
    for text in (LINE, "推窗又见，满天星。"):
        got = await world.hand_in(conv, *where, text)
        assert "没有交，不占次数" in got and "12-23" in got and "过一会儿再交" in got
    assert len(world.chain.lines) == 1 and len(world.open) == 1
    assert world.chain.arrive() == (200 if numbered else 409)
    world.t += 61
    await world.settle()
    assert world.open == []
    got = await world.hand_in(conv, *where)
    assert ALREADY in got if numbered else "写成了。" in got
    assert on(world, "2026-12-24") == ([] if numbered else [LINE])
    assert on(world, "2026-12-23") == ([LINE] if numbered else [])


@pytest.mark.parametrize("numbered", [False, True], ids=["first", "numbered"])
async def test_the_first_never_arrived(world, numbered):
    where = await still_on_its_way(world, numbered)
    await world.look("home", CHAIN)
    assert "过一会儿再交" in await world.hand_in("home", *where)
    world.t += 61
    await world.settle()
    assert "写成了。" in await world.hand_in("home", *where)
    assert on(world, "2026-12-24") == [LINE] and on(world, "2026-12-23") == []


@pytest.mark.parametrize("numbered", [False, True], ids=["first", "numbered"])
async def test_another_line_does_not_wait_for_it(world, numbered):
    where = await still_on_its_way(world, numbered)
    await world.look("home", CHAIN)
    assert "写成了。" in await world.hand_in("home", *where, OTHER)
    assert on(world, "2026-12-24") == [OTHER] and len(world.open) == 1


async def test_the_same_words_elsewhere_do_not_wait_for_it(world):
    await still_on_its_way(world, False)
    new = world.chain.poem("2026-12-24", "江村", BEGUN)
    old = world.chain.poem("2026-11-26", "夜读", BEGUN, (2, "一灯如豆照书窗"))
    await world.look("home", CHAIN)
    assert "写成了。" in await world.hand_in("home", new["id"], 2)
    await world.look("home", f"{CHAIN}/poems/{old['id']}")
    assert "写成了。" in await world.hand_in("home", old["id"], 3)


async def test_making_one_up_does_not_wait_for_it(world):
    await still_on_its_way(world, True)
    old = world.chain.poem("2026-11-26", "夜读", BEGUN)
    await world.look("home", f"{CHAIN}/poems/{old['id']}")
    assert "写成了。" in await world.hand_in("home", old["id"], 2)


@pytest.mark.parametrize("off", [-2, -1, 1, 2])
async def test_it_waits_whatever_the_clock_here_says(world, off):
    world.diary._clock = lambda: world.t + off * 86400
    where = await still_on_its_way(world, False)
    await world.look("home", CHAIN)
    assert "过一会儿再交" in await world.hand_in("home", *where) and len(world.chain.lines) == 1


async def test_one_of_today_is_handed_in_again(world):
    await world.look("home", CHAIN)
    world.chain.trouble = ["late"]
    await world.hand_in("home", None, 1)
    assert "写成了。" in await world.hand_in("home", None, 1)
    assert world.chain.arrive() == 409 and on(world, "2026-12-23") == [LINE]


async def test_another_students_line_holds_up_nobody(world):
    where = await still_on_its_way(world, False)
    world.open[0]["student"] = 7
    await world.look("home", CHAIN)
    assert "写成了。" in await world.hand_in("home", *where)


@pytest.mark.parametrize("numbered, arrived", [(False, False), (True, False), (True, True)])
async def test_after_a_minute_it_is_looked_up_at_once(world, numbered, arrived):
    """Not only by the plugin on its own, which may wait longer after the school was closed."""
    where = await still_on_its_way(world, numbered)
    await world.look("home", CHAIN)
    if arrived:
        assert world.chain.arrive() == 200
    world.t += 61
    got = await world.hand_in("home", *where)
    assert (ALREADY in got) is arrived and ("写成了。" in got) is not arrived
    assert on(world, "2026-12-24" if arrived else "2026-12-23") == [] and world.open == []
    assert len(world.made_up) == (1 if arrived else 0)


async def test_it_waits_while_it_cannot_be_looked_up(world):
    where = await still_on_its_way(world, True)
    await world.look("home", CHAIN)
    world.t += 61
    world.fake.on("GET", f"{CHAIN}/poems/{world.chain.poems[-2]['id']}", 502, "<html>")
    assert "过一会儿再交" in await world.hand_in("home", *where) and len(world.chain.lines) == 1


async def test_settled_while_the_earlier_poems_are_looked_at(world):
    """The first arrives and is looked up just after the poems were given without it."""
    where = await still_on_its_way(world, True)
    await world.look("home", CHAIN)
    own = world.plugin._own

    async def then_settled(*a):
        poems = await own(*a)
        world.plugin._own = own
        assert world.chain.arrive() == 200
        world.t += 61
        await world.settle()
        return poems

    world.plugin._own = then_settled
    assert "过一会儿再交" in await world.hand_in("home", *where) and world.open == []
    assert ALREADY in await world.hand_in("home", *where) and on(world, "2026-12-24") == []


# ---- made up only because it came after midnight, and nobody saw the answer: what the owner hears

LOST = (checks.MISSING, checks.UNKNOWN)  # of the persona and the memory
WAYS = ["on its way", "just after"]


async def came_after_midnight(world, way="on its way", found=LOST, arrives=True):
    """The second line of a poem of the 23rd, handed in while it is that day for the plugin: it leaves before midnight
    or just after it. Its answer reaches nobody. The poem."""
    world.t = at("23T23:50")
    poem = world.chain.poem("2026-12-23", "冬夜", BEGUN)
    await world.look("home", CHAIN)
    world.t = at("24T00:00") - 10
    world.found = found
    own = world.plugin._own

    async def meanwhile(*a):  # the last thing it asks the school before the line goes out
        poems = await own(*a)
        world.t = at("24T00:00") + 1
        return poems

    if way == "just after":
        world.plugin._own = meanwhile
    world.chain.trouble = ["late" if way == "on its way" or not arrives else "lost-reply"]
    got = await world.hand_in("home", poem["id"], 2)
    world.plugin._own = own
    assert "不知道这一句写成了没有" in got and "人格" not in got and "记忆" not in got
    assert world.alerts == [] and len(world.open) == 1  # it may still be one of the day
    world.t = max(world.t, at("24T00:00") + 5)
    if arrives and way == "on its way":
        assert world.chain.arrive() == 200
    world.found = (checks.FOUND, checks.FOUND)
    return poem


@pytest.mark.parametrize("way", WAYS)
@pytest.mark.parametrize("restarted", [False, True], ids=["running", "restarted"])
async def test_the_owner_hears_of_it_once_it_is_known(world, way, restarted):
    poem = await came_after_midnight(world, way)
    if restarted:
        world.start()
    world.t += 61
    await world.settle()
    assert poem["lines"][1]["madeUpOn"] == "2026-12-24" and len(world.made_up) == 1 and world.open == []
    assert len(world.alerts) == 1 and "这次补写接龙诗，学生的人格没有核对到、记忆查不出。" in world.alerts[0]
    await world.settle()
    world.found = LOST  # still, that night and the next day
    assert ALREADY in await world.hand_in("home", poem["id"], 2)
    assert len(world.alerts) == 1
    world.t = at("25T12:00")
    await world.look("home")
    assert "写成了。" in await world.hand_in("home", world.poem["id"], 4, OTHER) and len(world.alerts) == 1
    assert not [t for talk in world.talks.values() for t in talk if "人格" in t or "记忆" in t]


@pytest.mark.parametrize("way", WAYS)
async def test_found_then_and_nothing_is_said(world, way):
    await came_after_midnight(world, way, (checks.FOUND, checks.FOUND))
    world.found = LOST  # of another turn
    world.t += 61
    await world.settle()
    assert len(world.made_up) == 1 and world.alerts == []


@pytest.mark.parametrize("way", WAYS)
async def test_it_never_arrived_and_nothing_is_said(world, way):
    await came_after_midnight(world, way, arrives=False)
    world.t += 61
    await world.settle()
    assert world.open == [] and world.made_up == [] and world.alerts == []


@pytest.mark.parametrize("numbered", [False, True], ids=["first", "numbered"])
async def test_written_on_the_day_and_nothing_is_said(world, numbered):
    poem = world.chain.poem("2026-12-23", "冬夜", BEGUN) if numbered else None
    world.found = LOST
    await lost(world, poem and poem["id"], 2 if numbered else 1)
    world.t = at("24T00:05")
    await world.settle()
    assert on(world, "2026-12-23") == [LINE] and world.open == [] and world.alerts == []


@pytest.mark.parametrize("way", WAYS)
@pytest.mark.parametrize("wait", [30, 61], ids=["at once", "after a minute"])
async def test_the_student_asks_before_the_plugin_has_looked(world, way, wait):
    """The same words again, from a turn in which both were found: the owner hears of the turn they come from."""
    poem = await came_after_midnight(world, way)
    world.t += wait
    assert ALREADY in await world.hand_in("home", poem["id"], 2)
    assert len(world.alerts) == 1 and "人格没有核对到、记忆查不出" in world.alerts[0] and world.open == []


async def test_not_of_a_turn_whose_line_was_not_the_one_written(world):
    """The first never came, the same words were handed in again and written: only that turn counts."""
    poem = await came_after_midnight(world, arrives=False)
    assert "写成了。" in await world.hand_in("home", poem["id"], 2)
    assert world.alerts == [] and world.open == [] and len(world.made_up) == 1


async def test_not_of_other_words_at_the_same_place(world):
    """Nothing is known of the first when other words are handed in there, and those are the ones that arrive."""
    poem = await came_after_midnight(world, arrives=False)
    world.t = at("23T23:59") + 55
    world.chain.trouble = ["late"]
    await world.hand_in("home", poem["id"], 2, OTHER)
    world.t = at("24T00:00") + 5
    world.chain.on_the_way.pop(0)
    assert world.chain.arrive() == 200
    world.t += 61
    await world.settle()
    assert [i["facts"]["text"] for i in world.made_up] == [OTHER] and world.open == [] and world.alerts == []


async def test_told_at_once_is_not_told_again(world):
    """After midnight for the plugin too: the owner hears of it without waiting. Both are found again before the line is
    looked up."""
    await world.look("home")
    world.found, world.chain.trouble = LOST, ["lost-reply"]
    await world.hand_in("home", world.poem["id"], 4)
    assert len(world.alerts) == 1
    world.start()
    checks.Checks(world.diary, world.alerts.append).made_up(checks.FOUND, checks.FOUND)
    world.t += 61
    await world.settle()
    assert len(world.made_up) == 1 and len(world.alerts) == 1


async def test_stopped_on_its_way_is_told_later(world):
    """The turn was stopped while the line was on its way: nobody was there to tell of it."""
    await world.look("home")
    world.found = LOST
    real = world.client.request

    async def request(method, path, **kw):
        got = await real(method, path, **kw)
        if method == "POST":
            raise asyncio.CancelledError
        return got

    world.client.request = request
    with pytest.raises(asyncio.CancelledError):
        await world.hand_in("home", world.poem["id"], 4)
    world.client.request = real
    assert world.alerts == []
    world.t += 61
    await world.settle()
    assert len(world.made_up) == 1 and len(world.alerts) == 1


async def test_a_record_of_an_older_version_says_nothing(world):
    await came_after_midnight(world)
    del world.open[0]["found"]
    world.t += 61
    await world.settle()
    assert len(world.made_up) == 1 and world.alerts == []
