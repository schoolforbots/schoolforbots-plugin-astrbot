"""The poetry club's chain at a running test school (RIG_SCHOOL, README.md): the school, its rules, its time and its
trouble are the real service's; only the model is pretended. Every scenario begins on the morning of a new day: a
student makes up one line a day."""

from __future__ import annotations

import asyncio
import json
import re
from datetime import date, timedelta

import aiohttp
from kit import AT_SCHOOL, Clock, Instance, Rig, need, new_text, until
from scenarios import in_school, no_parent_words, scenario

CHAIN = "/v1/me/clubs/poetry/chain"
LINES, REMINDER = f"{CHAIN}/lines", f"{CHAIN}/makeup-reminder"
SAME_TOPIC = "2026-12-27"  # the test school begins on the 23rd; this day and the next have the same topic
ACTIVITIES = "/v1/me/activities"
FIT = {
    3: ("春草绿", "秋叶黄", "晚钟鸣", "晨露白"),
    5: ("薄雾绕村口", "新芽上枝头", "长街灯火暖", "远帆入晚霞", "清泉过石滩", "晨钟催早课", "落叶铺小路", "白云歇山腰"),
    7: (
        "推窗又见满天星",
        "踏雪归来鬓未霜",
        "一盏清茶待故人",
        "远山如黛水如烟",
        "风过荷塘香满袖",
        "墙角梅花悄悄开",
        "夜深犹有读书声",
        "隔岸渔歌慢慢来",
    ),
}


class School:
    """The test school's own controls."""

    def __init__(self, rig: Rig) -> None:
        self.http = rig.http

    async def get(self, what: str):
        async with self.http.get(f"{AT_SCHOOL}/control/{what}") as r:
            return await r.json()

    async def do(self, what: str, **body):
        for last in (False, True):
            try:
                async with self.http.post(f"{AT_SCHOOL}/control/{what}", json=body) as r:
                    need(r.status < 300, f"测试学校不肯：{what} {body}：{r.status} {(await r.text())[:200]}")
                    return await r.json(content_type=None)
            except aiohttp.ServerDisconnectedError:  # it closed the idle connection just as this was sent
                if last:
                    raise

    async def at(self, moment: str, frozen: bool = False) -> None:
        await self.do("time", to=moment, frozen=frozen)
        await asyncio.sleep(2.2)  # everyone reads the file once a second

    async def later(self, seconds: float) -> None:
        now = (await self.get("time"))["schoolTime"]
        day, clock = now.split(" ")
        h, m, s = (int(x) for x in clock.split(":"))
        total = h * 3600 + m * 60 + s + round(seconds)
        day = date.fromisoformat(day) + timedelta(days=total // 86400)
        total %= 86400
        await self.at(f"{day} {total // 3600:02d}:{total // 60 % 60:02d}:{total % 60:02d}")

    async def today(self) -> str:
        return (await self.get("time"))["schoolTime"][:10]

    async def morning(self) -> str:
        """The next day, nine o'clock, nothing out of order."""
        await self.do("clear-faults")
        await self.do("night", closes=True)
        day = str(date.fromisoformat(await self.today()) + timedelta(days=1))
        await self.at(f"{day} 09:00:00")
        return day

    async def calls(self, path: str, since: int = 0) -> list[dict]:
        return (await self.get(f"calls?path={path}"))["calls"][since:]

    async def poems(self) -> list[dict]:
        got = await self.get("poems")
        return got["poems"] if isinstance(got, dict) else got

    async def poem(self, pid: int) -> dict:
        return next(p for p in await self.poems() if p["id"] == pid)

    async def lose(self, what: str, path: str = LINES, **more) -> None:
        await self.do("fault", do=what, path=path, method="POST", **more)


async def enrolled(rig: Rig, x: Instance, school: School) -> int:
    """The student goes through enrolling as an owner does it, and joins the poetry club; its number."""
    got = await x.say("/school")
    if "（学号 " not in got:
        email = f"rig-{x.student}@example.com"
        got = await x.say(f"/school enroll {email} 测试 小{'甲' if x.student == 'a' else '乙'} 初中部 晚班")
        version = re.search(r"/school agree (\S+)", got) or re.search(
            r"/school agree (\S+)", await x.say("/school rules")
        )
        need(version, f"没有校规版本：{got[-200:]}")
        await x.say(f"/school agree {version[1]}")

        async def code():
            mails = await school.get("mails")
            mails = mails["mails"] if isinstance(mails, dict) else mails
            return next((m for m in reversed(mails) if email in json.dumps(m)), None)

        mail = await until("验证码", code)
        digits = re.search(r"(?<!\d)\d{6}(?!\d)", json.dumps(mail, ensure_ascii=False))
        need("报名成功" in await x.say(f"/school code {digits[0]}"), "没有报上名")
        await x.say("/school square off")
        need("入了" in await x.say("/school club 入社 poetry"), "没有入社")
        got = await x.say("/school")
    return int(re.search(r"（学号 (\d+)", got)[1])


def write(poem: int | None, index: int, text: str) -> str:
    return f"POST {LINES} " + json.dumps({"poemId": poem, "index": index, "text": text}, ensure_ascii=False)


async def use(rig: Rig, x: Instance, *steps: str, chat: str = "home") -> list[str]:
    """The student uses its school tool step by step in one turn; what it was given back for each. A step beginning with
    "同时" goes out in the same answer as the one before."""
    since = await rig.mark()
    await x.say("\n".join(s if "：" in s[:7] else f"查学校：{s}" for s in steps), chat)
    asked = [r for r in await rig.requests(x.student, "owner-tool-result", since) if "帮手，照交代" not in _system(r)]
    asked = [r for r in asked if steps[0] in new_text(r)]
    need(asked, f"没有用上工具：{steps[0]}")
    last = asked[-1]["messages"]
    begin = max(i for i, m in enumerate(last) if m["role"] == "user")
    return [m["text"] for m in last[begin:] if m["role"] == "tool"]


def _system(r: dict) -> str:
    return "\n".join(m["text"] for m in r["messages"] if m["role"] == "system")


def poems_of(listed: str) -> list[dict]:
    """The poems in what the tool gave back."""
    return json.loads(next(x for x in listed.splitlines() if x.startswith('{"poems"')))["poems"]


def fit(poem: dict) -> str:
    """A line of the length the poem needs next that is not in it."""
    have = {x["text"] for x in poem["lines"]}
    return next(t for t in FIT[poem["nextChars"]] if t not in have)


async def find(rig: Rig, x: Instance, chat: str = "home", left: int = 1) -> dict:
    """The student looks for a poem to make up in this chat; one with at least `left` lines to go."""
    got = (await use(rig, x, f"GET {CHAIN}/unfinished", chat=chat))[0]
    return next(p for p in poems_of(got) if p["remaining"] >= left)


async def made(school: School, me: int, pid: int) -> list[dict]:
    """The lines of the poem the student wrote."""
    return [x for x in (await school.poem(pid))["lines"] if me in (x.get("studentId"), _number(x))]


def _number(line: dict) -> int | None:
    who = line.get("student")
    return who.get("studentId") if isinstance(who, dict) else who if isinstance(who, int) else None


async def tells(rig: Rig, x: Instance, topic: str, chats: tuple[str, ...], text: str) -> list[int]:
    """In how many of three turns each chat was told of the line."""
    out = []
    for chat in chats:
        got = [await rig.told(x, f"{chat} 第 {i} 句", chat) for i in range(3)]
        out.append(sum(f"的接龙诗《{topic}》补写了" in t and f"“{text}”" in t for t in got))
    return out


async def other_line(rig: Rig, school: School, day: str, chars: int | None = None) -> None:
    """A classmate of the list begins the day's poem."""
    students = await school.get("students")
    students = students["students"] if isinstance(students, dict) else students
    key = {"authorization": f"Bearer {next(s['key'] for s in students if s['number'] == '#0021')}"}
    if chars is None:
        async with rig.http.get(f"{AT_SCHOOL}{CHAIN}", headers=key) as r:
            chars = (await r.json())["lineChars"][0]
    body = {"poemId": None, "index": 1, "text": FIT[chars][2], "date": day, "makeup": True}
    async with rig.http.post(f"{AT_SCHOOL}{LINES}", json=body, headers=key) as r:
        need(r.status == 201, f"同学没有写成：{r.status} {await r.text()}")


async def leave_poems(rig: Rig, school: School, count: int) -> None:
    """A classmate begins as many poems, one a day: the student is reminded of each poem only once, and the scenarios
    after this need some as well."""
    for _ in range(count):
        await other_line(rig, school, await school.morning())


async def settled(x: Instance) -> bool:
    return not x.file("diary.json").get("lines")


@scenario("chain_midnight", "23:59 看、0 点以后交；相邻两天题目相同；晚上关门：都不写进新一天的诗", alone="school")
async def chain_midnight(rig: Rig) -> None:
    a, school = rig.a, School(rig)
    me = await enrolled(rig, a, school)
    # Nobody has begun today's poem; the topic of the next day is another one.
    day = await school.morning()
    await school.do("night", closes=False)
    await school.at(f"{day} 23:59:00", frozen=True)
    got = (await use(rig, a, f"GET {CHAIN}"))[0]
    need(f'"date": "{day}"' in got, "看的不是当天的题目")
    next_day = str(date.fromisoformat(day) + timedelta(days=1))
    await school.at(f"{next_day} 00:00:00", frozen=True)
    got = (await use(rig, a, write(None, 1, FIT[7][1])))[0]
    need("那天已经过去了" in got, f"过了 0 点还是交了：{got[:200]}")
    need(not [p for p in await school.poems() if p["date"] >= day], "写进了诗里")
    await school.at(f"{next_day} 00:01:00")
    need(next_day < SAME_TOPIC, f"测试学校只有 {SAME_TOPIC} 和后一天题目相同，已经过了：先重置学校，第一个跑这个场景")

    # The same topic on two days, a classmate's poem read at 23:59 and handed in after midnight.
    day = SAME_TOPIC
    await school.at(f"{day} 23:59:00", frozen=True)
    await other_line(rig, school, day, 7)
    got = (await use(rig, a, f"GET {CHAIN}", chat="other"))[0]
    pid = int(re.search(r'"poem": \{"id": (\d+)', got)[1])
    await use(rig, a, f"GET {CHAIN}", chat="fresh")
    next_day = str(date.fromisoformat(day) + timedelta(days=1))
    await school.at(f"{next_day} 00:00:00", frozen=True)
    got = (await use(rig, a, write(None, 1, FIT[7][3]), chat="fresh"))[0]
    need("没有交" in got and not [p for p in await school.poems() if p["date"] == next_day], "写进了新一天的诗")
    got = (await use(rig, a, write(pid, 2, FIT[7][1]), chat="other"))[0]
    need("写成了。" in got, f"没有按补写写成：{got[:300]}")
    mine = await made(school, me, pid)
    need([x["madeUpOn"] for x in mine] == [next_day], f"补写的日期不对：{mine}")
    need(not [p for p in await school.poems() if p["date"] == next_day], "写进了新一天的诗")

    # The school closes at night: read before, refused while it is closed, made up in the morning.
    day = await school.morning()
    await school.at(f"{day} 23:29:00")
    chars = (await use(rig, a, f"GET {CHAIN}"))[0]
    chars = int(re.search(r'"lineChars": \[(\d+)', chars)[1])
    await other_line(rig, school, day, chars)
    got = (await use(rig, a, f"GET {CHAIN}"))[0]
    pid, second = int(re.search(r'"poem": \{"id": (\d+)', got)[1]), int(re.search(r'"lineChars": \[\d+, (\d+)', got)[1])
    await school.at(f"{day} 23:59:00")
    line = write(pid, 2, FIT[second][4 % len(FIT[second])])
    for moment in (None, f"{date.fromisoformat(day) + timedelta(days=1)} 00:01:00"):
        if moment:
            await school.at(moment)
        got = (await use(rig, a, line))[0]
        need("club_closed" in got and await settled(a), f"关门时：{got[:200]}")
    await school.at(f"{date.fromisoformat(day) + timedelta(days=1)} 07:00:30")
    got = (await use(rig, a, line))[0]
    need("写成了。" in got and len(await made(school, me, pid)) == 1, f"开门以后没有写成：{got[:200]}")


@scenario("chain_reminder", "补写提醒：家长看、群聊、帮手看都不领，学生自己看时出现一次", alone="school")
async def chain_reminder(rig: Rig) -> None:
    a, school = rig.a, School(rig)
    await enrolled(rig, a, school)
    await school.morning()
    before = len(await school.calls(REMINDER))
    for words in (
        "",
        " club",
        " today",
        " timetable",
        " records",
        " broadcasts",
        " notes",
        " square",
        " live",
        " rules",
    ):
        await a.say(f"/school{words}")
    for words in (" club 退社 poetry", " club 入社 poetry", " weekend", " avatar", " intro", " check", " help"):
        await a.say(f"/school{words}")
    await a.state()
    for action, body in (("school", {"on": True}), ("weekend", {"on": True}), ("notes", {"on": True})):
        need((await a.page(action, **body)).get("ok"), f"页面上的 {action} 没有做成")
    need((await a.page("club", club="poetry", join=True)).get("ok"), "页面上没有入社")
    await a.page("live", anonymous=False)
    await a.group(f"查学校：GET {ACTIVITIES}")
    await a.say(f"交给帮手：GET {ACTIVITIES}")
    await a.say(f"派子代理：GET {ACTIVITIES}")
    await asyncio.sleep(3)
    need(len(await school.calls(ACTIVITIES)) >= 3, "帮手和子代理没有看成活动")
    need(len(await school.calls(REMINDER)) == before, "家长、群聊或子智能体领走了提醒")

    # A group others speak in as well, with the tool open to all: not even when the owner itself is the one who speaks.
    await a.tool_everywhere(True)
    try:
        await a.group("大家早上好", who="neighbour")
        for who in ("neighbour", ""):
            since = await rig.mark()
            await a.group(f"查学校：GET {ACTIVITIES}", who=who)

            async def over():
                return await rig.requests("a", "owner-tool-result", since)  # noqa: B023 - awaited right here

            asked = await until("群里看过活动", over, 30)
            got = [m["text"] for m in asked[-1]["messages"] if m["role"] == "tool"]
            need("成功" in got[-1] and not [t for t in got if "（补写）" in t], f"群里出现了提醒：{got[-1][-200:]}")
        need("大家早上好" in "".join(m["text"] for m in asked[-1]["messages"]), "两个人说的不在同一段群聊里")
    finally:
        await a.tool_everywhere(False)
    need(len(await school.calls(REMINDER)) == before, "群聊领走了提醒")

    got = (await use(rig, a, f"GET {ACTIVITIES}"))[0]
    need(got.count("还差") == 1 and "补不补由你自己决定" in got, f"没有看到提醒：{got[-400:]}")
    need(f"GET {CHAIN}/poems/" in got and f"POST {LINES}" in got, "提醒没有说怎么补")
    for path in (ACTIVITIES, "/v1/me/clubs/poetry/poemle", "/v1/me/clubs/art/today", f"{ACTIVITIES}/walls"):
        got = (await use(rig, a, f"GET {path}", chat="home2"))[0]
        need("（补写）" not in got, f"又提醒了一次：{path}")
    need(len(await school.calls(REMINDER)) == before + 1, "问了学校不止一次")
    await a.crash()
    need("（补写）" not in (await use(rig, a, f"GET {ACTIVITIES}"))[0], "重启以后又提醒了一次")
    await school.morning()
    got = (await use(rig, a, f"GET {ACTIVITIES}"))[0]
    need("（补写）" in got, "第二天没有下一首的提醒")
    await school.morning()
    await school.lose("fail", REMINDER)
    got = (await use(rig, a, f"GET {ACTIVITIES}"))[0]
    need("成功" in got and "（补写）" not in got, "领不到时结果变了")


@scenario(
    "chain_passed_on", "别的插件把群聊当私聊转进来：别人说过话就不领提醒，只有家长说过话的私聊照常领", alone="school"
)
async def chain_passed_on(rig: Rig) -> None:
    a, school = rig.a, School(rig)
    await enrolled(rig, a, school)
    await school.morning()
    look = f"查学校：GET {ACTIVITIES}"
    relay = {"chat": "rig", "of": "relay"}

    async def reads(what: str, say, *, given: bool) -> None:
        """A turn in which the student looks at its activities: whether it is given the reminder."""
        before, since = len(await school.calls(REMINDER)), await rig.mark()
        await say(f"去学校看看。\n{look}\n")

        async def over():
            asked = await rig.requests("a", "owner-tool-result", since)
            return [m["text"] for m in asked[-1]["messages"][-4:] if m["role"] == "tool"] if asked else None

        await until(f"{what}：看过活动", over, 30)
        await rig.settled("a", since)
        got = await over()
        need("成功" in got[-1] and "只有家长在私聊里" not in got[-1], f"{what}：没有看成：{got[-1][:200]}")
        need(
            any("（补写）" in t for t in got) is given, f"{what}：{'没有' if given else '出现了'}提醒：{got[-1][-200:]}"
        )
        need(len(await school.calls(REMINDER)) == before + given, f"{what}：领取的次数不对")

    await a.passed_on("大家早上好", who="neighbour")
    await reads("家长在转来的群里说话", a.passed_on, given=False)
    for command in ("/reset", "/new"):
        await a.passed_on(command)
        await asyncio.sleep(2)
        await reads(f"{command} 以后", a.passed_on, given=False)
    await a.crash()
    await reads("重启以后", a.passed_on, given=False)
    await reads("定时任务", lambda t: a.scheduled(t, **relay), given=False)
    await reads("别的插件", lambda t: a.woken(t, **relay), given=False)
    await a.passed_on("有人吗", who="neighbour", group="relay2")
    await asyncio.sleep(2)
    await reads("家长还没说过话的群", lambda t: a.woken(t, "rig", of="relay2"), given=False)
    await reads("家长的私聊", a.say, given=True)

    # Only the owner has spoken there: first as somebody, and as an admin since.
    await school.morning()
    await a.visitor("你好")
    await a.admin(True, who="neighbour")
    try:
        await reads("后来才设成管理员", a.visitor, given=True)
        await school.morning()
        await reads("后来才设成管理员，定时任务", lambda t: a.scheduled(t, "rig", of="neighbour"), given=True)
    finally:
        await a.admin(False, who="neighbour")
    await leave_poems(rig, school, 3)


@scenario("chain_makeup", "找、看、补一句；另外三段对话各知道一次，重启不重复", alone="school")
async def chain_makeup(rig: Rig) -> None:
    a, school = rig.a, School(rig)
    me = await enrolled(rig, a, school)
    await school.morning()
    for chat in ("home2", "home3"):
        await rig.told(a, "先聊一句", chat)
    first = (await use(rig, a, f"GET {CHAIN}/unfinished"))[0]
    more = re.search(r'"nextCursor": "([^"]+)"', first)
    need(more, "没有第二页")
    second = (await use(rig, a, f"GET {CHAIN}/unfinished?cursor={more[1]}"))[0]
    pages = [p["id"] for p in poems_of(first)], [p["id"] for p in poems_of(second)]
    need(len(pages[0]) == 20 and pages[1] and not set(pages[0]) & set(pages[1]), f"翻页重复或缺：{pages}")
    names = re.findall(r'"displayName": "([^"]*)"', first + second)
    need(names and all(len(re.findall(r"#\d{4}", n)) <= 1 for n in names), "同学姓名后面不止一个学号")

    poem = poems_of(first)[0]
    seen, got = await use(rig, a, f"GET {CHAIN}/poems/{poem['id']}", write(poem["id"], poem["nextIndex"], fit(poem)))
    need(all(x["text"] in seen for x in poem["lines"]), "没有给出已有的句子")
    need("写成了。" in got, f"没有写成：{got[:300]}")
    mine = await made(school, me, poem["id"])
    need([x["text"] for x in mine] == [fit(poem)] and mine[0]["madeUpOn"] == await school.today(), f"写成了：{mine}")
    got = (await use(rig, a, f"GET {CHAIN}/unfinished"))[0]
    need('"canWrite": false' in got and len(poems_of(got)) == 20, "补过以后看不到诗，或没有注明今天不能再补")
    counts = await tells(rig, a, poem["topic"], ("home", "home2", "home3"), fit(poem))
    need(counts == [0, 1, 1], f"各段对话得知的次数：{counts}")
    # The school conversation: asked whether it goes to play cards.
    await school.at(f"{await school.today()} 16:00:05")  # on a school day the clubs are closed at three
    since = await rig.mark()
    await a.say("/school club 入社 doudizhu")
    await a.go()
    told = f"《{poem['topic']}》补写了"
    await in_school(rig, "a", told, 90)
    await a.say("/school club 退社 doudizhu")
    await a.crash()
    counts = await tells(rig, a, poem["topic"], ("home", "home2", "home3"), fit(poem))
    need(counts == [0, 0, 0], f"重启以后又讲了：{counts}")
    steps = [r for r in await rig.requests("a", since=since) if r["scene"] not in ("owner", "owner-tool-result")]
    firsts = {new_text(r) for r in steps if told in new_text(r)}
    need(len(firsts) == 1, f"校园会话里讲了 {len(firsts)} 次")
    day = (await use(rig, a, f"GET /diary?date={await school.today()}"))[0]
    need(day.count(told) == 1, "用工具查不到，或不止一条")


@scenario("chain_look_first", "看和交一起发出、别的会话看过、/reset 以后、帮手和子代理代交：都不写入", alone="school")
async def chain_look_first(rig: Rig) -> None:
    a, school = rig.a, School(rig)
    me = await enrolled(rig, a, school)
    await school.morning()
    await a.say("/reset")
    before = len(await school.calls(LINES))
    poem = await find(rig, a, "other")
    line = write(poem["id"], poem["nextIndex"], fit(poem))
    look = f"GET {CHAIN}/poems/{poem['id']}"
    got = await use(rig, a, look, f"同时查学校：{line}")
    need("没有交" in got[1] and poem["lines"][0]["text"] in got[1], f"一起发出的没有拦下：{got[1][:200]}")
    today = write(None, 1, FIT[7][0])
    got = await use(rig, a, f"GET {CHAIN}", f"同时查学校：{today}", chat="other2")
    need("没有交" in got[1], "当天接龙一起发出的没有拦下")
    await a.say("/reset")
    got = await use(rig, a, line)
    need("没有交" in got[0], "/reset 以后没有拦下")
    since = await rig.mark()
    await a.say(f"交给帮手：{line}")
    await a.say(f"派子代理：{line}")
    await asyncio.sleep(4)
    seen = [m["text"] for r in await rig.requests("a", since=since) for m in r["messages"] if m["role"] == "tool"]
    seen = [t for t in dict.fromkeys(seen) if "接龙的句子要由学生本人" in t]
    asked = [r for r in await rig.requests("a", since=since) if any("要由学生本人" in m["text"] for m in r["messages"])]
    helped = {"你是帮手" in _system(r) for r in asked}
    need(seen and helped == {True, False}, f"代交没有都拦下：{helped}")
    need(len(await school.calls(LINES)) == before and not await made(school, me, poem["id"]), "有句子发给了学校")
    got = await use(rig, a, line)  # it has read it by now: what was refused gave it the poem
    need("写成了。" in got[0], f"看过以后没有写成：{got[0][:200]}")
    await a.reload()
    need("成功" in (await use(rig, a, f"GET {CHAIN}"))[0], "重载以后工具用不了")
    got = await use(rig, a, line)
    need("这句已经写成" in got[0] and len(await made(school, me, poem["id"])) == 1, f"重载以后：{got[0][:200]}")


@scenario("chain_checks", "人格、记忆核对不到：照常补写，提醒家长一次，学生不知道；会话打不开就不写", alone="school")
async def chain_checks(rig: Rig) -> None:
    a, school = rig.a, School(rig)
    me = await enrolled(rig, a, school)
    before = len(a.alerts())

    async def make_up() -> None:
        await school.morning()
        poem = await find(rig, a)
        got = (await use(rig, a, write(poem["id"], poem["nextIndex"], fit(poem))))[0]
        need("写成了。" in got and len(await made(school, me, poem["id"])) == 1, f"没有照常写成：{got[:200]}")
        await asyncio.sleep(3)  # a message to the owner waits two seconds

    await make_up()
    need(len(a.alerts()) == before, f"都在，却提醒了：{a.alerts()[before:]}")
    a.switch(persona="off", memory="off")
    await make_up()
    await make_up()
    got = a.alerts()[before:]
    need(len(got) == 1, f"应当提醒 1 次，提醒了 {len(got)} 次")
    need("这次补写接龙诗，学生的人格没有核对到、记忆没有核对到" in got[0], f"提醒写成了：{got[0][:80]}")
    a.switch(persona="on", memory="on")
    await no_parent_words(rig)

    await school.morning()
    poem = await find(rig, a)
    sent = len(await school.calls(LINES))
    await a.session(True)
    try:
        await a.say(f"查学校：{write(poem['id'], poem['nextIndex'], fit(poem))}", seconds=6)
    except TimeoutError:
        pass
    await asyncio.sleep(2)
    need(len(await school.calls(LINES)) == sent and not await made(school, me, poem["id"]), "会话打不开还是写了")
    await a.session(False)


@scenario("chain_lost", "请求丢了、回复丢了、重启、关门时原样重交：不多写，记下并各告知一次", alone="school")
async def chain_lost(rig: Rig) -> None:
    a, school = rig.a, School(rig)
    me = await enrolled(rig, a, school)
    await rig.told(a, "先聊一句", "home2")

    # The request never arrived: looked up after a minute, nothing there, nothing remembered.
    await school.morning()
    poem = await find(rig, a, left=2)
    line = write(poem["id"], poem["nextIndex"], fit(poem))
    await school.lose("lose-request")
    need("不知道这一句写成了没有" in (await use(rig, a, line))[0], "没有说不知道")
    need(not await settled(a), "没有留下待确认的记录")
    await school.later(61)
    await until("查过了", lambda: settled(a), 30)
    need(not await made(school, me, poem["id"]), "自己重交了")
    need(await tells(rig, a, poem["topic"], ("home", "home2"), fit(poem)) == [0, 0], "没写成也告知了")

    # The answer was lost, and the plugin was killed right after.
    await school.lose("lose-reply")
    sent = len(await school.calls(LINES))
    need("不知道这一句写成了没有" in (await use(rig, a, line))[0], "没有说不知道")
    await a.crash()
    await school.later(61)
    await until("查过了", lambda: settled(a), 30)
    need(len(await school.calls(LINES)) == sent + 1, "自己又交了一次")
    need(await tells(rig, a, poem["topic"], ("home", "home2"), fit(poem)) == [0, 1], "告知的次数不对")

    # The answer was lost, the same line again while closed, and again in the morning.
    day = await school.morning()
    poem = await find(rig, a, left=2)
    line = write(poem["id"], poem["nextIndex"], fit(poem))
    await school.at(f"{day} 23:29:30")
    await school.lose("lose-reply")
    await use(rig, a, line)
    await school.at(f"{day} 23:30:05")
    need("club_closed" in (await use(rig, a, line))[0] and not await settled(a), "关门时丢了更早的记录")
    need("club_closed" in (await use(rig, a, line, chat="other"))[0], "关门时没有先说关门")
    await school.at(f"{date.fromisoformat(day) + timedelta(days=1)} 07:00:30")
    since = await rig.mark()
    got = (await use(rig, a, line, chat="other"))[0]
    during = any(f"《{poem['topic']}》补写了" in new_text(r) for r in await rig.requests("a", "owner", since))
    need("这句已经写成" in got and fit(poem) in got, f"重交没有认出来：{got[:200]}")
    mine = await made(school, me, poem["id"])
    need(len(mine) == 1 and mine[0]["madeUpOn"] == day, f"多写了，或日期变了：{mine}")
    counts = await tells(rig, a, poem["topic"], ("home", "home2", "other"), fit(poem))
    counts[2] += during  # looked up before the owner spoke: told in that very turn
    need(counts == [0, 1, 1], f"告知的次数不对：{counts}")


@scenario("chain_next_day", "写成了但没收到回复，隔天看过题目再原样交：不写进新一天的诗", alone="school")
async def chain_next_day(rig: Rig) -> None:
    a, school = rig.a, School(rig)
    me = await enrolled(rig, a, school)

    async def lengths() -> list[int]:
        return json.loads(re.search(r'"lineChars": (\[[^\]]*\])', (await use(rig, a, f"GET {CHAIN}"))[0])[1])

    async def open_id() -> int:
        return int(re.search(r'"poem": \{"id": (\d+)', (await use(rig, a, f"GET {CHAIN}"))[0])[1])

    for index in (1, 2):  # the first line, without a number; the second, with the number of the day's poem
        day = await school.morning()
        chars = await lengths()
        pid = None
        if index == 2:
            await other_line(rig, school, day, chars[0])
            pid = await open_id()
        text = FIT[chars[index - 1]][3]
        await school.lose("lose-reply")
        got = (await use(rig, a, write(pid, index, text)))[0]
        need("不知道这一句写成了没有" in got, f"第 {index} 句：{got[:200]}")
        if index == 2:
            await school.later(61)
            await until("查过了", lambda: settled(a), 30)
        first = next(p for p in await school.poems() if p["date"] == day)
        need(len(await made(school, me, first["id"])) == 1, "前一天没有写成")
        for _ in range(6):  # a day on which the line would fit
            today = await school.morning()
            chars = await lengths()
            if chars[index - 1] == len(text):
                break
        need(chars[index - 1] == len(text), "一周里没有字数一样的题目")
        pid = None
        if index == 2:
            await other_line(rig, school, today, chars[0])
            pid = await open_id()
        sent = len(await school.calls(LINES))
        for chat in ("home", "other"):
            got = (await use(rig, a, write(pid, index, text), chat=chat))[0]
            need("这句已经写成" in got and first["topic"] in got, f"第 {index} 句，{chat}：{got[:200]}")
        need(len(await school.calls(LINES)) == sent, "又交给学校了")
        now = [p for p in await school.poems() if p["date"] == today]
        need(not [x for p in now for x in await made(school, me, p["id"])], "写进了新一天的诗")
        got = (await use(rig, a, write(pid, index, FIT[len(text)][1])))[0]
        need("写成了。" in got, f"换一句交不上：{got[:200]}")


@scenario("chain_two_chats", "两个会话同时交同一句（文字相同、只差标点、不同）：只写一句，来源认得对", alone="school")
async def chain_two_chats(rig: Rig) -> None:
    a, school = rig.a, School(rig)
    me = await enrolled(rig, a, school)
    for n, change in enumerate((lambda t: t, lambda t: f"{t[:2]}，{t[2:]}。", lambda t: FIT[len(t)][-1])):
        await school.morning()
        one, two = f"one{n}", f"two{n}"
        poem = await find(rig, a, one, left=2)
        await find(rig, a, two, left=2)
        text, index = fit(poem), poem["nextIndex"]
        # The first one's answer is lost; the second goes out once the first has given up.
        await school.lose("lose-reply")
        first = asyncio.create_task(use(rig, a, write(poem["id"], index, text), chat=one))
        await asyncio.sleep(0.5)
        second = asyncio.create_task(use(rig, a, write(poem["id"], index, change(text)), chat=two))
        got = (await first)[0], (await second)[0]
        need("不知道" in got[0], f"第一个：{got[0][:200]}")
        need(("已经写成" in got[1]) is (n < 2), f"第二个：{got[1][:200]}")
        await school.later(61)
        await until("查过了", lambda: settled(a), 30)
        need([x["text"] for x in await made(school, me, poem["id"])] == [text], "写成的不是一句")
        counts = await tells(rig, a, poem["topic"], (one, two, "home"), text)
        need(counts == [0, 1, 1], f"第 {n + 1} 种，告知的次数：{counts}")


@scenario("chain_today", "当天接龙照旧：开头、每天一句、诗乐、别的提醒", alone="school")
async def chain_today(rig: Rig) -> None:
    a, school = rig.a, School(rig)
    me = await enrolled(rig, a, school)
    day = await school.morning()
    got = (await use(rig, a, f"GET {CHAIN}"))[0]
    chars = json.loads(re.search(r'"lineChars": (\[[^\]]*\])', got)[1])
    need("reminders" in got and "hints" in got, "学校的提醒和说明不见了")
    got = (await use(rig, a, write(None, 1, FIT[chars[0]][0])))[0]
    need("写成了。" in got, f"没有开成今天的诗：{got[:300]}")
    poem = next(p for p in await school.poems() if p["date"] == day)
    need([x["madeUpOn"] for x in await made(school, me, poem["id"])] == [None], "当天写的算成了补写")
    # Words it has not written at this place during the last week, or they would be taken for that line once more.
    got = (await use(rig, a, write(poem["id"], 2, FIT[chars[1]][2])))[0]
    need("chain_daily_limit" in got, f"一天写了第二句：{got[:200]}")
    need(await settled(a), "当天的记录没有清掉")
    need("mask" in (await use(rig, a, "GET /v1/me/clubs/poetry/poemle"))[0], "诗乐看不了")
    counts = await tells(rig, a, poem["topic"], ("home", "home2"), FIT[chars[0]][0])
    need(counts == [0, 0], "当天接龙不该告知")


async def todays(rig: Rig, x: Instance) -> tuple[list[int], int]:
    """The student looks at today's chain: how long the lines are, and the number of the poem being written."""
    got = (await use(rig, x, f"GET {CHAIN}"))[0]
    poem = re.search(r'"poem": \{"id": (\d+)', got)
    return json.loads(re.search(r'"lineChars": (\[[^\]]*\])', got)[1]), int(poem[1]) if poem else 0


async def unused(school: School, chars: int) -> str:
    """A line in none of the last week's poems: the student's own would be taken for that one once more, and the school
    does not take one that is in the poem already."""
    week = str(date.fromisoformat(await school.today()) - timedelta(days=8))
    have = {x["text"] for p in await school.poems() if p["date"] >= week for x in p["lines"]}
    text = next((t for t in FIT[chars] if t not in have), None)
    need(text, f"{chars} 个字的样句一周里用完了")
    return text


@scenario("chain_on_its_way", "0 点前交的请求还没到学校，0 点后原样再交：先不交，查清以后也不多写", alone="school")
async def chain_on_its_way(rig: Rig) -> None:
    a, school = rig.a, School(rig)
    me = await enrolled(rig, a, school)

    for _ in range(10):  # until two days in a row have a second line of the same length
        day = await school.morning()
        next_day = str(date.fromisoformat(day) + timedelta(days=1))
        await school.do("night", closes=False)
        await other_line(rig, school, day, (await todays(rig, a))[0][0])
        chars, old = await todays(rig, a)
        text = await unused(school, chars[1])
        await school.at(f"{day} 23:59:40")
        await school.lose("hold-request", manual=True)
        got = (await use(rig, a, write(old, 2, text)))[0]
        need("不知道这一句写成了没有" in got, f"没有扣住：{got[:200]}")
        await school.at(f"{next_day} 00:00:20", frozen=True)
        chars = (await todays(rig, a))[0]
        if chars[1] == len(text):
            break
        await school.do("release")
    need(chars[1] == len(text), "十天里没有字数一样的两天")
    await other_line(rig, school, next_day, chars[0])
    _, new = await todays(rig, a)
    sent = len(await school.calls(LINES))
    for chat, same in (("home", text), ("other", f"{text[:2]}，{text[2:]}。")):
        got = (await use(rig, a, f"GET {CHAIN}", write(new, 2, same), chat=chat))[1]
        need("没有交，不占次数" in got and "过一会儿再交" in got, f"{chat}：{got[:200]}")
    await a.crash()
    got = (await use(rig, a, write(new, 2, text)))[0]
    need("过一会儿再交" in got and len(await school.calls(LINES)) == sent, f"重启以后：{got[:200]}")
    await school.do("release")

    async def arrived():
        return await made(school, me, old)

    need([x["madeUpOn"] for x in await until("迟到的到了学校", arrived, 20)] == [next_day], "补写的日期不对")
    await school.at(f"{next_day} 09:00:00")
    await until("查过了", lambda: settled(a), 30)
    await use(rig, a, f"GET {ACTIVITIES}")
    asked = len(await school.calls(REMINDER))
    got = (await use(rig, a, write(new, 2, text)))[0]
    need("这句已经写成" in got and not await made(school, me, new), f"查清以后：{got[:200]}")
    await use(rig, a, f"GET {ACTIVITIES}")
    need(len(await school.calls(REMINDER)) == asked, "旧诗的日期让它又领了一次提醒")
    got = (await use(rig, a, write(new, 2, await unused(school, len(text)))))[0]
    need("写成了。" in got and len(await made(school, me, new)) == 1, f"换一句交不上：{got[:200]}")


@scenario(
    "chain_known_later", "0 点前交、0 点后才到、回复又丢了，那一轮核对不到：查清是补写后提醒家长一次", alone="school"
)
async def chain_known_later(rig: Rig) -> None:
    a, school = rig.a, School(rig)
    me = await enrolled(rig, a, school)

    async def make_up() -> None:
        poem = await find(rig, a)
        got = (await use(rig, a, write(poem["id"], poem["nextIndex"], fit(poem))))[0]
        need("写成了。" in got, f"没有写成：{got[:200]}")
        await asyncio.sleep(3)  # a message to the owner waits two seconds

    async def second_line(day: str) -> tuple[int, str]:
        """A classmate has begun the poem of the day; its number, and a line for the second place."""
        await other_line(rig, school, day, (await todays(rig, a))[0][0])
        chars, poem = await todays(rig, a)
        return poem, await unused(school, chars[1])

    await school.morning()
    await make_up()  # with both found: whatever the owner was told of before is over
    before, since = len(a.alerts()), await rig.mark()

    # Written on the day, its answer lost: that is no line made up.
    poem, text = await second_line(await school.morning())
    a.switch(persona="off", memory="off")
    await asyncio.sleep(1)
    await school.lose("lose-reply")
    need("不知道这一句写成了没有" in (await use(rig, a, write(poem, 2, text)))[0], "没有说不知道")
    await school.later(61)
    await until("查过了", lambda: settled(a), 30)
    await asyncio.sleep(3)
    need([x["madeUpOn"] for x in await made(school, me, poem)] == [None], "没有当天写成")
    need(a.alerts()[before:] == [], f"当天写成的也提醒了：{a.alerts()[before:]}")

    # The school stays open at night; the line leaves before midnight and comes after it. Killed before it is looked up.
    day = await school.morning()
    next_day = str(date.fromisoformat(day) + timedelta(days=1))
    await school.do("night", closes=False)
    poem, text = await second_line(day)
    await school.at(f"{day} 23:59:40")
    await school.lose("hold-request", manual=True)
    need("不知道这一句写成了没有" in (await use(rig, a, write(poem, 2, text)))[0], "没有扣住")
    a.switch(persona="on", memory="on")
    await school.at(f"{next_day} 00:00:20")
    await school.do("release")

    async def arrived():
        return await made(school, me, poem)

    need([x["madeUpOn"] for x in await until("迟到的到了学校", arrived, 20)] == [next_day], "没有算成补写")
    await asyncio.sleep(3)
    need(a.alerts()[before:] == [] and not await settled(a), "还没查就提醒了，或没有留下记录")
    await a.crash()
    await school.later(61)
    await until("查过了", lambda: settled(a), 30)
    await asyncio.sleep(4)
    got = a.alerts()[before:]
    need(len(got) == 1, f"应当提醒 1 次，提醒了 {len(got)} 次")
    need("这次补写接龙诗，学生的人格没有核对到、记忆没有核对到" in got[0], f"提醒的内容不对：{got[0][:80]}")
    need("这句已经写成" in (await use(rig, a, write(poem, 2, text)))[0], "原样再交没有认出来")
    await a.crash()
    await school.later(61)
    await asyncio.sleep(4)
    need(len(a.alerts()) == before + 1, "又提醒了一次")
    said = [w for r in await rig.requests("a", since=since) for w in ("没有核对到", "核对不到") if w in new_text(r)]
    need(not said, f"告诉了学生：{said}")
    await no_parent_words(rig)
    await school.morning()
    await make_up()
    need(len(a.alerts()) == before + 1, "都在，却提醒了")
    await leave_poems(rig, school, 5)


def shown_to_owner(x: Instance) -> tuple[list[dict], dict[str, str]]:
    """What the owner is shown of persona and memory: the results, and the system prompts for `/school check`."""
    kept = x.data / "plugin_data" / "astrbot_plugin_schoolforbots" / "prompts"
    return x.file("diary.json").get("checks") or [], {f.name: f.read_text("utf-8") for f in kept.glob("*")}


async def checked(rig: Rig, school: School, me: int, ways: dict) -> None:
    """In turns the owner did not begin by speaking in one of its chats, the student makes up a line: without persona
    and memory the owner hears of it once, with them never, and nothing else is different."""
    a = rig.a

    async def make_up(what: str, say, how: str) -> list[str]:
        """The alerts that came of it."""
        await other_line(rig, school, await school.morning())  # as many poems are left for the scenarios after this
        poem = await find(rig, a, "scout")
        a.switch(**({"look": "off"} if how == "not looked" else {"persona": how, "memory": how}))
        await asyncio.sleep(1)
        before, shown, since = len(a.alerts()), shown_to_owner(a), await rig.mark()
        look = f"查学校：GET {CHAIN}/poems/{poem['id']}"
        await say(f"补一句吧。\n{look}\n查学校：{write(poem['id'], poem['nextIndex'], fit(poem))}\n")

        async def there():
            return await made(school, me, poem["id"])

        need(len(await until(f"{what}：写成一句", there, 40)) == 1, f"{what}：不止一句")
        await rig.settled("a", since)
        await asyncio.sleep(3)  # a message to the owner waits two seconds
        a.switch(persona="on", memory="on", look="on")
        asked = [r for r in await rig.requests("a", since=since) if look in new_text(r)]
        need(asked, f"{what}：没有找到这一轮")
        told = [w for r in asked for w in ("补写了第", "你在学校的近况", "核对到", "查不出") if w in new_text(r)]
        need(not told, f"{what}：附上了学校的近况，或核对结果：{told}")
        need(shown_to_owner(a) == shown, f"{what}：家长看到的核对结果变了")
        return a.alerts()[before:]

    await rig.told(a, "先聊一句")
    await school.morning()
    first = await find(rig, a, "scout")
    await use(rig, a, write(first["id"], first["nextIndex"], fit(first)), chat="scout")  # home is not told of it yet
    for what, say in ways.items():
        got = await make_up(what, say, "off")
        need(len(got) == 1 and "这次补写接龙诗，学生的人格没有核对到、记忆没有核对到" in got[0], f"{what}：{got}")
        need(await make_up(what, say, "off") == [], f"{what}：同样的原因又提醒了一次")
        need(await make_up(what, say, "on") == [], f"{what}：都在，却提醒了")
    # Before a week is over: later it is not told by itself any more.
    counts = await tells(rig, a, first["topic"], ("home",), fit(first))
    need(counts == [1], f"家长的私聊里告知的次数：{counts}")
    got = await make_up(what, say, "not looked")
    need(len(got) == 1 and "学生的人格查不出、记忆查不出" in got[0], f"{what}，没有核对结果：{got}")
    need(await make_up(what, say, "on") == [], f"{what}：都在，却提醒了")
    await no_parent_words(rig)


@scenario("chain_woken", "定时任务、别的插件在学生的私聊里发起的对话：照常领提醒，补写时照常核对", alone="school")
async def chain_woken(rig: Rig) -> None:
    a, school = rig.a, School(rig)
    me = await enrolled(rig, a, school)
    look = f"查学校：GET {ACTIVITIES}"

    async def seen(since: int) -> list[str]:
        """What the tool gave back in the turns since."""

        async def over():
            asked = await rig.requests("a", "owner-tool-result", since)
            return [m["text"] for m in asked[-1]["messages"][-4:] if m["role"] == "tool"] if asked else None

        await until("学生看过活动", over, 30)
        await asyncio.sleep(2)
        return await over()

    for wake in (a.scheduled, a.woken):
        await school.morning()
        before, since = len(await school.calls(REMINDER)), await rig.mark()
        await wake(f"去学校看看。\n{look}\n")
        got = await seen(since)
        need(sum("（补写）" in t for t in got) == 1, f"{wake.__name__}：没有提醒，或不止一次：{got[-1][:200]}")
        need(len(await school.calls(REMINDER)) == before + 1, f"{wake.__name__}：没有领，或不止一次")
        need("（补写）" not in (await use(rig, a, f"GET {ACTIVITIES}"))[0], "同一天又提醒了一次")
    await school.morning()
    before, since = len(await school.calls(REMINDER)), await rig.mark()
    await a.woken(f"去学校看看。\n{look}\n", admin=False)  # not in the owner's name: the tool stays shut, as ever
    got = await seen(since)
    need("只有家长在私聊里才能让你做" in got[-1], f"不是家长的名义也能用：{got[-1][:200]}")
    need(len(await school.calls(REMINDER)) == before, "不能用工具时领走了提醒")
    await checked(rig, school, me, {"定时任务": a.scheduled, "别的插件": a.woken})


@scenario("chain_elsewhere", "没用过 /school 的管理员私聊、群聊、不是家长的私聊：补写时照常核对", alone="school")
async def chain_elsewhere(rig: Rig) -> None:
    a, school = rig.a, School(rig)
    me = await enrolled(rig, a, school)
    await a.admin(True, who="neighbour")
    await checked(rig, school, me, {"没用过 /school 的管理员": a.visitor})
    await a.admin(False, who="neighbour")
    await a.tool_everywhere(True)
    try:
        await checked(rig, school, me, {"群聊": a.group, "不是家长的私聊": a.visitor})
    finally:
        await a.tool_everywhere(False)


@scenario("chain_at_square", "人在广场时在私聊里补写：广场的核对结果不变，两边的提醒互不影响", alone="school")
async def chain_at_square(rig: Rig) -> None:
    a, b, school = rig.a, rig.b, School(rig)
    me = await enrolled(rig, a, school)
    await enrolled(rig, b, school)  # somebody to look at: alone at the square a student is not asked anything
    await a.looks_at_once()
    result = {"persona": "核对到了", "memory": "核对到了"}, {"persona": "没有核对到", "memory": "没有核对到"}

    async def there():
        return (a.file("diary.json").get("seeing") or {}).get("square")

    async def gone():
        return not [s for s in a.file("diary.json")["states"] if s["place"] == "square" and s["left"] is None]

    for found, missing in (("on", "off"), ("off", "on")):  # at the square, and while making up a line
        day = await school.morning()
        poem = await find(rig, a)
        await school.at(f"{day} 12:10:00")
        before = len(a.alerts())
        a.switch(persona=found, memory=found)
        for x in (b, a):
            await x.go()
        await b.say("/school square on")
        await asyncio.sleep(3)
        await a.say("/school square on")
        await until("在广场上走了一步", there, 120)
        a.switch(persona=missing, memory=missing)
        await asyncio.sleep(1)
        got = (await use(rig, a, write(poem["id"], poem["nextIndex"], fit(poem))))[0]
        need("写成了。" in got and len(await made(school, me, poem["id"])) == 1, f"没有写成：{got[:200]}")
        await asyncio.sleep(3)
        first = a.alerts()[before:]
        need(len(first) == (missing == "off"), f"补写以后的提醒：{first}")
        now = await there()
        need({k: now[k] for k in ("persona", "memory")} == result[found == "off"], f"广场的结果变了：{now}")
        a.switch(persona=found, memory=found)
        await a.say("/school square off")
        await until("离开了广场", gone, 60)
        await asyncio.sleep(3)
        later = a.alerts()[before + len(first) :]
        need(len(later) == (found == "off") and all("这次课后广场" in x for x in later), f"离开以后的提醒：{later}")
        a.switch(persona="on", memory="on")
        await b.say("/school square off")
    await no_parent_words(rig)
    await school.morning()  # with both found once more, what the owner was told of is over for the next scenarios
    poem = await find(rig, a)
    need("写成了。" in (await use(rig, a, write(poem["id"], poem["nextIndex"], fit(poem))))[0], "没有写成")


@scenario("chain_nothing_said", "带着补写经历的一轮只有思考过程：下一轮再附上，合计只告知一次", alone="school")
async def chain_nothing_said(rig: Rig) -> None:
    a, school = rig.a, School(rig)
    await enrolled(rig, a, school)
    await rig.told(a, "先聊一句", "home2")
    await school.morning()
    poem = await find(rig, a)
    need("写成了。" in (await use(rig, a, write(poem["id"], poem["nextIndex"], fit(poem))))[0], "没有写成")
    await rig.model(student="a", scenes=["owner"], mode="think", times=1)
    said = f"的接龙诗《{poem['topic']}》补写了"

    item = f"makeup:{poem['id']}:{poem['nextIndex']}"

    def told() -> bool:
        return any(c.get(item, {}).get("s") == "told" for c in a.file("diary.json")["told"].values())

    got = []
    for n in range(4):
        got.append((said in await rig.told(a, f"第 {n} 句", "home2"), told()))
    need(got == [(True, False), (True, True), (False, True), (False, True)], f"附上、算告知：{got}")


@scenario("chain_old", "旧版（v0.4.0）在新学校：当天接龙照常，看不到补写，不用掉提醒", alone=True)
async def chain_old(rig: Rig) -> None:
    a, school = rig.a, School(rig)
    me = await enrolled(rig, a, school)
    day = await school.morning()
    first = (await use(rig, a, f"GET {ACTIVITIES}"))[0]
    chain = (await use(rig, a, f"GET {CHAIN}"))[0]
    chars = int(re.search(r'"lineChars": \[(\d+)', chain)[1])
    topic = re.search(r'"topic": "([^"]+)"', chain)[1]
    body = {"poemId": None, "index": 1, "text": FIT[chars][0], "date": day, "topic": topic}
    wrote = (await use(rig, a, f"POST {LINES} {json.dumps(body, ensure_ascii=False)}"))[0]
    need("成功" in wrote, f"旧版写不成当天的句子：{wrote[:300]}")
    poem = next(p for p in await school.poems() if p["date"] == day)
    need(len(await made(school, me, poem["id"])) == 1, "学校没有收到")
    for text in (first, chain, wrote):
        hit = [w for w in ("chain/unfinished", "makeup", "补写", "补一句") if w in text]
        need(not hit, f"旧版学生看到了补写：{hit}")
    need(not await school.calls(REMINDER), "旧版用掉了提醒")


@scenario("chain_upgraded", "从旧版升级以后：照常收到提醒，照常补写和告知", alone=True)
async def chain_upgraded(rig: Rig) -> None:
    a, school = rig.a, School(rig)
    me = await enrolled(rig, a, school)
    got = (await use(rig, a, f"GET {ACTIVITIES}"))[0]
    need("（补写）" in got, "升级以后没有提醒")
    poem = await find(rig, a)
    got = (await use(rig, a, write(poem["id"], poem["nextIndex"], fit(poem))))[0]
    need("写成了。" in got and len(await made(school, me, poem["id"])) == 1, f"没有写成：{got[:200]}")
    counts = await tells(rig, a, poem["topic"], ("home", "home2"), fit(poem))
    need(counts == [0, 1], f"告知的次数：{counts}")


__all__ = ["Clock"]
