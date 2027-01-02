# ruff: noqa: F811 - world is the shared fixture
"""Capture real loopback HTTP requests from the recovery worker and interactive school tool."""

import asyncio

import pytest
from fake_chain import CHAIN
from test_chain import KEY, UNCLEAR, at, world  # noqa: F401
from test_chain_after_midnight import still_on_its_way

from school.chain import ASK, LINES, POEMS, REMINDER
from school.errors import SchoolError
from school.reminder import Reminder

CHECK = "X-School-Chain-Check"


def assert_checks(requests, paths):
    assert [r.path for r in requests] == paths
    for r in requests:
        assert r.method == "GET" and not r.raw
        assert r.headers["Authorization"] == f"Bearer {KEY}"
        assert r.headers["X-School-Hints"] == "1"
        assert r.headers.get(CHECK) == "1"
    assert ASK == {"X-School-Hints": "1"}


async def pending(w, trouble="lost-reply"):
    await w.look("home")
    w.chain.trouble = [trouble]
    assert UNCLEAR in await w.hand_in("home", 11, 4)
    assert all(CHECK not in r.headers for r in w.fake.seen)
    w.fake.seen.clear()


@pytest.mark.parametrize("trouble", ["lost-request", "lost-reply"])
async def test_automatic_lookup_after_restart_and_old_school_ignoring_header(world, trouble):
    await pending(world, trouble)
    world.start()
    world.t += 59
    await world.settle()
    assert not world.fake.seen
    world.t += 1
    await world.settle()
    assert_checks(world.fake.seen, [f"{POEMS}/11"])
    assert not world.open and bool(world.made_up) == (trouble == "lost-reply")
    assert len(world.chain.lines) == 1


async def test_automatic_detail_fallback_checks_today_without_marking_manual_reads(world):
    poem = world.chain.poem(world.chain.date, "冬夜", (1, "寒灯照影夜初长"))
    await world.look("home", CHAIN)
    world.chain.trouble = ["lost-reply"]
    assert UNCLEAR in await world.hand_in("home", poem["id"], 2)
    assert all(CHECK not in r.headers for r in world.fake.seen)
    world.fake.seen.clear()
    world.t += 60
    await world.settle()
    assert_checks(world.fake.seen, [f"{POEMS}/{poem['id']}", CHAIN])
    assert not world.open and not world.made_up


async def test_recovery_of_first_line_checks_each_page_using_the_original_date(world):
    await world.look("home", CHAIN)
    world.chain.trouble = ["lost-reply"]
    assert UNCLEAR in await world.hand_in("home", None, 1)
    day = world.chain.date
    world.t = at("24T00:02")
    world.start()
    world.fake.seen.clear()

    def page(req):
        if "before" not in req.query:
            return 200, {"poems": [], "nextBefore": 77}
        return 200, world.chain._mine(req)

    world.fake.on("GET", POEMS, page)
    await world.settle()
    assert_checks(world.fake.seen, [CHAIN, POEMS, POEMS])
    assert [req.query for req in world.fake.seen[1:]] == [{"date": day}, {"date": day, "before": "77"}]
    assert not world.open and len(world.chain.lines) == 1


async def test_manual_resubmission_recheck_and_tool_reads_never_opt_out(world):
    where = await still_on_its_way(world, True)
    await world.look("home", CHAIN)
    world.t += 61
    await world.hand_in("home", *where)
    assert any(r.path.startswith(POEMS + "/") for r in world.fake.seen)
    for path in (CHAIN, POEMS, f"{POEMS}/11", f"{CHAIN}/unfinished"):
        await world.look("home", f"{path}?{CHECK}=1")
    assert all(CHECK not in r.headers for r in world.fake.seen)


@pytest.mark.parametrize("place", ["library", "poetry"])
async def test_lost_before_arrival_and_repeated_failures_do_not_move_or_extend_a_visit(world, place):
    await pending(world)
    path = f"{POEMS}/11"
    visit = []
    visits = "/v1/me/activities/library" if place == "library" else CHAIN

    def visit_place(req):
        visit[:] = [place, world.t + 300]
        return 200, {"ok": True}

    def failure(req):
        assert req.headers.get("Authorization") == f"Bearer {KEY}"
        if req.headers.get(CHECK) != "1":
            visit[:] = ["poetry", world.t + 300]
        return 503, {"error": {"code": "internal_error", "message": "later"}}

    world.fake.on("GET", visits, visit_place)
    world.fake.on("GET", path, failure)
    start = world.t
    await world.look("home", visits)
    assert CHECK not in world.fake.seen.pop().headers
    real = world.client.request

    async def offline(*args, **kwargs):
        assert args == ("GET", path) and kwargs["headers"].get(CHECK) == "1"
        raise SchoolError("network", 0, "offline")

    world.client.request = offline
    world.t = start + 60
    await world.settle()
    assert not world.fake.seen and world.open[0]["next"] == start + 120
    world.client.request = real
    for count, elapsed in enumerate((120, 420, 1020), 1):
        world.t = start + elapsed
        await world.settle()
        assert_checks(world.fake.seen, [path] * count)
        assert visit == [place, start + 300]
        assert (visit[1] > world.t) == (elapsed < 300)
    assert len(world.chain.lines) == 1 and world.open
    await world.look("home", path)
    assert CHECK not in world.fake.seen[-1].headers
    assert visit == ["poetry", world.t + 300]


async def test_concurrent_recovery_does_not_contaminate_tool_or_reminder(world):
    await pending(world)
    world.t += 60
    active = asyncio.Event()
    release = asyncio.Event()
    real = world.client.request

    async def pause(method, path, **kw):
        if path == f"{POEMS}/11":
            active.set()
            await release.wait()
        return await real(method, path, **kw)

    world.client.request = pause
    task = asyncio.create_task(world.settle())
    try:
        await asyncio.wait_for(active.wait(), timeout=3)
        await world.look("home", CHAIN)
        await world.look("home", POEMS)
        await Reminder(world.store.today).claim(world.client, KEY, world.me, CHAIN)
    finally:
        release.set()
        await task
    assert [r.path for r in world.fake.seen[:-1]] == [CHAIN, POEMS, REMINDER]
    assert all(CHECK not in r.headers for r in world.fake.seen[:-1])
    assert_checks(world.fake.seen[-1:], [f"{POEMS}/11"])
    assert len(world.chain.lines) == 1 and world.fake.calls("POST", LINES) == []


async def test_repeated_cursor_does_not_loop_or_forget_an_unknown_result(world):
    await world.look("home", CHAIN)
    world.chain.trouble = ["lost-request"]
    assert UNCLEAR in await world.hand_in("home", None, 1)
    world.fake.seen.clear()
    world.fake.on("GET", POEMS, 200, {"poems": [], "nextBefore": 77})
    world.t += 60
    await world.settle()
    assert_checks(world.fake.seen, [CHAIN, POEMS, POEMS])
    assert world.open[0]["next"] == world.t + 60
    assert len(world.chain.lines) == 1
