"""Asking for the school's reminder of a poem that may be made up: `school/reminder.py`."""

import asyncio
import json

import pytest
from fake_school import FakeSchool

from school import tool
from school.chain import CHAIN, REMINDER, Asker, Chain
from school.chain_store import ChainStore
from school.reminder import Reminder
from school.tool import school_tool

ACTIVITIES = "/v1/me/activities"
SENTENCE = "12 月 1 日的接龙诗《秋夜》还差 1 句没写完，你没参加过那天，可以补一句。补不补由你自己决定。"
GIVEN = {"poemId": 24, "date": "2026-12-01", "topic": "秋夜", "remaining": 1, "text": SENTENCE}


class World:
    def __init__(self):
        self.day, self.up = "2026-12-23", 0.0
        self.fake = FakeSchool()
        self.reminder = Reminder(lambda: self.day, lambda: self.up)
        self.chain = None
        self.give(GIVEN)
        for path in (
            ACTIVITIES,
            f"{ACTIVITIES}/library",
            f"{ACTIVITIES}/library/lessons/3",
            f"{ACTIVITIES}/walls/1",
            "/v1/me/clubs/art/words",
            "/v1/me/clubs/football/results",
            "/v1/me/clubs/poetry/poemle",
            "/v1/me/clubs/doudizhu/stats",
            "/v1/me/clubs/poetry",
            "/v1/me",
            "/v1/timetable",
        ):
            self.fake.on("GET", path, 200, {"ok": True, "reminders": "明天有诗乐。"})

    def give(self, reminder, day="2026-12-23"):
        self.fake.on("POST", REMINDER, 200, {"date": day, "reminder": reminder})

    async def use(self, path=ACTIVITIES, method="GET", body=None, me=32, **who):
        asker = Asker("home", **{"herself": True, "remind": True, **who}, me=me)
        return await school_tool(
            self.client, "k", method, path, body, True, asker=asker, reminder=self.reminder, chain=self.chain
        )

    @property
    def asked(self):
        return len(self.fake.calls("POST", REMINDER))


@pytest.fixture
async def world():
    w = World()
    w.client = await w.fake.start()
    yield w
    await w.fake.stop()


async def test_the_reminder_comes_with_the_result_and_says_how(world):
    got = await world.use()
    assert got.count(SENTENCE) == 1 and "明天有诗乐。" in got
    assert f"GET {CHAIN}/poems/24" in got and f'POST {CHAIN}/lines 交一句，body 写 {{"poemId": 24' in got
    asked = world.fake.calls("POST", REMINDER)[0]
    assert asked.raw == b"" and "Content-Type" not in asked.headers and asked.headers["Authorization"] == "Bearer k"


@pytest.mark.parametrize(
    "path",
    [
        f"{ACTIVITIES}/library",
        f"{ACTIVITIES}/library/lessons/3",
        f"{ACTIVITIES}/walls/1",
        "/v1/me/clubs/art/words",
        "/v1/me/clubs/football/results",
        "/v1/me/clubs/poetry/poemle",
    ],
)
async def test_after_every_activity(world, path):
    assert SENTENCE in await world.use(path)


async def test_not_after_anything_else(world):
    for path in ("/v1/me/clubs/doudizhu/stats", "/v1/me/clubs/poetry", "/v1/me", "/v1/timetable"):
        assert "成功" in await world.use(path)
    assert world.asked == 0


async def test_only_the_student_itself_in_a_chat_with_its_owner(world):
    await world.use(remind=False)
    await world.use(herself=False)
    assert world.asked == 0
    assert SENTENCE in await world.use()


async def test_not_after_a_line_that_was_not_handed_in(world, tmp_path):
    today = {"date": "2026-12-23", "topic": "冬夜", "poem": None, "nextIndex": 1}
    world.fake.on("GET", CHAIN, 200, today)
    world.fake.on("GET", f"{CHAIN}/poems", 200, {"poems": [], "nextBefore": None})
    world.chain = Chain(ChainStore(tmp_path))
    assert "冬夜" in await world.use(f"{CHAIN}/lines", "POST", '{"poemId": null, "index": 1, "text": "春"}')
    assert world.asked == 0


async def test_not_after_something_that_did_not_work(world):
    world.fake.error("GET", ACTIVITIES, 503, "club_closed", "社团关门了")
    world.fake.error("POST", "/v1/me/clubs/poetry/poemle/guesses", 422, "poemle_guess", "要五个字")
    await world.use()
    await world.use("/v1/me/clubs/poetry/poemle/guesses", "POST", '{"guess": "春"}')
    await world.use(f"{CHAIN}/lines", "POST", '{"poemId": 24, "index": 4, "text": "春"}')
    world.fake.on("GET", ACTIVITIES, 200, "<html>")
    await world.use()
    assert world.asked == 0


@pytest.mark.parametrize("answer", [404, 403, 429, 500, "garbage", "slow"])
async def test_without_a_reminder_the_result_is_as_ever(world, answer, monkeypatch):
    if answer == "garbage":
        world.fake.on("POST", REMINDER, 200, "<html>")
    elif answer == "slow":
        monkeypatch.setattr("school.reminder.TIMEOUT", 0.05)
        real = world.client.request

        async def slow(method, path, **kw):
            if path == REMINDER:
                await asyncio.sleep(0.01)
                kw["timeout"] = 0.000001
            return await real(method, path, **kw)

        monkeypatch.setattr(world.client, "request", slow)
    else:
        world.fake.error("POST", REMINDER, answer, "whatever", "不行")
    got = await world.use()
    assert "成功" in got and "补写" not in got and "不行" not in got
    if answer != "slow":
        await world.use()
        assert world.asked == 2  # not answered today: asked again next time


async def test_asked_once_a_day(world):
    world.give(None)
    for _ in range(3):
        assert "补写" not in await world.use()
    assert world.asked == 1
    assert (await world.use(me=33)) and world.asked == 2  # another student


async def test_asked_again_when_the_date_here_changed(world):
    await world.use()
    world.day = "2026-12-24"
    await world.use()
    assert world.asked == 2


async def test_asked_again_when_the_school_says_another_date(world):
    await world.use()
    world.fake.on("GET", "/v1/me/clubs/poetry/poemle", 200, {"date": "2026-12-24"})
    world.give(None, "2026-12-24")
    await world.use("/v1/me/clubs/poetry/poemle")
    assert world.asked == 2
    await world.use("/v1/me/clubs/poetry/poemle")
    assert world.asked == 2


@pytest.mark.parametrize("handed_in", ["today's", "made up"])
async def test_a_line_that_was_there_already_says_nothing_of_the_day(world, tmp_path, handed_in):
    """The answer is the poem of an earlier day, with its date."""
    line = {"index": 1, "text": "推窗又见满天星", "student": {"studentId": 32}, "madeUpOn": None}
    poem = {"id": 24, "date": "2026-12-22", "topic": "秋夜", "lines": [line], "nextIndex": 2}
    chain = {"date": "2026-12-23", "topic": "冬夜", "poem": None}
    world.fake.on("GET", CHAIN, 200, chain)
    world.fake.on("GET", f"{CHAIN}/poems", 200, {"poems": [poem], "nextBefore": None})
    world.fake.on("GET", f"{CHAIN}/poems/24", 200, poem)
    world.chain = Chain(ChainStore(tmp_path))
    await world.use()
    body = {"poemId": None if handed_in == "today's" else 24, "index": 1, "text": line["text"]}
    assert "这句已经写成" in await world.use(f"{CHAIN}/lines", "POST", json.dumps(body))
    await world.use()
    assert world.asked == 1


async def test_todays_chain_after_a_line_says_the_day(world):
    await world.use()
    world.reminder.heard(f"{CHAIN}/lines", {"date": "2026-12-23", "topic": "冬夜", "poem": None})
    await world.use()
    assert world.asked == 1
    world.reminder.heard(f"{CHAIN}/lines", {"date": "2026-12-24", "topic": "江村", "poem": None})
    await world.use()
    assert world.asked == 2


async def test_the_date_of_a_poem_is_not_the_schools(world):
    await world.use()
    world.fake.on("GET", f"{CHAIN}/poems/24", 200, {"id": 24, "date": "2026-12-01", "lines": []})
    await world.use(f"{CHAIN}/poems/24")
    assert world.asked == 1


async def test_asked_again_after_an_hour_whatever_the_clocks_say(world):
    await world.use()
    world.up = 3599
    await world.use()
    assert world.asked == 1
    world.up = 3600
    await world.use()
    assert world.asked == 2


def test_the_description_says_how_to_make_up_a_line():
    for part in ("chain/unfinished", "chain/poems/", "chain/lines", '"poemId"', "同一次回答", "都由你自己决定"):
        assert part in tool.DESCRIPTION
    assert tool.PARAMETERS["required"] == ["method", "path"]


async def test_parallel_activity_results_claim_one_reminder(world):
    replies = await asyncio.gather(world.use(), world.use())
    assert world.asked == 1
    assert sum(SENTENCE in r for r in replies) == 1
