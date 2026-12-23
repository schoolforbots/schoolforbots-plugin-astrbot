"""Scenarios: nothing came back from the model though AstrBot calls the turn a good one (only thoughts, thoughts up to
the length limit), and turns that wrote nothing but used a tool. The first has not told the student anything, the
second has. And turns whose end the plugin hears late, or never: loaded again or killed meanwhile, chats not there."""

from __future__ import annotations

import asyncio
import json
import re
from datetime import datetime

import export
from kit import SCHOOL_TZ, Clock, Instance, Rig, need, new_text, until
from scenarios import in_school, scenario

TOOL = "owner-tool-result"  # the request after a tool was used, in every conversation
STEPS = 30  # the host's own limit of requests with tools in one turn


async def _tellings(rig: Rig, title: str, kind: str, since: str) -> list[tuple[bool, str | None]]:
    """In which turns a lesson was attached in this kind of conversation, whether that told it, and how the turn ended:
    by AstrBot's own turns and what reached the model, not by what the plugin wrote down."""
    ids = {f"lesson:{x['id']}" for x in (await rig.truth())["lessons"] if x["title"] == title}
    lines = await export.collect(rig.http)
    return [
        (x["told"], x["turnStatus"])
        for x in lines
        if x["type"] == "telling" and x["student"] == "a" and x["sessionKind"] == kind and x["ts"] >= since
        if x["id"] in ids
    ]


async def _over(rig: Rig, title: str) -> None:
    """A lesson the owner's chats have not heard of."""
    await Clock.move(61)
    await rig.told(rig.a, "先把前面的讲完")
    await rig.lesson(rig.a, title=title)
    await rig.school("dismiss")
    await in_school(rig, "a", "下课了")
    await rig.online(rig.a, "class", there=False)


GOOD, NOT_YET, BROKEN = (True, "completed"), (False, "completed"), (False, "failed")
NOTHING = {  # what the model does at first -> in which turns the lesson is told, and how AstrBot says they ended
    "只有思考过程": ([("think", ["owner"], 1)], [NOT_YET, GOOD]),
    "连着两轮只有思考过程": ([("think", ["owner"], 2)], [NOT_YET, NOT_YET, GOOD]),
    "想到长度上限": ([("length", ["owner"], 1)], [NOT_YET, GOOD]),
    "长度上限，什么都没有": ([("cut", ["owner"], 9)], [BROKEN, GOOD]),
    "用了工具，没写字": ([("tool", ["owner"], 1), ("think", [TOOL], 1)], [GOOD]),
    "用了工具，后面报错": ([("tool", ["owner"], 1), ("error", [TOOL], 1)], [BROKEN, GOOD]),
    "步数用完，没写字": ([("tool", ["owner", TOOL], STEPS), ("think", ["owner", TOOL], 1)], [GOOD]),
}


@scenario("nothing_said", "主会话：只有思考过程、想到长度上限不算告诉过，用了工具算；每条只留一条短记录")
async def nothing_said(rig: Rig) -> None:
    a = rig.a
    await rig.home()
    await a.say("/school square off")
    await rig.online(a, "square", there=False)
    run = len((await rig.truth())["lessons"])  # it can be played again: other lessons, other broadcasts
    for n, (what, (rules, expected)) in enumerate(NOTHING.items()):
        title, cast = f"没回应的课{run}之{n}", f"第{run}之{n}号广播"
        await _over(rig, title)
        await rig.school("cast", id=f"s{run}-{n}", title=cast, body="早点来。")
        await a.say("/school broadcasts")
        since = datetime.now(SCHOOL_TZ).isoformat()
        for mode, scenes, times in rules:
            await rig.model(student="a", scenes=scenes, mode=mode, times=times)
        first = await rig.mark()
        await a.say(f"{what}：第 0 句")
        if what == "长度上限，什么都没有":
            await rig.model("clear")  # however often the host asked again
        for i in range(1, 4):
            await a.say(f"{what}：第 {i} 句")
        got = await _tellings(rig, title, "main", since)
        need(got == expected, f"{what}：各轮算不算告诉过 {got}，应当是 {expected}")
        requests = [r for r in await rig.requests("a", since=first) if r["scene"].startswith("owner")]
        with_cast = {new_text(r).split("\n")[0] for r in requests if cast in new_text(r)}
        need(len(with_cast) == len(expected), f"{what}：广播附了 {len(with_cast)} 轮，应当是 {len(expected)}")
        last = requests[-1]
        kept = [m["text"] for m in last["messages"][:-1] if f"《{title}》" in m["text"]]
        need(len(kept) == 1 and kept[0].count(f"《{title}》") == 1, f"{what}：私聊记录里有 {len(kept)} 条")
        need("不是你的家长说的话" in kept[0] and f"《{title}》" not in new_text(last), f"{what}：留下的不是短记录")
    await a.say("/school square on")


async def _next_try(rig: Rig, scene: str, seconds: float, since: int, title: str = "") -> list[dict]:
    """The plugin tries again to send something back (the summary of this lesson), this much later."""
    await Clock.move(seconds)

    async def tried():
        return [r for r in await rig.requests("a", scene, since) if title in new_text(r)]

    return await until("又送了一次", tried, 60)


async def _settled(rig: Rig, since: int) -> None:
    """Nothing asked since then is still being answered. Otherwise the clock would jump in the middle of a turn: it
    runs out of time, and rightly goes out again."""

    async def quiet():
        seen = await rig.requests("a", since=since)
        await asyncio.sleep(1)
        now = await rig.requests("a", since=since)
        return now and len(now) == len(seen) and all(r["replied"] for r in now)

    await until("这一轮答完", quiet)


async def _never_answered(rig: Rig, title: str) -> None:
    """A lesson whose summary never got an answer: it goes along with a later step at school."""
    a = rig.a
    await Clock.move(61)
    await rig.model(student="a", scenes=["class-summary"], contains=title, mode="think", times=4)
    mark = await rig.mark()
    await rig.lesson(a, title=title)
    await rig.school("dismiss")
    await in_school(rig, "a", "下课了")
    await rig.online(a, "class", there=False)
    for seconds in (0, 61, 301, 901):
        await _next_try(rig, "class-summary", seconds, mark, title)
        mark = await rig.mark()
    await asyncio.sleep(1)
    await Clock.move(61)


@scenario("nothing_said_school", "学校里：小结、牌局结果、附上的经历没有回应就再说；带着代出说明的一步用了工具，算说过")
async def nothing_said_school(rig: Rig) -> None:
    a = rig.a
    await rig.home()
    await a.say("/school square off")
    await rig.online(a, "square", there=False)
    since = datetime.now(SCHOOL_TZ).isoformat()

    # A summary: sent again after a minute, then not any more. With a tool used it has been told.
    for title, rules, n in (
        ("小结没回应的课", [("think", ["class-summary"], 1)], 2),
        ("小结用了工具的课", [("tool", ["class-summary"], 1), ("think", [TOOL], 1)], 1),
    ):
        await Clock.move(61)
        for mode, scenes, times in rules:
            await rig.model(student="a", scenes=scenes, contains=title, mode=mode, times=times)
        mark = await rig.mark()
        await rig.lesson(a, title=title)
        await rig.school("dismiss")
        await in_school(rig, "a", "下课了")
        await rig.online(a, "class", there=False)
        for _ in range(3):
            await _settled(rig, mark)
            await Clock.move(400)
            await asyncio.sleep(4)
        got = len([r for r in await rig.requests("a", "class-summary", mark) if title in new_text(r)])
        need(got == n, f"{title}：小结送了 {got} 次，应当是 {n} 次")

    title = "小结一直没回应的课"
    await _never_answered(rig, title)
    await rig.lesson(a, title="后面的课")
    await rig.model(student="a", scenes=["class"], mode="think", times=1)
    mark = await rig.mark()
    for i in range(3):
        await rig.school("call", student="a", callId=f"ns{i}", question=f"没回应的第 {i} 问？")
        await in_school(rig, "a", f"没回应的第 {i} 问？")
        await asyncio.sleep(1)
    with_it = [f"《{title}》" in new_text(r) for r in await rig.requests("a", "class", mark)]
    need(with_it == [True, True, False], f"附上的经历，各步带没带着：{with_it}")
    steps = await rig.requests("a", "class", mark)
    need("没有回答" in new_text(steps[1]), "只有思考过程的那一步，没有写“没有回答”")
    await rig.school("dismiss")
    await rig.online(a, "class", there=False)
    got = await _tellings(rig, title, "school", since)
    need(got[-2:] == [NOT_YET, GOOD], f"{title}：各轮算不算告诉过 {got}")

    # A game's result, and a move made for the student in a step it answered with a tool and no words.
    await rig.model("clear")
    await rig.model(student="a", scenes=["club-bid"], mode="error", times=1)
    await rig.model(student="a", scenes=["club-play"], mode="tool", times=1)
    await rig.model(student="a", scenes=[TOOL], mode="think", times=1)
    await rig.model(student="a", scenes=["club-over"], mode="think", times=1)
    mark = await rig.mark()
    await rig.games(a, {"outcome": "win", "turns": 3})
    await _settled(rig, mark)
    await _next_try(rig, "club-over", 61, await rig.mark())
    await _settled(rig, mark)
    await Clock.move(400)
    await asyncio.sleep(4)
    steps = [new_text(r) for r in await rig.requests("a", since=mark) if r["scene"] in ("club-play", "club-over")]
    made = [re.findall(r"由插件代出：([^\n]*)", s) for s in steps]
    need([len(m) for m in made[:3]] == [1, 1, 0] and made[0] == ["叫 0 分（不叫）"] != made[1], f"代出的牌：{made}")
    need(len([s for s in steps if "这一局打完了" in s]) == 2, "牌局结果应当送两次：第一次没有回应")
    await a.say("/school square on")


@scenario("nothing_said_restart", "宿主答完、插件还没记下就强制结束：重启后查历史，同样分得清没有回应和用了工具")
async def nothing_said_restart(rig: Rig) -> None:
    a = rig.a
    await rig.home()
    await a.say("/school square off")
    await rig.online(a, "square", there=False)
    for n, (what, (rules, _)) in enumerate(NOTHING.items()):
        if what in ("连着两轮只有思考过程", "长度上限，什么都没有"):
            continue
        title = f"重启前的课{n}"
        await _over(rig, title)
        for mode, scenes, times in rules:
            await rig.model(student="a", scenes=scenes, mode=mode, times=times)
        await a.say(f"{what}：第 0 句")
        await _forget_the_end(a)
        told = [f"《{title}》" in await rig.told(a, f"{what}：重启后第 {i} 句") for i in range(2)]
        again = what in ("只有思考过程", "想到长度上限", "用了工具，后面报错")
        need(told == [again, False], f"{what}：重启后各句带没带着 {told}")
    await a.say("/school square on")


async def _forget_the_end(a: Instance) -> None:
    """The plugin's file as it was while the last turn of the chat was under way, and the host killed."""
    rows = a.sql(
        "select c.conversation_id, e.event_id from conversation_events e join conversations_v3 c"
        " on c.id = e.conversation_ref where e.type = 'turn.started' and c.title is not '机器人校园'"
        " order by e.created_at, e.seq"
    )
    conv, turn = rows[-1]
    book = a.file("diary.json")
    lesson = max((i for i in book["items"] if i["kind"] == "lesson"), key=lambda i: i["end"])
    book["told"].setdefault(conv, {})[lesson["id"]] = {"s": "claimed", "turn": turn, "at": lesson["end"]}
    lesson["first_told"] = None
    a.write("diary.json", json.dumps(book, ensure_ascii=False))
    await a.crash()


@scenario("reload_unanswered", "没答完就重载插件：主会话、附在课上的经历、课后小结，都只告诉一次；没有回应的照样再说")
async def reload_unanswered(rig: Rig) -> None:
    a = rig.a
    await rig.home()
    await a.say("/school square off")
    await rig.online(a, "square", there=False)
    # The owner's chat: AstrBot finishes the turn, with the plugin loaded again or while it is not there.
    for what, rules, expected in (
        ("答了", [("hang", ["owner"], 8)], [GOOD]),
        ("只有思考过程", [("think", ["owner"], 8)], [NOT_YET, GOOD]),
        ("用了工具", [("tool", ["owner"], 0), ("think", [TOOL], 8)], [GOOD]),
    ):
        title = f"重载时的课：{what}"
        await _over(rig, title)
        since = datetime.now(SCHOOL_TZ).isoformat()
        for mode, scenes, seconds in rules:
            await rig.model(student="a", scenes=scenes, mode=mode, seconds=seconds, times=1)
        mark = await rig.mark()
        scene = rules[-1][1][0]
        asking = asyncio.create_task(a.say(f"{what}：重载前"))
        await until("模型在想", lambda scene=scene, mark=mark: rig.requests("a", scene, mark))
        await a.reload()
        need(not asking.done(), "重载得太晚，那一轮已经答完")
        await asking
        for i in range(3):
            await a.say(f"{what}：重载后第 {i} 句")
        got = await _tellings(rig, title, "main", since)
        need(got == expected, f"主会话，{what}：各轮算不算告诉过 {got}，应当是 {expected}")

    # A step in class with an experience attached.
    title = "附在课上的课"
    await _never_answered(rig, title)
    since = datetime.now(SCHOOL_TZ).isoformat()
    await rig.lesson(a, title="重载时在上的课")
    await rig.model(student="a", scenes=["class"], mode="hang", seconds=600, times=1)
    mark = await rig.mark()
    await rig.school("call", student="a", callId="ru", question="重载前的问题？")
    await until("模型在想", lambda: rig.requests("a", "class", mark))
    await a.reload()
    await rig.online(a, "class")
    for i in range(3):
        await rig.school("call", student="a", callId=f"ru{i}", question=f"重载后的第 {i} 问？")
        await in_school(rig, "a", f"重载后的第 {i} 问？")
        await asyncio.sleep(1)
    await rig.school("dismiss")
    await rig.online(a, "class", there=False)
    got = await _tellings(rig, title, "school", since)
    need(got[-1:] == [GOOD] and [t for t, _ in got].count(True) == 1, f"附在课上的经历，各轮：{got}")

    # The summary itself.
    title = "小结送到一半的课"
    await Clock.move(61)
    since = datetime.now(SCHOOL_TZ).isoformat()
    await rig.model(student="a", scenes=["class-summary"], contains=title, mode="hang", seconds=600, times=1)
    mark = await rig.mark()
    await rig.lesson(a, title=title)
    await rig.school("dismiss")
    await _next_try(rig, "class-summary", 0, mark, title)
    await a.reload()
    for _ in range(3):
        await Clock.move(400)
        await asyncio.sleep(4)
    got = [r["ok"] for r in await rig.requests("a", "class-summary", mark) if title in new_text(r)]
    need(got[-1:] == [True] and got.count(True) == 1, f"小结各次：{got}")
    await a.say("/school square on")


@scenario("slow_host", "宿主重启后聊天平台很久才好，又有小结没送回：不误报“会话打不开”，好了就送回，照常去上课")
async def slow_host(rig: Rig) -> None:
    a = rig.a
    await rig.home()
    await a.say("/school square off")
    await rig.online(a, "square", there=False)
    await Clock.move(61)
    title = "重启前没送回小结的课"
    await rig.model(student="a", scenes=["class-summary"], contains=title, mode="error", times=1)
    mark = await rig.mark()
    await rig.lesson(a, title=title)
    await rig.school("dismiss")
    await _next_try(rig, "class-summary", 0, mark, title)
    await rig.online(a, "class", there=False)
    before, mark = len(a.alerts()), await rig.mark()
    a.switch(loading="25")
    await a.crash()
    a.switch(loading="0")
    await Clock.move(61)  # the summary is due, the chats are there 25 seconds after the start
    await _next_try(rig, "class-summary", 0, mark, title)
    await asyncio.sleep(3)  # a message to the owner waits two seconds
    need(a.alerts()[before:] == [], f"误报了：{a.alerts()[before:]}")
    await rig.lesson(a, title="重启后的课")
    await rig.school("call", student="a", callId="sh", question="重启后的问题？")
    await in_school(rig, "a", "重启后的问题？")
    await rig.school("dismiss")
    await rig.online(a, "class", there=False)
    await a.say("/school square on")
