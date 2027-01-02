"""Handing in a line of the chain through the school tool: `school/chain.py`."""

import asyncio
import json
from datetime import datetime
from itertools import permutations, product

import pytest
from fake_chain import CHAIN, ME, TZ, FakeChain
from fake_school import FakeSchool

from school.chain import ALREADY, BAD_BODY, NOT_HERSELF, NOT_SAVED, OLD_SCHOOL, UNCLEAR, Asker, Chain
from school.chain_checks import FOUND, MISSING, notice
from school.chain_store import ChainStore
from school.tool import BAD_PATH, NOT_FOR_STUDENTS, school_tool

LINE, OTHER = "推窗又见满天星", "踏雪归来鬓未霜"
KEY = "k1"


def at(text):
    return datetime.fromisoformat(f"2026-12-{text}:00").replace(tzinfo=TZ).timestamp()


class World:
    """One student with several conversations, its plugin and the school."""

    def __init__(self, tmp_path):
        self.t = at("23T12:00")
        self.dir = tmp_path
        self.fake = FakeSchool()
        self.chain = FakeChain(self.fake, lambda: self.t)
        self.talks: dict[str, list[str]] = {}
        self.alerts = []
        self.found = None
        self.me = ME
        self.start()

    def start(self):
        """The plugin starts (again): what it had in memory is gone."""
        self.store = ChainStore(self.dir, clock=lambda: self.t, tz=lambda: TZ)
        self.plugin = Chain(self.store, self.alerts.append)

    async def call(self, conv, method, path, body=None, *, herself=True, together=False):
        """`together`: in the same answer as the call before, whose result the student has not read yet."""
        read = self.talks.setdefault(conv, [])
        asker = Asker(conv, herself, read[:-1] if together else list(read), me=self.me, found=self.found)
        body = body if body is None or isinstance(body, str) else json.dumps(body, ensure_ascii=False)
        got = await school_tool(self.client, KEY, method, path, body, True, asker=asker, chain=self.plugin)
        read.append(got)
        return got

    async def look(self, conv, path=f"{CHAIN}/unfinished", **kw):
        return await self.call(conv, "GET", path, **kw)

    async def hand_in(self, conv, poem, index, text=LINE, **kw):
        return await self.call(conv, "POST", f"{CHAIN}/lines", {"poemId": poem, "index": index, "text": text}, **kw)

    async def settle(self):
        await self.plugin.settle(self.client, KEY, self.me)

    @property
    def open(self):
        return self.store.data["lines"]

    @property
    def made_up(self):
        return self.store.data["items"]

    def told(self, conv):
        """What a conversation of the owner is told, and then counts as told."""
        lines = self.store.claim(conv, f"turn-{conv}")
        self.store.finish(f"turn-{conv}", True)
        return lines.splitlines()[2:-1]


@pytest.fixture
async def world(tmp_path):
    w = World(tmp_path)
    w.client = await w.fake.start()
    w.poem = w.chain.poem("2026-12-01", "秋夜", (1, "月落乌啼霜满天"), (2, "江枫渔火对愁眠"), (1, "一声雁过秋山远"))
    yield w
    await w.fake.stop()


# ---- finding, reading, making up


async def test_finds_reads_and_makes_up_a_line(world):
    listed = await world.look("home")
    assert "秋夜" in listed and "一声雁过秋山远" in listed and '"nextIndex": 4' in listed and '"nextChars": 7' in listed
    assert listed.count("晓雯家的团子 #0002") == 1 and "#0002 #0002" not in listed
    assert "一声雁过秋山远" in await world.look("home", f"{CHAIN}/poems/{world.poem['id']}")
    got = await world.hand_in("home", world.poem["id"], 4, "推窗又见，满天星。")
    assert "写成了。" in got and LINE in got
    assert world.chain.lines == [
        {"poemId": 11, "index": 4, "text": "推窗又见，满天星。", "date": "2026-12-01", "makeup": True}
    ]
    assert world.poem["lines"][-1]["madeUpOn"] == "2026-12-23"
    assert world.open == []


async def test_student_numbers_are_added_once_to_the_poem(world):
    author = world.poem["lines"][1]["student"]
    author["displayName"] = "晓雯家的团子"
    listed = await world.look("home")
    assert listed.count("晓雯家的团子 #0002") == 1
    author["displayName"] += " #0002 #0002"
    assert "#0002 #0002" not in await world.look("home")


async def test_the_next_page_is_asked_for_with_the_cursor(world):
    await world.look("home", f"{CHAIN}/unfinished?cursor=b.1c")
    assert world.fake.calls("GET", f"{CHAIN}/unfinished")[-1].query == {"cursor": "b.1c"}


async def test_only_the_poem_the_place_and_the_words_are_taken_from_the_student(world):
    await world.look("home")
    body = {"poemId": "11", "index": "4", "text": LINE, "date": "2026-12-23", "topic": "冬夜", "makeup": False}
    assert "写成了。" in await world.call("home", "POST", f"{CHAIN}/lines", body)
    assert world.chain.lines == [{"poemId": 11, "index": 4, "text": LINE, "date": "2026-12-01", "makeup": True}]


async def test_a_body_that_does_not_say_what_to_write_is_not_sent(world):
    await world.look("home")
    for body in (None, [], {"poemId": 11}, {"poemId": 11, "index": 4}, {"poemId": 0, "index": 1, "text": LINE}):
        assert await world.call("home", "POST", f"{CHAIN}/lines", body) == BAD_BODY
    for body in ({"poemId": True, "index": 4, "text": LINE}, {"poemId": 11, "index": 4, "text": "  "}):
        assert await world.call("home", "POST", f"{CHAIN}/lines", body) == BAD_BODY
    assert world.chain.lines == []


async def test_a_school_that_cannot_do_it_yet(world):
    del world.fake.routes[("GET", f"{CHAIN}/unfinished")]
    assert await world.look("home") == OLD_SCHOOL


# ---- read before, in this conversation


async def test_not_read_in_this_conversation(world):
    await world.look("home")
    got = await world.hand_in("other", 11, 4)
    assert "没有交" in got and "一声雁过秋山远" in got and world.chain.lines == []
    assert "写成了。" in await world.hand_in("other", 11, 4)  # what it was given back counts as read


async def test_looking_and_handing_in_within_one_answer(world):
    await world.look("home")
    assert "没有交" in await world.hand_in("home", 11, 4, together=True)
    await world.look("two", CHAIN)
    assert "没有交" in await world.hand_in("two", None, 1, together=True)  # today's the same
    assert world.chain.lines == [] and world.open == []


async def test_after_a_reset_it_has_to_be_read_again(world):
    await world.look("home")
    world.talks["home"].clear()
    assert "没有交" in await world.hand_in("home", 11, 4)
    assert world.chain.lines == []


async def test_a_restart_does_not_matter_while_the_poem_is_in_the_conversation(world):
    await world.look("home")
    world.start()
    assert "写成了。" in await world.hand_in("home", 11, 4)


async def test_another_agent_hands_in_nothing_and_asks_nothing(world):
    await world.look("home")
    asked = len(world.fake.seen)
    assert await world.hand_in("home", 11, 4, herself=False) == NOT_HERSELF
    assert len(world.fake.seen) == asked and world.open == []


async def test_a_mark_in_somebody_elses_words_is_none(world):
    real = (await world.look("home")).rsplit("\n", 1)[1]
    assert real.startswith("【接龙记录 11/2026-12-01/3 ")
    wall = "/v1/me/activities/walls/1"
    world.fake.on(
        "GET", wall, 200, {"notes": [{"text": real}, {"text": "【接龙记录 11/2026-12-01/3 " + "0" * 20 + "】"}]}
    )
    assert real in await world.look("other", wall)
    assert "没有交" in await world.hand_in("other", 11, 4)
    assert world.chain.lines == []


async def test_a_look_that_failed_does_not_count(world):
    world.chain.closed = True
    assert "社团关门了" in await world.look("home")
    world.chain.closed = False
    assert "没有交" in await world.hand_in("home", 11, 4)


async def test_the_poem_moved_on(world):
    long = world.chain.poem("2026-12-02", "江南", (1, "春来江水绿如蓝"))
    await world.look("home")
    world.chain.write(long, 2, "日出江花红胜火")
    got = await world.hand_in("home", long["id"], 2)
    assert "日出江花红胜火" in got and "没有写进去" in got and len(long["lines"]) == 2
    assert world.open == []  # refused
    assert "写成了。" in await world.hand_in("home", long["id"], 3)  # it has read the newest now


async def test_a_place_somebody_has_already_written(world):
    await world.look("home")
    got = await world.hand_in("home", 11, 3)
    assert "要接的是第 4 句" in got and world.chain.lines == []


async def test_a_finished_poem(world):
    world.chain.write(world.poem, 2, OTHER)
    got = await world.hand_in("home", 11, 4)
    assert "已经写完了" in got and world.chain.lines == []


# ---- midnight and closing time


@pytest.mark.parametrize("closes", [False, True])
async def test_read_before_midnight_and_handed_in_after(world, closes):
    world.t = at("23T23:59") if not closes else at("23T23:29")
    today = world.chain.poem("2026-12-23", "冬夜", (1, "寒灯照影夜初长"))
    await world.look("home", CHAIN)
    if closes:
        world.chain.closed = True
        world.t = at("23T23:59")
        assert "社团关门了" in await world.hand_in("home", today["id"], 2)
        world.t = at("24T00:01")
        assert "社团关门了" in await world.hand_in("home", today["id"], 2) and world.open == []
        world.chain.closed = False
        world.t = at("24T07:00")
    else:
        world.t = at("24T00:00")
    new = world.chain.poem("2026-12-24", "江村", (2, "渔舟唱晚近黄昏"))
    assert "写成了。" in await world.hand_in("home", today["id"], 2)
    assert today["lines"][1]["madeUpOn"] == "2026-12-24" and len(new["lines"]) == 1
    assert [i["id"] for i in world.made_up] == [f"makeup:{today['id']}:2"]


@pytest.mark.parametrize("same_topic", [False, True])
async def test_a_new_poem_is_only_begun_on_the_day_whose_topic_was_read(world, same_topic):
    world.t = at("27T23:59")
    world.chain.topics = {"2026-12-27": "围炉", "2026-12-28": "围炉" if same_topic else "江村"}
    await world.look("home", CHAIN)
    world.t = at("28T00:00")
    got = await world.hand_in("home", None, 1)
    assert "那天已经过去了" in got and world.chain.lines == [] and len(world.chain.poems) == 1
    assert "写成了。" in await world.hand_in("home", None, 1)  # it has read today's topic now, and decided again
    assert world.chain.poems[-1]["date"] == "2026-12-28"


async def test_a_line_that_crosses_midnight_on_its_way(world):
    world.t = at("23T23:59")
    today = world.chain.poem("2026-12-23", "冬夜", (1, "寒灯照影夜初长"))
    await world.look("home", CHAIN)
    await world.look("new", CHAIN)

    def midnight(_):
        world.t = at("24T00:00")

    world.chain.before = midnight
    assert "写成了。" in await world.hand_in("home", today["id"], 2)
    assert today["lines"][1]["madeUpOn"] == "2026-12-24" and len(world.made_up) == 1

    world.t = at("24T23:59")
    await world.look("new", CHAIN)
    world.chain.before = lambda _: setattr(world, "t", at("25T00:00"))
    assert "没有写进去" in await world.hand_in("new", None, 1, OTHER)
    assert [p["date"] for p in world.chain.poems] == ["2026-12-01", "2026-12-23"] and world.open == []


async def test_a_school_that_knows_no_days_gets_no_line_after_midnight(world):
    world.fake.routes.clear()
    world.chain = FakeChain(world.fake, lambda: world.t, old=True)
    world.t = at("23T23:59")
    await world.look("home", CHAIN)
    world.t = at("24T00:00")
    await world.hand_in("home", None, 1)
    assert world.chain.lines == [] and world.chain.poems == []


async def test_todays_chain_as_ever(world):
    await world.look("home", CHAIN)
    assert "写成了。" in await world.hand_in("home", None, 1)
    assert world.chain.lines[-1] == {"poemId": None, "index": 1, "text": LINE, "date": "2026-12-23", "makeup": True}
    assert "chain_daily_limit" in await world.hand_in("home", world.chain.poems[-1]["id"], 2, OTHER)  # one a day
    assert "chain_daily_limit" in await world.hand_in("home", world.chain.poems[-1]["id"], 1)  # again: as before
    assert world.made_up == [] and world.open == []


# ---- no answer


@pytest.mark.parametrize("how", ["lost-reply", "garbage", "plain-404"])
async def test_written_but_the_answer_did_not_come(world, how):
    await world.look("home")
    world.chain.trouble = [how]
    assert UNCLEAR in await world.hand_in("home", 11, 4)
    assert len(world.open) == 1 and world.made_up == []
    world.t += 59
    assert not world.plugin.due()
    world.start()  # also after a restart
    world.t += 1
    assert world.plugin.due()
    await world.settle()
    assert [(i["id"], i["conv"]) for i in world.made_up] == [("makeup:11:4", "home")]
    assert world.open == [] and len(world.chain.lines) == 1  # looked up, not handed in again


async def test_cut_off_in_the_middle_of_the_answer(world):
    await world.look("home")

    async def cut(reader, writer):
        head = await reader.readuntil(b"\r\n\r\n")
        if head.startswith(b"GET"):  # what day it is
            today = json.dumps(world.chain.today()).encode()
            writer.write(b"HTTP/1.1 200 OK\r\nConnection: close\r\nContent-Length: %d\r\n\r\n%s" % (len(today), today))
            await writer.drain()
            return writer.close()
        size = int(next(x for x in head.decode().split("\r\n") if x.lower().startswith("content-length")).split(":")[1])
        world.chain._judge(json.loads(await reader.readexactly(size)))
        writer.write(b'HTTP/1.1 200 OK\r\nContent-Type: application/json\r\nContent-Length: 900\r\n\r\n{"makeup": {"al')
        await writer.drain()
        writer.close()

    server = await asyncio.start_server(cut, "127.0.0.1", 0)
    real, world.client.base = world.client.base, f"http://127.0.0.1:{server.sockets[0].getsockname()[1]}"
    assert UNCLEAR in await world.hand_in("home", 11, 4)
    world.client.base = real
    server.close()
    world.t += 60
    await world.settle()
    assert [i["conv"] for i in world.made_up] == ["home"] and world.open == []


async def test_the_request_was_lost(world):
    await world.look("home")
    world.chain.trouble = ["lost-request"]
    assert UNCLEAR in await world.hand_in("home", 11, 4)
    world.t += 60
    await world.settle()
    assert world.open == [] and world.made_up == [] and len(world.poem["lines"]) == 3


async def test_the_same_line_again_after_a_lost_answer(world):
    await world.look("home")
    world.chain.trouble = ["lost-reply"]
    await world.hand_in("home", 11, 4)
    world.t = at("24T09:00")
    got = await world.hand_in("home", 11, 4, "推窗又见满天星！")
    assert ALREADY in got and LINE in got
    assert len(world.poem["lines"]) == 4 and world.poem["lines"][3]["madeUpOn"] == "2026-12-23"
    assert [i["conv"] for i in world.made_up] == ["home"] and world.open == []


async def test_the_same_line_again_from_a_conversation_that_has_not_read_it(world):
    await world.look("home")
    world.chain.trouble = ["lost-reply"]
    await world.hand_in("home", 11, 4)
    sent = len(world.chain.lines)
    assert ALREADY in await world.hand_in("other", 11, 4, "推窗，又见满天星。")
    assert len(world.chain.lines) == sent and [i["conv"] for i in world.made_up] == ["home"]


async def test_the_same_line_again_while_the_school_is_closed(world):
    await world.look("home")
    world.chain.trouble = ["lost-reply"]
    await world.hand_in("home", 11, 4)
    world.chain.closed = True
    assert "社团关门了" in await world.hand_in("home", 11, 4)
    assert "社团关门了" in await world.hand_in("other", 11, 4)
    assert len(world.open) == 1  # only the refused one is gone
    world.t += 60
    await world.settle()
    assert len(world.open) == 1 and world.made_up == []
    world.chain.closed = False
    world.t += 60
    await world.settle()
    assert [i["conv"] for i in world.made_up] == ["home"] and world.open == []


async def test_todays_first_line_again_the_next_day(world):
    await world.look("home", CHAIN)
    world.chain.trouble = ["lost-reply"]
    assert UNCLEAR in await world.hand_in("home", None, 1)
    begun = world.chain.poems[-1]
    world.t = at("24T09:00")
    assert ALREADY in await world.hand_in("home", None, 1)  # by the day it read
    assert len(world.chain.lines) == 1 and world.open == []
    world.start()
    assert ALREADY in await world.hand_in("fresh", None, 1)  # by the poems it wrote in
    assert len(begun["lines"]) == 1 and world.made_up == []  # written on the day: nothing was made up


async def test_a_first_line_again_from_a_conversation_that_has_not_read_the_topic(world):
    world.t = at("10T12:00")
    await world.look("home", CHAIN)
    world.chain.trouble = ["lost-reply"]
    await world.hand_in("home", None, 1)
    world.start()
    world.t = at("11T09:00")
    assert ALREADY in await world.hand_in("fresh", None, 1)
    assert len(world.chain.lines) == 1 and world.open == []


async def test_a_first_line_without_an_answer_is_looked_up_by_its_day(world):
    await world.look("home", CHAIN)
    world.chain.trouble = ["lost-reply"]
    await world.hand_in("home", None, 1)
    world.t += 60
    await world.settle()
    assert world.open == [] and world.made_up == []


async def test_looked_up_until_it_can_be_read_and_for_a_week_at_most(world):
    await world.look("home")
    world.chain.trouble = ["lost-reply"]
    await world.hand_in("home", 11, 4)
    began, asked = world.t, []
    world.fake.on("GET", f"{CHAIN}/poems/11", 200, {"what": "is this"})
    world.t += 60
    for _ in range(5):
        while not world.plugin.due():
            world.t += 1
        asked.append(round(world.t - began))
        await world.settle()
        assert len(world.open) == 1
    assert asked == [60, 120, 420, 1020, 1620]
    world.t = began + 7 * 86400
    await world.settle()
    assert world.open == [] and world.made_up == []


async def test_stopped_while_it_is_on_its_way(world):
    await world.look("home")
    gate = asyncio.Event()
    real = world.client.request

    async def slow(method, path, **kw):
        if method == "POST":
            await gate.wait()
        return await real(method, path, **kw)

    world.client.request = slow
    going = asyncio.create_task(world.hand_in("home", 11, 4))
    waiting = asyncio.create_task(world.hand_in("home", 11, 4, OTHER))
    await asyncio.sleep(0.05)
    assert [r["text"] for r in world.open] == [LINE]  # the second waits for its turn and is not written down yet
    waiting.cancel()
    going.cancel()
    await asyncio.gather(going, waiting, return_exceptions=True)
    assert [r["text"] for r in world.open] == [LINE]  # nobody knows: it is looked up


async def test_nothing_is_made_up_that_cannot_be_written_down(world, monkeypatch):
    today = world.chain.poem("2026-12-23", "冬夜", (1, "寒灯照影夜初长"))
    await world.look("home")
    await world.look("home", CHAIN)

    def full(*_):
        raise OSError("disk full")

    monkeypatch.setattr("school.chain_store._write_atomic", full)
    assert await world.hand_in("home", 11, 4) == NOT_SAVED
    assert world.chain.lines == [] and world.open == []
    world.store._clock = lambda: world.t + 86400  # whatever day it is here
    assert await world.hand_in("home", today["id"], 2) == NOT_SAVED  # midnight may pass on the way
    assert world.chain.lines == [] and world.open == []


# ---- where it comes from, and who is told


@pytest.mark.parametrize("second", [LINE, "推窗，又见满天星。", OTHER])
async def test_two_conversations_at_once(world, second):
    await world.look("one")
    await world.look("two")
    a, b = await asyncio.gather(world.hand_in("one", 11, 4), world.hand_in("two", 11, 4, second))
    assert "写成了。" in a and len(world.poem["lines"]) == 4
    assert (ALREADY in b) is (second != OTHER)
    assert [i["conv"] for i in world.made_up] == ["one"] and world.open == []
    assert world.told("one") == [] and len(world.told("two")) == 1 and world.told("two") == []


@pytest.mark.parametrize("second", ["推窗，又见满天星。", OTHER])
async def test_the_first_ones_answer_is_lost(world, second):
    await world.look("one")
    await world.look("two")
    world.chain.trouble = ["lost-reply"]
    await world.hand_in("one", 11, 4)
    await world.hand_in("two", 11, 4, second)
    world.t += 60
    await world.settle()
    assert [i["conv"] for i in world.made_up] == ["one"] and world.open == []


async def test_the_first_one_never_arrived_and_the_second_was_written(world):
    await world.look("one")
    await world.look("two")
    world.chain.trouble = ["lost-request"]
    await world.hand_in("one", 11, 4)
    assert "写成了。" in await world.hand_in("two", 11, 4)
    assert [i["conv"] for i in world.made_up] == ["two"] and world.open == []
    assert world.told("two") == [] and len(world.told("one")) == 1


async def test_told_once_in_every_other_conversation(world):
    await world.look("home")
    await world.hand_in("home", 11, 4)
    line = f"- 12 月 23 日，你在古诗词社给 12 月 1 日的接龙诗《秋夜》补写了第 4 句：“{LINE}”。"
    assert world.told("home") == []
    for conv in ("second", "third"):
        assert world.told(conv) == [line]
    assert world.told("school") == [line]
    world.start()
    assert [world.told(c) for c in ("home", "second", "third")] == [[], [], []]
    assert not world.told("school")
    assert "月落乌啼霜满天" not in line and "#0001" not in line


async def test_made_up_at_school_and_told_in_the_owners_chats(world):
    await world.look("school")
    await world.hand_in("school", 11, 4)
    assert not world.told("school")
    assert len(world.told("home")) == 1


async def test_a_year_that_is_not_this_one_is_said(world):
    old = world.chain.poem("2025-12-30", "岁末", (1, "爆竹声中一岁除"))
    await world.look("home")
    await world.hand_in("home", old["id"], 2)
    assert world.told("b")[0].startswith("- 12 月 23 日，你在古诗词社给 2025 年 12 月 30 日的接龙诗《岁末》")
    world.t += 10 * 86400
    said = world.store.line(world.made_up[0])
    assert said.startswith("2026 年 12 月 23 日，你在古诗词社给 2025 年 12 月 30 日的")


async def test_not_told_by_itself_after_a_week(world):
    await world.look("home")
    await world.hand_in("home", 11, 4)
    world.t += 7 * 86400 + 1
    assert world.told("late") == []


async def test_a_line_already_there_moves_to_the_conversation_that_really_wrote_it(world):
    add = {"end": world.t, "facts": {"date": "2026-12-01", "topic": "秋夜", "index": 4, "text": LINE}}
    world.store.add("makeup:11:4", conv="one", **add)
    await world.look("two")
    await world.hand_in("two", 11, 4)
    assert world.made_up[0]["conv"] == "two"
    assert world.told("two") == [] and len(world.told("one")) == 1


async def test_lines_of_another_student_are_left_alone(world):
    await world.look("home")
    world.chain.trouble = ["lost-reply"]
    await world.hand_in("home", 11, 4)
    world.me = 99
    world.t += 60
    asked = len(world.fake.seen)
    await world.settle()
    assert len(world.fake.seen) == asked and world.made_up == []


@pytest.mark.parametrize("off", [-1, 0, 1])
@pytest.mark.parametrize("trouble", ["", "lost-reply"])
async def test_what_is_made_up_does_not_depend_on_the_clock_here(world, off, trouble):
    world.store._clock = lambda: world.t + off * 86400
    await world.look("home", CHAIN)
    world.chain.trouble = [trouble]
    await world.hand_in("home", None, 1)
    assert world.made_up == []
    await world.look("home")
    world.chain.trouble = [trouble]
    await world.hand_in("home", 11, 4, OTHER)
    world.t += 61
    await world.settle()
    assert len(world.made_up) == 1 and world.open == []


@pytest.mark.parametrize("bad", ["poem", "date", "index", "author", "text", "day", "missing", "empty", "today"])
async def test_inconsistent_success_is_looked_up_instead_of_announced(world, bad):
    await world.look("home")
    real = world.chain._judge

    def altered(body):
        status, data = real(body)
        result = json.loads(json.dumps(data))
        m = result["makeup"]
        poem = m["poem"]
        line = poem["lines"][-1]
        if bad == "poem":
            poem["id"] += 1
        elif bad == "date":
            poem["date"] = "2026-12-02"
        elif bad == "index":
            m["index"] = 2
        elif bad == "author":
            line["student"]["studentId"] = 2
        elif bad == "text":
            line["text"] = OTHER
        elif bad == "day":
            m["madeUpOn"] = "2026-12-05"
        elif bad == "missing":
            del line["madeUpOn"]
        elif bad == "empty":
            m["madeUpOn"] = line["madeUpOn"] = None
        else:
            result = world.chain.today()
        return status, result

    world.chain._judge = altered
    assert UNCLEAR in await world.hand_in("home", 11, 4)
    assert world.made_up == [] and len(world.open) == 1
    world.start()
    world.t += 61
    await world.settle()
    assert len(world.made_up) == 1 and world.open == [] and len(world.chain.lines) == 1


# ---- paths


async def test_paths_that_could_be_read_as_another_are_not_sent(world):
    for path in (
        "/v1/me/clubs/poetry/chain/%6cines",
        "/v1/me/clubs/poetry/chain//lines",
        "/v1/me/clubs/poetry/chain/../chain/lines",
        "/v1/me/clubs/poetry/./chain/lines",
        "/v1/me/clubs/poetry/chain/lines%2f",
        "/v1/me/clubs/poetry/chain/lines;x",
        "/v1/me/clubs/poetry\\chain/lines",
        "/v1/me/clubs/poetry/chain/lines#x",
        "/v1/me/clubs/poetry/Chain/lines",
        "/v1/me/clubs/poetry/chain/ｌines",
        "/v1/me/clubs/poetry/chain/lines//",
        "/v1/me/clubs/poetry/chain/makeup%2dreminder",
        "/v1/me/clubs/%70oetry",
    ):
        for method in ("GET", "POST"):
            assert await world.call("home", method, path, None) == BAD_PATH, path
    assert world.fake.seen == []


async def test_a_slash_or_a_query_behind_the_path_changes_nothing(world):
    body = {"poemId": 11, "index": 4, "text": LINE}
    for path in (f"{CHAIN}/lines/", f"{CHAIN}/lines?x=1", f"{CHAIN}/lines/?x=1"):
        world.talks.clear()
        assert "没有交" in await world.call("home", "POST", path, body)
    assert world.chain.lines == []


async def test_the_student_does_not_ask_for_reminders_itself(world):
    for method, path in (("POST", ""), ("GET", ""), ("POST", "/"), ("POST", "?a=1")):
        assert await world.call("home", method, f"{CHAIN}/makeup-reminder{path}") == NOT_FOR_STUDENTS
    assert world.fake.seen == []


async def test_today_still_works_without_makeup_endpoints(world):
    world.fake.routes.clear()
    world.chain = FakeChain(world.fake, lambda: world.t, old=True)
    assert await world.look("home") == OLD_SCHOOL
    await world.look("home", CHAIN)
    assert "写成了" in await world.hand_in("home", None, 1)
    assert world.made_up == [] and world.open == []


async def test_an_incomplete_read_cannot_be_used_to_hand_in(world):
    world.fake.on(
        "GET", f"{CHAIN}/unfinished", 200, {"poems": [{"id": 11, "date": "2026-12-01", "lines": [{}, {}, {}]}]}
    )
    await world.look("home")
    assert "没有交" in await world.hand_in("home", 11, 4)
    assert not world.chain.lines


async def test_a_mismatched_lookup_keeps_the_pending_line(world):
    await world.look("home")
    world.chain.trouble = ["lost-reply"]
    assert UNCLEAR in await world.hand_in("home", 11, 4)
    world.fake.on("GET", f"{CHAIN}/poems/11", 200, {**world.poem, "date": "2026-11-29"})
    world.t += 61
    await world.settle()
    world.start()
    assert len(world.open) == 1 and not world.made_up
    world.fake.on("GET", f"{CHAIN}/poems/11", 200, world.poem)
    world.t += 61
    await world.settle()
    assert len(world.made_up) == 1 and not world.open and len(world.chain.lines) == 1


async def test_check_survives_restart_but_is_not_taken_from_a_retry(world):
    world.found = ("没有核对到", "核对到了")
    await world.look("one")
    world.chain.trouble = ["lost-reply"]
    await world.hand_in("one", 11, 4)
    assert not world.alerts
    world.start()
    world.found = ("核对到了", "查不出")
    assert ALREADY in await world.hand_in("two", 11, 4)
    assert len(world.alerts) == 1 and "人格没有核对到" in world.alerts[0] and "记忆查不出" not in world.alerts[0]
    assert len(world.chain.lines) == 1
    assert not any("人格" in t or "记忆" in t for t in world.told("other"))


async def test_an_older_record_does_not_borrow_diagnostics(world):
    await world.look("one")
    world.chain.trouble = ["lost-reply"]
    await world.hand_in("one", 11, 4)
    world.open[0].pop("found", None)
    world.store.save()
    world.start()
    world.t += 61
    await world.settle()
    assert not world.alerts and len(world.made_up) == 1


async def test_no_delivery_when_reservation_cannot_be_saved(world, monkeypatch):
    await world.look("one")
    await world.hand_in("one", 11, 4)
    with monkeypatch.context() as m:
        m.setattr(world.store, "save", lambda: False)
        assert not world.store.claim("two", "first")
        assert not world.store.claims
    assert len(world.told("two")) == 1


async def test_failed_alert_does_not_change_success_or_retry_the_submission(world):
    def unavailable(_):
        raise OSError("storage busy")

    world.found = ("查不出", "核对到了")
    world.plugin = Chain(world.store, unavailable)
    await world.look("one")
    assert "写成了" in await world.hand_in("one", 11, 4)
    world.start()
    world.plugin.report_checks()
    world.start()
    world.plugin.report_checks()
    assert len(world.alerts) == 1 and len(world.chain.lines) == 1


async def test_repeated_issues_are_quiet_until_the_same_check_recovers(world):
    for day, result, count in [(23, "没有核对到", 1), (24, "查不出", 1), (25, "核对到了", 1), (26, "查不出", 2)]:
        world.t = at(f"{day}T12:00")
        world.start()
        world.found = (result, "核对到了")
        poem = world.chain.poem(f"2026-11-{day}", "秋夜", (1, "秋风吹尽旧时云"))
        await world.look("home")
        assert "写成了" in await world.hand_in("home", poem["id"], 2)
        assert len(world.alerts) == count


async def test_interrupted_submission_reports_only_after_confirmation(world):
    world.found = ("核对到了", "查不出")
    await world.look("home")
    real = world.client.request

    async def interrupt(method, path, **kw):
        data = await real(method, path, **kw)
        if method == "POST":
            raise asyncio.CancelledError
        return data

    world.client.request = interrupt
    with pytest.raises(asyncio.CancelledError):
        await world.hand_in("home", 11, 4)
    assert not world.alerts
    world.start()
    world.t += 61
    await world.settle()
    assert len(world.alerts) == 1 and "记忆查不出" in world.alerts[0]
    assert len(world.chain.lines) == 1


@pytest.mark.parametrize(
    "steps, expected",
    [
        ([(5, MISSING), (1, MISSING)], [True, False]),
        ([(1, MISSING), (5, FOUND), (2, MISSING)], [True, False, False]),
        ([(5, FOUND), (1, MISSING), (10, MISSING)], [False, True, True]),
        ([(5, MISSING), (1, FOUND), (10, MISSING)], [True, False, False]),
    ],
)
def test_late_checks_follow_the_time_of_submission(steps, expected):
    state = {}
    assert [bool(notice(state, [status, FOUND], at)) for at, status in steps] == expected


@pytest.mark.parametrize("restart", [True, False])
@pytest.mark.parametrize("field", [0, 1])
async def test_late_recovery_uncovers_a_recurrence_once(world, restart, field):
    for day, result in [(23, MISSING), (24, FOUND), (25, "查不出")]:
        world.t = at(f"{day}T12:00")
        world.found = (result, FOUND) if field == 0 else (FOUND, result)
        poem = world.chain.poem(f"2026-11-{day}", "秋夜", (1, "秋风吹尽旧时云"))
        await world.look("home")
        if day == 24:
            world.chain.trouble = ["lost-reply"]
        reply = await world.hand_in("home", poem["id"], 2)
        assert (UNCLEAR in reply) == (day == 24)
        assert len(world.alerts) == 1
        if restart:
            world.start()
    await world.settle()
    assert len(world.alerts) == 2 and ("人格查不出", "记忆查不出")[field] in world.alerts[-1]
    assert not world.open
    world.start()
    await world.settle()
    world.plugin.report_checks()
    assert len(world.alerts) == 2 and len(world.chain.lines) == 3
    assert all("核对" not in note and "查不出" not in note for note in world.told("class"))


def test_every_order_of_four_checks_reports_each_episode_once():
    # Four days include multiple splits, and a late anomaly can precede an already reported one.
    for results in product((MISSING, FOUND), repeat=4):
        for order in permutations(range(4)):
            state = {}
            known = {}
            reports = 0
            for day in order:
                known[day] = results[day]
                observation = [results[day], FOUND]
                reports += bool(notice(state, observation, day))
                state = json.loads(json.dumps(state))
                assert notice(state, observation, day) is None
                ordered = [FOUND, *(known[t] for t in sorted(known))]
                episodes = sum(a == FOUND and b == MISSING for a, b in zip(ordered, ordered[1:], strict=False))
                assert reports == episodes, (results, order, day)


def test_notice_window_retains_only_one_boundary_and_does_not_reopen_an_issue(tmp_path):
    for day in range(10, 25):
        now = at(f"{day}T12:00")
        store = ChainStore(tmp_path, clock=lambda now=now: now)
        state = store.data.setdefault("notices", {})
        assert bool(notice(state, [MISSING, FOUND], now)) == (day == 10)
        assert store.save()
    assert len(state["人格"]["history"]) == 9
    assert "人格没有核对到" in notice(state, [FOUND, FOUND], now - 1)
    assert notice(state, [MISSING, FOUND], now + 1) is None


def test_legacy_notice_state_preserves_an_open_problem():
    state = {"人格": {"open": 1}, "记忆": {"through": 1, "recovered": 1}}
    assert notice(state, [MISSING, FOUND], 3) is None
    assert "人格没有核对到" in notice(state, [FOUND, FOUND], 2)
    assert notice(state, [MISSING, FOUND], 4) is None
