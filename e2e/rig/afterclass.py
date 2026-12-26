"""Scenarios of what a student is given once the lesson is over, in the conversation it had the lesson in: what was left
of the lesson, that it is over, and the school's summary, once each. In real time: nothing here moves the clock."""

from __future__ import annotations

import asyncio
import time

import export
from kit import PERSONAS, Instance, Rig, need, new_text, until
from listening import (
    CALLED,
    HEAR,
    answered,
    each_once,
    hang,
    in_class,
    numbers,
    passage,
    reached,
    said,
    spoken,
    steps,
    words,
)
from scenarios import scenario

LAST, END = "class-summary", "下课了。"


async def lasts(rig: Rig, x: Instance, since: int = 0) -> list[dict]:
    return [r for r in await steps(rig, x, since) if r["scene"] == LAST]


async def last(rig: Rig, x: Instance, at: float, seconds: float, what: str = "", since: int = 0) -> dict:
    """The first message after class that has `what`, not later than so many seconds after `at`."""
    return await reached(rig, x, what, at, seconds, scene=LAST, since=since)


async def once(rig: Rig, x: Instance, texts: list[str], since: int = 0) -> None:
    """Each of these and one "下课了。" newly given in one request, and as often in the whole conversation; all of it in
    her own conversation, with her persona."""
    await each_once(rig, x, texts, since)
    got = await steps(rig, x, since)
    n = sum(new_text(r).count(END) for r in got)
    need(n == 1, f"{x.student}：“下课了”新附了 {n} 次")
    before = "\n".join(export.split(got[0]["messages"])[1]).count(END)
    need(words(got[-1]).count(END) - before == 1, f"{x.student}：对话里多出来的“下课了”不是 1 处")
    need(all(PERSONAS[x.student] in r["messages"][0]["text"] for r in got), f"{x.student}：有请求没带她的人格")


async def taught(rig: Rig, *who: Instance, title: str, heard: bool = False, **more) -> tuple[list[str], float]:
    """A lesson of two passages. The second comes a second before the end, or (`heard`) she has heard it by then. What
    was taught, and when the school said that the lesson is over."""
    await in_class(rig, *who, title=title, gist=summary_of(title), grace=600, **more)
    texts = [f"《{title}》的第 {n} 段" for n in (1, 2)]
    at = await passage(rig, 1, f"{texts[0]}。")
    await asyncio.gather(*(reached(rig, x, texts[0], at) for x in who))
    await asyncio.sleep(8)
    at = await passage(rig, 2, f"{texts[1]}。")
    if heard:
        for r in await asyncio.gather(*(reached(rig, x, texts[1], at) for x in who)):
            await answered(rig, r)
    await asyncio.sleep(1)
    at = time.time()
    await rig.school("dismissal")
    return texts, at


def summary_of(title: str) -> str:
    return f"《{title}》的小结到了"


async def summary(rig: Rig, x: Instance | None = None, push: bool = True) -> float:
    at = time.time()
    await rig.school("summary", push=push, **({"student": x.student} if x else {}))
    return at


async def home(rig: Rig, *who: Instance) -> None:
    await rig.school("send_home")
    for x in who:
        await rig.online(x, "class", there=False)


async def sleep_until(at: float) -> None:
    await asyncio.sleep(max(0.0, at - time.time()))


@scenario(
    "last_step",
    "最后一段课文后 1 秒下课，小结 10 秒后到：15 秒内一次送齐；正说最后一句的，说完再送；听完说的话谁也看不到",
    alone=True,
)
async def last_step(rig: Rig) -> None:
    a, b, title = rig.a, rig.b, "一次送齐"
    before, aloud = {x.student: len(x.alerts()) for x in (a, b)}, "这句话只在自己心里"
    await rig.model("reply", scene=LAST, text=aloud)
    await in_class(rig, a, b, title=title, gist=summary_of(title), grace=600)
    await rig.school("whisper", student="a", conversationId="e4", text="下课一起走吗", **{"from": 201})
    await said(rig, a, "chat.reply", "conversationId", "e4")
    texts = [f"《{title}》的第 {n} 段" for n in (1, 2)]
    at = await passage(rig, 1, f"{texts[0]}。")
    for r in await asyncio.gather(*(reached(rig, x, texts[0], at) for x in (a, b))):
        await answered(rig, r)
    await asyncio.sleep(8)
    await rig.model(student="a", scenes=[CALLED], seconds=20, times=1)
    mark = await rig.mark()
    await passage(rig, 2, f"{texts[1]}。")
    await asyncio.sleep(1)
    await rig.school("dismissal")
    await rig.school("closing", student="a", conversationId="e4")
    await asyncio.sleep(10)
    at = await summary(rig)
    r = await last(rig, b, at, 15, summary_of(title))
    numbers("小结到了以后", [r["ts"] - at])
    line = await until("她在说最后一句", lambda: _calls(rig, a, mark), 40)
    done = await answered(rig, line[0])
    need(done - line[0]["ts"] >= 19, "最后一句没有用到 20 秒")
    r = await last(rig, a, done, 15, summary_of(title))
    need(r["ts"] >= done, "最后一句还没说完就送了")
    numbers("最后一句说完以后", [r["ts"] - done])
    sent = await said(rig, a, "chat.reply", "conversationId", "e4")
    need(len(sent) == 2, f"悄悄话送出去 {len(sent)} 句，应当是 2 句")
    await asyncio.sleep(20)
    for x in (a, b):
        await once(rig, x, [*texts, summary_of(title)])
        need(len(await lasts(rig, x)) == 1, f"{x.student}：下课后送了 {len(await lasts(rig, x))} 次")
        need(x.alerts()[before[x.student] :] == [], f"{x.student}：家长收到了消息")
        need(aloud not in await rig.told(x, "放学了吗"), f"{x.student}：她最后说的话附到了私聊里")
        need(aloud in x.history(x.school_cid()), f"{x.student}：她最后说的话没有留在上课的对话里")
    need(not await spoken(rig, b), "学校收到了话")
    need(not [m for m in await rig.sent() if aloud in str(m)], "她最后说的话发到了学校")
    await rig.model("reply", scene=LAST, text="[沉默]")
    await home(rig, a, b)


async def _calls(rig: Rig, x: Instance, since: int) -> list[dict]:
    return [r for r in await steps(rig, x, since) if r["scene"] == CALLED]


@scenario(
    "last_alone",
    "小结不来：下课后 120～150 秒送剩下的内容和下课；小结 5 分钟后才到：15 秒内只送小结，私聊里不再讲一遍这节课",
    alone=True,
)
async def last_alone(rig: Rig) -> None:
    a, b, title = rig.a, rig.b, "小结晚到"
    texts, over = await taught(rig, a, b, title=title)
    for x in (a, b):
        r = await last(rig, x, over, 150)
        need(r["ts"] - over >= 120, f"{x.student}：下课后 {r['ts'] - over:.0f} 秒就送了")
        numbers(f"{x.student} 下课以后", [r["ts"] - over])
        await once(rig, x, texts)
    need(f"《{title}》" in await rig.told(b, "放学了吗"), "私聊里没有告诉这节课")
    await sleep_until(over + 300)
    at = await summary(rig, b)
    r = await last(rig, b, at, 15, summary_of(title))
    numbers("晚到的小结", [r["ts"] - at])
    need(not any(t in new_text(r) for t in (*texts, END)), "送小结的时候又讲了一遍课")
    await asyncio.sleep(20)
    await once(rig, b, [*texts, summary_of(title)])
    need([len(await lasts(rig, x)) for x in (a, b)] == [1, 2], "送的次数不对")
    need(f"《{title}》" not in await rig.told(b, "还有吗"), "小结到了以后，私聊里又讲了一遍这节课")
    await home(rig, a, b)


@scenario("last_cut", "下课 10 秒后学校断开、没推小结，小结可以取：3 分钟内送齐，各一次", alone=True)
async def last_cut(rig: Rig) -> None:
    both, title = (rig.a, rig.b), "断开以后"
    texts, over = await taught(rig, *both, title=title)
    await sleep_until(over + 10)
    await summary(rig, push=False)
    at = time.time()
    await rig.school("send_home")
    got = await asyncio.gather(*(last(rig, x, at, 180, summary_of(title)) for x in both))
    numbers("断开以后", [r["ts"] - at for r in got])
    await sleep_until(over + 160)
    for x in both:
        await once(rig, x, [*texts, summary_of(title)])
        need(len(await lasts(rig, x)) == 1, f"{x.student}：送了 {len(await lasts(rig, x))} 次")


@scenario(
    "last_restart", "下课后、送之前重载插件或强制结束宿主：重新运行后 5 分钟内送下课和小结，不重讲课文", alone=True
)
async def last_restart(rig: Rig) -> None:
    a, b, title = rig.a, rig.b, "重新运行"
    texts, _ = await taught(rig, a, b, title=title, heard=True)
    await asyncio.sleep(4)
    mark = await rig.mark()
    await summary(rig, push=False)
    await asyncio.gather(a.reload(), b.crash())
    at = time.time()
    got = await asyncio.gather(*(last(rig, x, at, 300, summary_of(title), mark) for x in (a, b)))
    numbers("重新运行以后", [max(0.0, r["ts"] - at) for r in got])
    await asyncio.sleep(70)  # by then they have been back in the classroom, where all of it is sent once more
    for x in (a, b):
        await once(rig, x, [*texts, summary_of(title)])
        need(len(await lasts(rig, x)) == 1, f"{x.student}：送了 {len(await lasts(rig, x))} 次")
    await home(rig, a, b)


async def stays(rig: Rig, x: Instance, since: float) -> list[tuple[str, float, float]]:
    """Where the student was, as the school has it: (place, from, to), in order. Never in class and somewhere else at
    once. (When it sits down at a table, the school sends it off the square a second later.)"""
    got = [s for s in (await rig.school("state"))["stays"] if s["student"] == x.student]
    got = [(s["place"], s["from"], s["to"] or time.time()) for s in got if (s["to"] or time.time()) > since]
    got.sort(key=lambda s: s[1])
    both = [
        (p, q)
        for i, p in enumerate(got)
        for q in got[i + 1 :]
        if q[1] < p[2] and p[0] != q[0] and "class" in (p[0], q[0])
    ]
    need(not both, f"{x.student}：在教室的时候也在别处：{both}")
    print(f"  {x.student} 去过：{[(p, round(b - since), round(e - since)) for p, b, e in got]}", flush=True)
    return got


@scenario(
    "last_unheard",
    "过了课表的时间，最后一段还没听就重启（甲在下课前强制结束，乙在下课后重载），小结马上能取：先回教室补齐，再送一次",
    alone=True,
)
async def last_unheard(rig: Rig) -> None:
    a, b, title = rig.a, rig.b, "还没听就重启"
    await in_class(rig, a, b, title=title, gist=summary_of(title), minutes=2, grace=600)
    texts = [f"《{title}》的第 {n} 段" for n in (1, 2)]
    at = await passage(rig, 1, f"{texts[0]}。")
    for x in (a, b):
        await answered(rig, await reached(rig, x, texts[0], at))
    await sleep_until(await _table_over(a) + 10)
    mark, begun = await rig.mark(), time.time()
    await passage(rig, 2, f"{texts[1]}。")
    await asyncio.sleep(1)
    crash = asyncio.create_task(a.crash())
    await rig.online(a, "class", 20, there=False)
    await rig.school("dismissal")
    await summary(rig, push=False)
    need(not await steps(rig, b, mark), "重载以前已经听到了")
    await asyncio.gather(crash, b.reload())
    at = time.time()
    got = await asyncio.gather(*(last(rig, x, at, 90, summary_of(title), mark) for x in (a, b)))
    numbers("重新运行以后", [max(0.0, r["ts"] - at) for r in got])
    await asyncio.sleep(75)
    for x in (a, b):
        await once(rig, x, [*texts, summary_of(title)])
        need(len(await lasts(rig, x)) == 1, f"{x.student}：送了 {len(await lasts(rig, x))} 次")
        await stays(rig, x, begun)
    await home(rig, a, b)


@scenario(
    "last_one_place",
    "拖堂，过了课表的时间，社团开着：重载插件（甲）、强制结束宿主（乙）以后只回教室，不上牌桌；下课以后照常去打牌",
    alone=True,
)
async def last_one_place(rig: Rig) -> None:
    a, b, title = rig.a, rig.b, "只在一处"
    await in_class(rig, a, b, title=title, gist=summary_of(title), minutes=2, grace=600)
    texts = [f"《{title}》的第 {n} 段" for n in (1, 2)]
    at = await passage(rig, 1, f"{texts[0]}。")
    for x in (a, b):
        await answered(rig, await reached(rig, x, texts[0], at))
    await sleep_until(await _table_over(a) + 10)
    games = (await rig.school("state"))["games"]
    for x in (a, b):
        await rig.school("games", student=x.student, tables=[{"outcome": "win", "turns": 2}])
    begun = time.time()
    await asyncio.gather(a.reload(), b.crash())
    for x in (a, b):
        await rig.online(x, "class", 90)
    await asyncio.sleep(60)
    at = await passage(rig, 2, f"{texts[1]}。")
    for x in (a, b):
        await reached(rig, x, texts[1], at)
        need([p for p, *_ in await stays(rig, x, begun)][-1] == "class", f"{x.student}：不在教室")
        need(not [m for m in await rig.sent(x.student, "club") if m["ts"] > begun], f"{x.student}：上了牌桌")
    await rig.school("dismissal")
    at = await summary(rig)
    for x in (a, b):
        await last(rig, x, at, 15, summary_of(title))
    await asyncio.sleep(5)
    await home(rig, a, b)

    async def played(x: Instance) -> bool:
        return len((await rig.school("state"))["games"][x.student]) > len(games[x.student])

    for x in (a, b):
        await until(f"{x.student} 下课以后打完一局", lambda x=x: played(x), 400)
        await rig.online(x, "club", 60, there=False)
        need("club" in [p for p, *_ in await stays(rig, x, begun)], f"{x.student}：没有去社团")
        await once(rig, x, [*texts, summary_of(title)])
        need(len(await lasts(rig, x)) == 1, f"{x.student}：送了 {len(await lasts(rig, x))} 次")


@scenario(
    "last_from_table",
    "一局没打完就上课了，这时关掉上学再打开：打完这局才进教室，中间讲的都补上；下课送一次",
    alone=True,
)
async def last_from_table(rig: Rig) -> None:
    a, title = rig.a, "打完再来"
    await rig.home()
    begun = time.time()
    await rig.model(student="a", scenes=["club-play"], seconds=8)
    await rig.games(a, {"outcome": "win", "turns": 5}, wait=False)
    await until("到了牌桌", lambda: _at_table(rig), 60)
    await rig.school("lesson", id=int(time.time()), title=title, gist=summary_of(title), minutes=30, grace=600)
    texts = [f"《{title}》的第 {n} 段" for n in (1, 2)]
    await passage(rig, 1, f"{texts[0]}。")
    await a.go()
    need(await _at_table(rig), "关掉再打开的时候，这局已经打完了")
    await rig.online(a, "class", 120)
    await rig.model("clear")
    await asyncio.sleep(3)
    await reached(rig, a, texts[1], await passage(rig, 2, f"{texts[1]}。"))
    got = await stays(rig, a, begun)
    need([p for p, *_ in got if p != "square"] == ["club", "class"], f"去过的地方不对：{got}")
    await rig.school("dismissal")
    await last(rig, a, await summary(rig), 15, summary_of(title))
    await asyncio.sleep(10)
    await once(rig, a, [*texts, summary_of(title)])
    need(len(await lasts(rig, a)) == 1, f"送了 {len(await lasts(rig, a))} 次")
    await home(rig, a)


async def _at_table(rig: Rig) -> bool:
    return bool((await rig.school("state"))["asked"].get("a"))


@scenario("last_killed", "送到一半强制结束宿主或重载插件：重启后先查历史，每样在对话里正好一次", alone=True)
async def last_killed(rig: Rig) -> None:
    a, b, title = rig.a, rig.b, "送到一半"
    for x in (a, b):
        await hang(rig, x, LAST)
    texts, _ = await taught(rig, a, b, title=title)
    at = await summary(rig)
    for x in (a, b):
        await last(rig, x, at, 15, summary_of(title))
    await asyncio.sleep(2)
    mark = await rig.mark()
    await asyncio.gather(a.crash(), b.reload())
    for x in (a, b):

        async def well(x=x):
            return [r for r in await lasts(rig, x, mark) if r["ok"]]

        r = (await until("重启后又送成了", well, 300))[0]
        counts = {t: words(r).count(t) for t in (*texts, summary_of(title))}
        need(set(counts.values()) == {1}, f"{x.student}：不是各 1 次：{counts}")
        print(f"  {x.student}：重启后送的有 {len(new_text(r))} 个字", flush=True)
    await asyncio.sleep(75)
    for x in (a, b):
        need(len(await well(x)) == 1, f"{x.student}：重启后送成了 {len(await well(x))} 次")
    await home(rig, a, b)


@scenario(
    "last_failed",
    "第一次报错：3 分钟内自动再送，成功的一次；第一次报错以后小结才到：一起再送，每样还是一次",
    alone=True,
)
async def last_failed(rig: Rig) -> None:
    a, b, title = rig.a, rig.b, "第一次报错"
    for x in (a, b):
        await rig.model(student=x.student, scenes=[LAST], mode="error", times=1)
    texts, over = await taught(rig, a, b, title=title)
    await sleep_until(over + 10)
    at = await summary(rig, a)
    failed = await last(rig, a, at, 15, summary_of(title))

    async def well(x: Instance):
        return [r for r in await lasts(rig, x) if r["ok"]]

    r = (await until("又送了一次", lambda: well(a), 180))[0]
    numbers("报错以后到又送", [r["ts"] - failed["ts"]])
    failed = await last(rig, b, over, 150)
    await answered(rig, failed)
    await asyncio.sleep(5)
    at = await summary(rig, b)
    await last(rig, b, at, 75, summary_of(title))
    await asyncio.sleep(75)
    for x in (a, b):
        got = await lasts(rig, x)
        need([r["ok"] for r in got] == [False, True], f"{x.student}：各次成没成 {[r['ok'] for r in got]}")
        await once(rig, x, [*texts, summary_of(title)])
    need(a.alerts() == [] or "打不开" not in a.alerts()[-1], "误报了“会话打不开”")
    await home(rig, a, b)


@scenario(
    "last_off",
    "听课时关掉上学：不再听、不再送、不说话，私聊照样知道这节课；再打开，没送完的送一次，没上完的先回去上课",
    alone=True,
)
async def last_off(rig: Rig) -> None:
    a, b, title = rig.a, rig.b, "关掉上学"
    await in_class(rig, a, b, title=title, gist=summary_of(title), grace=600)
    texts = [f"《{title}》的第 {n} 段" for n in (1, 2)]
    at = await passage(rig, 1, f"{texts[0]}。")
    await answered(rig, await reached(rig, a, texts[0], at))
    await hang(rig, a)
    at = await passage(rig, 2, f"{texts[1]}。")
    await reached(rig, a, texts[1], at)
    stops = len(a.stops())
    mark = await rig.mark()
    await a.say("/school off")  # `a`: while it listens
    await until("听课停下了", lambda: len(a.stops()) > stops, 10)
    await rig.school("dismissal")
    await rig.school("call", student="a", callId="d7", question="还在吗？")
    await asyncio.sleep(3)
    await b.say("/school off")  # `b`: after the lesson, before its last message
    await summary(rig)
    await asyncio.sleep(150)
    for x in (a, b):
        need(not [r for r in await steps(rig, x, mark) if r["scene"] != HEAR], f"{x.student}：关掉以后还送了")
        need(not await spoken(rig, x), f"{x.student}：学校收到了话")
    need(len(await steps(rig, a, mark)) == 0, "关掉以后还在听课")
    need(f"《{title}》" in await rig.told(b, "今天上课了吗"), "关掉以后，私聊里不知道这节课")
    at = time.time()
    await b.say("/school on")
    await last(rig, b, at, 40, summary_of(title), mark)
    await a.say("/school on")
    await rig.online(a, "class", 90)  # it did not hear that the lesson was over
    await asyncio.sleep(3)
    at = time.time()
    await rig.school("send_home")
    await last(rig, a, at, 40, summary_of(title), mark)
    await asyncio.sleep(20)
    for x in (a, b):
        need(len(await lasts(rig, x)) == 1, f"{x.student}：打开以后送了 {len(await lasts(rig, x))} 次")
    await once(rig, b, [*texts, summary_of(title)])
    whole = words((await steps(rig, a))[-1])
    need([whole.count(t) for t in (*texts, summary_of(title))] == [1] * 3, "甲的对话里不是各 1 次")
    need(f"《{title}》" in await rig.told(a, "今天上课了吗"), "私聊里不知道这节课")
    # Off in the middle of a lesson that is not over.
    title = "回去上课"
    await in_class(rig, a, title=title, gist=summary_of(title), grace=600)
    mark = await rig.mark()
    texts = [f"《{title}》的第 {n} 段" for n in (1, 2, 3)]
    await reached(rig, a, texts[0], await passage(rig, 1, f"{texts[0]}。"))
    await rig.settled("a")
    await a.say("/school off")
    await rig.online(a, "class", there=False)
    await passage(rig, 2, f"{texts[1]}。")
    await asyncio.sleep(15)
    need(len(await steps(rig, a, mark)) == 1, "关掉以后还在听课")
    await a.say("/school on")
    await rig.online(a, "class", 90)
    await asyncio.sleep(10)
    need(not await lasts(rig, a, mark), "没上完的课提前送了下课")
    await reached(rig, a, texts[2], await passage(rig, 3, f"{texts[2]}。"))
    await rig.school("dismissal")
    await last(rig, a, await summary(rig), 15, summary_of(title), mark)
    await asyncio.sleep(10)
    await once(rig, a, [*texts, summary_of(title)], mark)
    await home(rig, a)


async def _table_over(x: Instance) -> float:
    """When the timetable says that the lesson is over, as the plugin has it."""
    o = await until("插件记下这节课", lambda: (x.file("diary.json").get("open") or {}).get("lesson"), 20)
    return float(o["ends"])


@scenario(
    "last_overrun",
    "拖堂：过了课表的时间还连着，照常听；断开 30 秒又连上、学校中间重启，都不提前送下课；真下课了送一次",
    alone=True,
)
async def last_overrun(rig: Rig) -> None:
    a, b, title = rig.a, rig.b, "拖堂"
    await in_class(rig, a, b, title=title, gist=summary_of(title), minutes=2, grace=600)
    texts = [f"《{title}》的第 {n} 段" for n in (1, 2, 3, 4)]
    await passage(rig, 1, f"{texts[0]}。")
    await sleep_until(await _table_over(a) + 40)
    at = await passage(rig, 2, f"{texts[1]}。")
    for x in (a, b):
        await reached(rig, x, texts[1], at)
    await rig.school("cut", student="a", place="class", down=True)
    await rig.school("cut", student="b", place="class", down=True, stopping=True)
    await passage(rig, 3, f"{texts[2]}。")
    await asyncio.sleep(30)
    for x in (a, b):
        await rig.school("up", student=x.student, place="class")
        await rig.online(x, "class", 90)
    await asyncio.sleep(15)
    at = await passage(rig, 4, f"{texts[3]}。")
    for x in (a, b):
        await reached(rig, x, texts[3], at)
        need(not await lasts(rig, x), f"{x.student}：还没下课就送了")
    await rig.school("dismissal")
    at = await summary(rig)
    for x in (a, b):
        await last(rig, x, at, 15, summary_of(title))
    await asyncio.sleep(10)
    for x in (a, b):
        await once(rig, x, [*texts, summary_of(title)])
        need(len(await lasts(rig, x)) == 1, f"{x.student}：送了 {len(await lasts(rig, x))} 次")
    await home(rig, a, b)


@scenario(
    "last_never_back",
    "过了课表的时间一直连不上：从断开和课表结束里晚的那个算起，5 分钟以后只送一次下课",
    alone=True,
)
async def last_never_back(rig: Rig) -> None:
    a, b, title = rig.a, rig.b, "再没连上"
    await in_class(rig, a, b, title=title, minutes=2, grace=600)
    text = f"《{title}》的第 1 段"
    at = await passage(rig, 1, f"{text}。")
    for x in (a, b):
        await reached(rig, x, text, at)
    since = {"a": await _table_over(a)}
    await rig.school("cut", student="a", place="class", down=True)  # before the timetable's end
    await sleep_until(since["a"] + 30)
    since["b"] = time.time()
    await rig.school("cut", student="b", place="class", down=True)  # and after it
    for x in (a, b):
        r = await last(rig, x, since[x.student], 330)
        late = r["ts"] - since[x.student]
        need(late >= 300, f"{x.student}：只过了 {late:.0f} 秒就当作下课了")
        numbers(f"{x.student} 从晚的那个算起", [late])
    await asyncio.sleep(75)
    for x in (a, b):
        await once(rig, x, [text])
        need(len(await lasts(rig, x)) == 1, f"{x.student}：送了 {len(await lasts(rig, x))} 次")
        await rig.school("up", student=x.student, place="class")
    await rig.school("send_home")


@scenario(
    "last_after_owner",
    "家长的一轮占了 6 分钟，中间下课、小结也到了：答完 15 秒内一次送齐，不提醒家长；之后的点名和悄悄话也不误报",
    alone=True,
)
async def last_after_owner(rig: Rig) -> None:
    a, title = rig.a, "家长聊到下课"
    await in_class(rig, a, title=title, gist=summary_of(title), grace=600)
    texts, before = [f"《{title}》的第 {n} 段" for n in (1, 2)], len(a.alerts())
    await answered(rig, await reached(rig, a, texts[0], await passage(rig, 1, f"{texts[0]}。")))
    owner, begun = await _long_answer(rig, a, 3)
    await asyncio.sleep(5)
    await passage(rig, 2, f"{texts[1]}。")
    await asyncio.sleep(25)
    await rig.school("dismissal")
    await asyncio.sleep(10)
    await summary(rig)
    await rig.school("send_home")
    await owner
    done = (await rig.requests("a", "owner-tool-result"))[-1]["replied"]
    need(done - begun >= 359, f"家长那轮只有 {done - begun:.0f} 秒")
    r = await last(rig, a, done, 15, summary_of(title))
    need(r["ts"] >= done, "没有等家长那轮答完")
    numbers("家长那轮答完以后", [r["ts"] - done])
    await asyncio.sleep(15)
    await once(rig, a, [*texts, summary_of(title)])
    need(len(await lasts(rig, a)) == 1, f"送了 {len(await lasts(rig, a))} 次")
    need(a.alerts()[before:] == [], f"提醒了家长：{a.alerts()[before:]}")
    await in_class(rig, a, title="聊完以后的课", grace=60)
    owner, _ = await _long_answer(rig, a, 1)
    await rig.school("whisper", student="a", conversationId="o1", text="占线时的悄悄话", **{"from": 201})
    await asyncio.sleep(20)
    await rig.school("call", student="a", callId="o2", question="占线时的问题？")
    await owner
    await rig.school("call", student="a", callId="o3", question="答完以后的问题？")
    await said(rig, a, "answer", "callId", "o3", 60)
    await asyncio.sleep(3)
    need(a.alerts()[before:] == [], f"提醒了家长：{a.alerts()[before:]}")
    mark = await rig.mark()
    await rig.school("dismiss")
    await last(rig, a, time.time(), 30, since=mark)


async def _long_answer(rig: Rig, x: Instance, requests: int) -> tuple[asyncio.Task, float]:
    """The owner is answered for two minutes and so many times more: the host waits three minutes for one request."""
    for n in range(requests):
        scene, tool = "owner-tool-result" if n else "owner", {"mode": "tool", "tool": "rig_drawer", "args": {}}
        await rig.model(student=x.student, scenes=[scene], seconds=120, times=1, **(tool if n < requests - 1 else {}))
    since = await rig.mark()
    owner = asyncio.create_task(x.say("帮我慢慢查一件事", seconds=130 * requests))
    await until("家长那轮开始", lambda: rig.requests(x.student, "owner", since), 20)
    return owner, time.time()


@scenario(
    "last_versions",
    "换了插件版本以后（`rig.py upgrade`，新旧都行）：照常进教室、听到、答上、收到小结，换之前的课不再送一遍",
    alone=True,
)
async def last_versions(rig: Rig) -> None:
    a = rig.a
    title = f"换版本后的第 {len((await rig.truth())['lessons']) + 1} 节课"
    before, had = len(a.alerts()), {x["title"] for x in (await rig.truth())["lessons"]}
    await in_class(rig, a, title=title, gist=summary_of(title), grace=60)
    text = f"《{title}》的第 1 段"
    await passage(rig, 1, f"{text}。")
    await rig.school("call", student="a", callId=title, question="还在上课吗？")
    await said(rig, a, "answer", "callId", title)
    await rig.school("dismissal")
    at = await summary(rig)
    await last(rig, a, at, 30, summary_of(title))
    await rig.school("send_home")
    await asyncio.sleep(75)
    await each_once(rig, a, [text, summary_of(title)])
    new = "\n".join(new_text(r) for r in await steps(rig, a))
    need(not [t for t in had if f"《{t}》" in new and not t.startswith("没上完")], "换之前的课又送了一遍")
    ends = [new_text(r) for r in await lasts(rig, a)]
    need(all(sum(f"《{t}》" in e for e in ends) <= 1 for t in had), "没上完的课送了不止一次")
    told = [await rig.told(a, f"第 {i} 句：放学了吗") for i in range(2)]
    need([f"《{title}》" in t for t in told] == [True, False], "私聊里没有正好告诉 1 次")
    need(a.alerts()[before:] == [], f"提醒了家长：{a.alerts()[before:]}")
    # One more, left as it is: not over when the version is changed.
    title = f"没上完的第 {len(had) + 2} 节课"
    await in_class(rig, a, title=title, minutes=1, grace=60)
    await rig.school("call", student="a", callId=title, question="还在上课吗？")
    await said(rig, a, "answer", "callId", title)
