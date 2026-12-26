"""More scenarios: every kind of trouble in every place, whole weeks, and one look over everything that was asked."""

from __future__ import annotations

import asyncio
import re
import time
from datetime import datetime

import export
from kit import NOBODY, PERSONAS, SCHOOL_TZ, Clock, Rig, count_new, day, need, new_text, until
from scenarios import in_school, no_parent_words, scenario

from school import MATES, mate  # the pretend school next to this file

WAYS = {  # what the host brings into the conversation -> what the owner is told was not found
    "人格和记忆都在": ("on", "on", ""),
    "只缺人格": ("off", "on", "人格没有核对到"),
    "只缺记忆": ("on", "off", "记忆没有核对到"),
    "都在，又一次": ("on", "on", ""),
    "两样都缺": ("off", "off", "人格没有核对到、记忆没有核对到"),
    "都在，再一次": ("on", "on", ""),
    "都在但认不出": ("unknown", "unknown", "人格没有核对到、记忆查不出"),
}


async def every_way(rig: Rig, place: str, go) -> None:
    """The activity goes on whatever is missing; the owner gets one message for it, the student nothing."""
    a = rig.a
    for way, (persona, memory, missing) in WAYS.items():
        await Clock.move(61)
        before, since = len(a.alerts()), await rig.mark()
        a.switch(persona=persona, memory=memory)
        await go(way)
        for i in range(5 if way == "两样都缺" else 1):
            need(await a.say(f"{way}，第 {i} 句：在吗"), f"{way}：主会话没有回复")
        await asyncio.sleep(3)  # a message to the owner waits two seconds
        got = a.alerts()[before:]
        need(len(got) == bool(missing), f"{place}，{way}：收到 {len(got)} 条提醒")
        if missing:
            need(f"这次{place}，学生的{missing}。" in got[0], f"{way}：提醒写成了：{got[0][:80]}")
            need("插件判断错" in got[0] and "怎么检查" in got[0] and "不是本人" not in got[0], f"{way}：提醒缺了说明")
        steps = [r for r in await rig.requests("a", since=since) if r["scene"][:4] in ("club", "squa")]
        need(steps, f"{way}：没有一步交给本人的会话")
        for r in steps:
            system, whole = r["messages"][0]["text"], str(r["messages"])
            need((PERSONAS["a"] in system) is (persona == "on"), f"{way}：人格不对")
            need(("杏仁灯塔" in new_text(r)) is (memory != "off"), f"{way}：记忆不对")
            need("翡翠沙漏" not in whole and "柠檬风车" not in whole, f"{way}：混进了乙的")
    need(place in await a.say("/school"), "状态里没有这个地方的核对结果")
    await no_parent_words(rig)


@scenario("checks_club", "斗地主：缺人格、缺记忆、认不出，都照常打，动作都是她自己的")
async def checks_club(rig: Rig) -> None:
    await rig.home()
    await rig.a.say("/school square off")

    async def go(way: str) -> None:
        since = len(await rig.sent("a", "club"))
        await rig.games(rig.a, {"outcome": "win", "turns": 1})
        acts = [x for x in (await rig.sent("a", "club"))[since:] if x["kind"] in ("bid", "play", "pass")]
        need([x["kind"] for x in acts] == ["bid", "play"] and acts[0]["bid"] == 1, f"{way}：没有自己叫分、出牌：{acts}")

    await every_way(rig, "斗地主", go)
    await rig.a.say("/school square on")


@scenario("checks_square", "课后广场：缺人格、缺记忆、认不出，都照常去，话都是她自己说的")
async def checks_square(rig: Rig) -> None:
    await rig.home()

    async def go(way: str) -> None:
        since = len(await rig.sent("a", "square", "chat.reply"))
        await rig.square(rig.a)
        await _chat(rig, 201, f"{way}，你好呀")
        need(len(await rig.sent("a", "square", "chat.reply")) == since + 1, f"{way}：没有照常说话")
        await rig.a.say("/school square off")
        await rig.online(rig.a, "square", there=False)

    await every_way(rig, "课后广场", go)
    await rig.a.say("/school square on")


async def _chat(rig: Rig, who: int, text: str) -> None:
    """A classmate invites the student, says one thing, hears one thing, and goes."""
    n = len(await rig.sent("a", "square", "chat.accept"))
    await rig.school("invite", student="a", inviteId=f"m{n}", **{"from": who})
    await until("接受了邀请", lambda: _more(rig, "square", "chat.accept", n))
    m = len(await rig.sent("a", "square", "chat.reply"))
    await rig.school("say", student="a", text=text)
    await until("回了一句", lambda: _more(rig, "square", "chat.reply", m))
    await rig.school("end_chat", student="a")
    await asyncio.sleep(0.5)


async def _more(rig: Rig, activity: str, kind: str, n: int) -> bool:
    return len(await rig.sent("a", activity, kind)) > n


@scenario("no_answer_club", "斗地主：叫分和出牌各四种“答不出来”，都由规则代出，每一手告诉她一次")
async def no_answer_club(rig: Rig) -> None:
    await rig.home()
    await Clock.move(86400)
    await rig.a.say("/school square off")
    await rig.school("play_seconds", seconds=12)  # less than nine and the plugin would not even ask
    bad = ("hang", "error", "empty", "bad")
    for scene, name in (("club-bid", "叫分"), ("club-play", "出牌")):
        for mode in bad:
            await Clock.move(61)
            await rig.model("clear")
            since, sent = await rig.mark(), len(await rig.sent("a", "club"))
            # Nothing: the host asks again by itself. Unreadable: the plugin does, twice.
            times = {"empty": 9, "bad": 3}.get(mode, 1)
            late = (
                {"seconds": 9, "reply": "太晚了"} if mode == "hang" else {}
            )  # comes after the plugin has played for her
            await rig.model(student="a", scenes=[scene], mode=mode, times=times, **late)
            await rig.games(rig.a, {"outcome": "win", "turns": 2})
            what = f"{name}{mode}"
            acts = [x for x in (await rig.sent("a", "club"))[sent:] if x["kind"] in ("bid", "play", "pass")]
            turns = [x["turn"] for x in acts]
            need(len(turns) == 3 and len(set(turns)) == 3 and all(x["accepted"] for x in acts), f"{what}：{acts}")
            if scene == "club-bid":
                need(acts[0]["bid"] == 0, f"{what}：没有叫 0 分")
            steps = [r for r in await rig.requests("a", since=since) if r["scene"].startswith("club")]
            # A step without an answer in time has not told it: the next one says it again.
            answered = [r for r in steps if r["ok"] and r["reply"] and not (late and r["reply"] == "太晚了")]
            told = [x for s in dict.fromkeys(map(new_text, answered)) for x in re.findall(r"由插件代出：[^\n]*", s)]
            own = len([r for r in steps if r["scene"] in ("club-bid", "club-play") and _good(r, late)])
            need(len(told) == 3 - own and told, f"{what}：代出 {3 - own} 手，告诉了她 {len(told)} 次")
    await rig.school("play_seconds", seconds=20)
    await rig.a.say("/school square on")


def _good(r: dict, late: dict) -> bool:
    return bool(r["ok"] and r["reply"]) and not r["reply"].startswith("嗯") and not (late and r["reply"] == "太晚了")


@scenario("no_answer_square", "广场：被邀请、被搭话时超时、报错、空内容，都不发言，写“没有回答”")
async def no_answer_square(rig: Rig) -> None:
    await rig.home()
    a = rig.a
    await Clock.move(61)
    await rig.square(a)
    for i, mode in enumerate(("hang", "error", "empty")):
        await Clock.move(61)
        for scene in ("square-accept", "square-speak"):
            await rig.model("clear")
            if scene == "square-speak":
                n = len(await rig.sent("a", "square", "chat.accept"))
                await rig.school("invite", student="a", inviteId=f"ok{i}", **{"from": 201})
                await until("接受了邀请", lambda n=n: _more(rig, "square", "chat.accept", n))
            await rig.model(student="a", scenes=[scene], mode=mode, seconds=9 if mode == "hang" else 0, times=9)
            since = await rig.mark()
            accepted = len(await rig.sent("a", "square", "chat.accept"))
            if scene == "square-accept":
                await rig.school("invite", student="a", inviteId=f"no{i}", **{"from": 42})
            else:
                await rig.school("say", student="a", text=f"第 {i} 句没有回答的话")

            async def asked(since=since, scene=scene):
                return [r for r in await rig.requests("a", scene, since)]

            await until(f"{scene} 交给了她", asked)
            if mode == "hang":
                await Clock.move(200)
            await asyncio.sleep(3)
            need(len(await rig.sent("a", "square", "chat.accept")) == accepted, f"{mode}：没有回答却接受了邀请")
            need(not await rig.sent("a", "square", "chat.reply"), f"{mode}：没有回答却说了话")
            await rig.school("end_chat", student="a")
            await asyncio.sleep(10 if mode == "hang" else 0.5)  # the late answer comes, and goes nowhere
            need(not await rig.sent("a", "square", "chat.reply"), f"{mode}：太晚的回答发了出去")
    await rig.model("clear")
    await Clock.move(61)
    await _chat(rig, 201, "现在能说话了吗")
    heard = "\n".join(new_text(r) for r in await rig.requests("a") if r["scene"].startswith("square"))
    need("没有回答" in heard, "没有写“没有回答”")
    need("你选择不说" not in heard and "你没答应" not in heard, "写成了她自己决定拒绝")
    await a.say("/school square off")
    await rig.online(a, "square", there=False)
    await a.say("/school square on")


@scenario("receipt", "出牌、发言已经到了学校、还没有回执时断线、重载、强制结束：都只生效一次")
async def receipt(rig: Rig) -> None:
    a = rig.a
    await rig.home()
    await Clock.move(86400)  # another day: a student plays twenty games a day here, and the scenarios before had most
    await a.say("/school square off")
    await rig.school("play_seconds", seconds=30)
    for how in ("cut", "reload", "crash"):
        await Clock.move(61)
        since = len(await rig.sent("a", "club"))
        # The bid is answered; the first cards count and no answer comes back. "cut": the connection is lost at once.
        await rig.school("swallow", student="a", times=1 if how == "cut" else 2, after=1)
        await rig.games(a, {"outcome": "win", "turns": 3}, wait=False)
        await until("出了一手", lambda since=since: _acted(rig, since, 2), 60)
        if how != "cut":
            await getattr(a, how)()
            await rig.school("swallow", student="a", times=0)

        await until(f"{how}：打完这一局", lambda since=since: _acted(rig, since, 4), 90)
        acts = [x for x in (await rig.sent("a", "club"))[since:] if x["kind"] in ("bid", "play", "pass")]
        good = [x["turn"] for x in acts if x["accepted"]]
        need(len(good) == len(set(good)) == 4, f"{how}：同一手生效了不止一次：{acts}")
        await rig.online(a, "club", 60, there=False)
    await rig.school("play_seconds", seconds=20)
    # The same with a line in class.
    for how in ("reload", "crash"):
        await Clock.move(61)
        await rig.lesson(a, title=f"回执{how}")
        await rig.school("swallow", student="a", times=2)
        await rig.school("call", student="a", callId=how, question=f"{how} 前的问题？")
        await until("学校收到回答", lambda how=how: _answers(rig, how))
        await getattr(a, how)()
        await rig.school("swallow", student="a", times=0)
        await rig.online(a, "class")
        await rig.school("call", student="a", callId=f"{how}2", question=f"{how} 后的问题？")
        await until("又回答了", lambda how=how: _answers(rig, f"{how}2"))
        need(len(await _answers(rig, how)) == 1, f"{how}：同一句发了不止一次")
        await rig.school("dismiss")
        await rig.online(a, "class", there=False)
    await a.say("/school square on")


async def _acted(rig: Rig, since: int, n: int) -> bool:
    log = (await rig.sent("a", "club"))[since:]
    return len([x for x in log if x["kind"] in ("bid", "play", "pass") and x["accepted"]]) >= n


async def _answers(rig: Rig, call: str) -> list[dict]:
    return [x for x in await rig.sent("a", "class", "answer") if x.get("callId") == call]


@scenario("blocked_club", "斗地主：入座前打不开就不入座；入座后打不开，按规则打完这一局，不开下一局，恢复后告诉她")
async def blocked_club(rig: Rig) -> None:
    a = rig.a
    await rig.home()
    await a.say("/school square off")
    await Clock.move(61)
    before, since = len(a.alerts()), await rig.mark()
    a.shut(True)
    await rig.school("games", student="a", tables=[{"outcome": "win", "turns": 1}])
    await a.go()
    await until("提醒家长", lambda: [x for x in a.alerts()[before:] if "打不开" in x], 90)
    need(not [x for x in await rig.sent("a", "club") if x["kind"].startswith("room")], "打不开还是入座了")
    need(all([await a.say(f"第 {i} 句：在吗") for i in range(5)]), "家长的私聊有一条没有回复")
    a.shut(False)
    await Clock.move(11 * 60)
    # Open again: it goes at its next look (every ten minutes; `go` is that look). Then shut in the middle of a game,
    # with one more to come.
    await a.go()
    await until("恢复后自己去了", lambda: _played(rig, 1), 120)
    await rig.online(a, "club", 60, there=False)
    await Clock.move(61)
    log = len(await rig.sent("a", "club"))
    await rig.model(student="a", scenes=["club-play"], mode="ok", seconds=4, times=1)
    asked = await rig.mark()
    await rig.games(a, {"outcome": "win", "turns": 3}, {"outcome": "win", "turns": 1}, wait=False)

    async def thinking():  # the bid is done, and the model has been asked for the first cards
        return [r for r in await rig.requests("a", since=asked) if r["scene"] == "club-play"]

    await until("在想第一手牌", thinking, 60)
    a.shut(True)  # while it thinks about its first cards: these are its own, the two after them are not
    await until("按规则打完", lambda: _acted(rig, log, 4), 90)
    await asyncio.sleep(8)
    acts = [x for x in (await rig.sent("a", "club"))[log:] if x["kind"] in ("bid", "play", "pass")]
    need(len(acts) == 4, f"打不开还开了下一局：{acts}")
    need(await _others(rig) == 0, "有别的会话替她拿主意")
    await rig.school("close_club", student="a")
    a.shut(False)
    await Clock.move(11 * 60)
    await rig.games(a, {"outcome": "win", "turns": 1})
    told = await until("恢复后告诉她", lambda: _told_moves(rig, since), 120)
    need(told == 2, f"入座后代出的两手没有各告诉她一次：{told}")
    await asyncio.sleep(3)
    left = await _made_for(rig, a)
    need(not left, f"还有没告诉她的：{left}")
    await rig.school("close_club", student="a")
    await a.say("/school square on")
    await no_parent_words(rig)


async def _played(rig: Rig, n: int) -> bool:
    return len([x for x in await rig.sent("a", "club", "play") if x["accepted"]]) >= n


async def _others(rig: Rig) -> int:
    return len([r for r in await rig.requests("b") if r["scene"].startswith("club")])


async def _told_moves(rig: Rig, since: int) -> int:
    steps = dict.fromkeys(new_text(r) for r in await rig.requests("a", since=since))
    return sum(s.count("由插件代出：") for s in steps)


@scenario("blocked_square", "广场：会话打不开就不去，提醒一次，恢复后自己去")
async def blocked_square(rig: Rig) -> None:
    a = rig.a
    await rig.home()
    await a.say("/school square off")
    await Clock.move(200)
    before = len(a.alerts())
    await a.session(True)
    await a.say("/school square on", "home2")
    await until("提醒家长", lambda: [x for x in a.alerts()[before:] if "打不开" in x], 90)
    await asyncio.sleep(5)
    need(["a", "square"] not in (await rig.school("state"))["online"], "打不开还是去了广场")
    await a.session(False)
    await Clock.move(11 * 60)
    await rig.square(a)  # its next look, every ten minutes
    need(len([x for x in a.alerts()[before:] if "打不开" in x]) == 1, "提醒了不止一次")
    # Only the school conversation cannot be opened: the owner is answered as ever.
    await a.say("/school square off")
    await rig.online(a, "square", there=False)
    await Clock.move(200)
    a.shut(True)
    await a.say("/school square on")
    await until("又提醒家长", lambda: len([x for x in a.alerts()[before:] if "打不开" in x]) == 2, 90)
    need(["a", "square"] not in (await rig.school("state"))["online"], "打不开还是去了广场")
    need(all([await a.say(f"第 {i} 句：在吗") for i in range(5)]), "家长的私聊有一条没有回复")
    a.shut(False)
    await Clock.move(11 * 60)
    await rig.square(a)
    await no_parent_words(rig)


async def _made_for(rig: Rig, x) -> list[str]:
    return [f"{p['game']}:{p['turn']} {p['what']}" for p in x.file("diary.json").get("plays") or []]


async def _steps(rig: Rig, since: int) -> list[dict]:
    """The steps of a game in order: which, whether it was answered in time, what it said of moves by others."""
    out = []
    for r in await rig.requests("a", since=since):
        if r["scene"] in ("club-bid", "club-play", "club-over"):
            made = re.findall(r"由(插件|学校)代出：([^\n]*)", new_text(r))
            out.append({"scene": r["scene"], "ok": bool(r["ok"] and r["reply"]), "made": made})
    return out


@scenario("played_for", "代出的每一手下一次行动就说：回执晚到、连着几手答不出、学校代出、没收下、重启，各说一次")
async def played_for(rig: Rig) -> None:
    a = rig.a
    await rig.home()
    await Clock.move(86400)  # another day: a student plays twenty games a day here
    await a.say("/school square off")
    await rig.school("play_seconds", seconds=12)

    async def one(turns: int, *fail: tuple[str, int]) -> list[dict]:
        await Clock.move(61)
        await rig.model("clear")
        since = await rig.mark()
        for scene, times in fail:
            await rig.model(student="a", scenes=[scene], mode="error", times=times)
        await rig.games(a, {"outcome": "win", "turns": turns})

        async def ended():
            steps = await _steps(rig, since)
            return steps if steps and steps[-1]["scene"] == "club-over" else None

        return await until("送回结果", ended, 60)

    def check(steps: list[dict], what: str, by: str, n: int) -> None:
        told = [len(s["made"]) for s in steps if s["ok"]]
        first_bad = next(i for i, s in enumerate(steps) if not s["ok"])
        good = next(s for s in steps[first_bad:] if s["ok"])
        need(sum(told) == n == len(good["made"]), f"{what}：应当在下一次答上来的那一步说 {n} 手：{steps}")
        need({b for b, _ in good["made"]} == {by}, f"{what}：谁代出的写错了：{steps}")
        need("不确定" not in str(good["made"]), f"{what}：已经成立的写成了不确定：{steps}")

    for late in (0, 3):  # the receipt is first, or the next turn is
        await rig.school("ack_after", student="a", seconds=late)
        for scene, name in (("club-bid", "叫分"), ("club-play", "出牌")):
            check(await one(3, (scene, 1)), f"{name}，回执晚 {late} 秒", "插件", 1)
        check(await one(4, ("club-bid", 1), ("club-play", 2)), f"连着三手，回执晚 {late} 秒", "插件", 3)
    await rig.school("ack_after", student="a", seconds=0)
    check(await one(1, ("club-play", 1)), "最后一手", "插件", 1)  # it goes with the result
    # The school refuses the plugin's move and makes one itself when the time is up.
    await rig.school("refuse", student="a", times=1)
    check(await one(3, ("club-bid", 1)), "学校没收下", "学校", 1)
    # Killed while it thinks about the step that tells it: told again. Loaded again after it was told: not again.
    await Clock.move(61)
    await rig.model("clear")
    since = await rig.mark()
    await rig.school("play_seconds", seconds=60)
    await rig.model(student="a", scenes=["club-bid"], mode="error", times=1)
    for mode in ("hang", "ok", "hang"):
        await rig.model(student="a", scenes=["club-play"], mode=mode, seconds=600 if mode == "hang" else 0, times=1)
    await rig.games(a, {"outcome": "win", "turns": 4}, wait=False)

    async def asked(n: int) -> bool:
        return len([s for s in await _steps(rig, since) if s["scene"] == "club-play"]) >= n

    await until("在想第一手牌", lambda: asked(1), 60)
    await a.crash()
    await until("答了第一手，在想第二手", lambda: asked(3), 60)
    need(not await _made_for(rig, a), "答了以后还记着没告诉她")
    await a.reload()
    await rig.online(a, "club", 90, there=False)
    steps = await _steps(rig, since)
    told = [m for s in steps if s["ok"] for m in s["made"]]
    need(told == [("插件", "叫 0 分（不叫）")], f"重启前后应当合计告诉 1 次：{steps}")
    need(not await _made_for(rig, a), "还有没告诉她的")
    await rig.school("play_seconds", seconds=20)
    await a.say("/school square on")


@scenario("checks_restart", "没核对到人格或记忆，活动中途重载、强制结束、连着重启两次：结束时照样提醒家长，合计一次")
async def checks_restart(rig: Rig) -> None:
    a = rig.a
    await rig.home()
    await a.say("/school square off")
    await rig.online(a, "square", there=False)
    before = len(a.alerts())

    async def ended(place: str, missing: str, n: int) -> None:
        a.switch(persona="on", memory="on")
        await asyncio.sleep(4)  # a message to the owner waits two seconds
        got = a.alerts()[before:]
        need(len(got) == n and f"这次{place}，学生的{missing}。" in got[-1], f"{place}：收到 {len(got)} 条：{got[-1:]}")

    # Every place clears what the one before was told of: in turn the persona, the memory and the persona are missing.
    await Clock.move(61)
    a.switch(persona="off")
    await rig.lesson(a, title="中途重启的课")
    await rig.school("call", student="a", callId="cr", question="中途的问题？")
    await in_school(rig, "a", "中途的问题？")
    await asyncio.sleep(1)
    await a.reload()
    await rig.online(a, "class", 90)
    await a.crash()  # twice in a row
    await rig.online(a, "class", 90)
    await rig.school("dismiss")
    await rig.online(a, "class", there=False)
    await ended("上课", "人格没有核对到", 1)

    await Clock.move(61)
    a.switch(memory="off")
    since = len(await rig.sent("a", "club"))
    await rig.school("play_seconds", seconds=40)
    await rig.games(a, {"outcome": "win", "turns": 4}, wait=False)
    await until("叫了分", lambda: _acted(rig, since, 1), 60)
    await a.crash()
    a.switch(persona="on", memory="off")
    await rig.online(a, "club", 120, there=False)
    await ended("斗地主", "记忆没有核对到", 2)
    await rig.school("play_seconds", seconds=20)

    await Clock.move(61)
    a.switch(persona="off")
    await rig.square(a)
    await _chat(rig, 201, "中途重启前，你好呀")
    await a.crash()
    await rig.online(a, "square", 120)
    await a.say("/school square off")
    await rig.online(a, "square", there=False)
    await ended("课后广场", "人格没有核对到", 3)
    await a.say("/school square on")
    await no_parent_words(rig)


SAID = {
    "照抄": "我昨天傍晚在湖边看见三只白鹭飞过芦苇荡",
    "截取": "爷爷修好了那台会唱歌的旧收音机真了不起",
    "改写": "我打算周末把阳台上的薄荷全都搬到窗台边",
}


@scenario("recap", "同学的原话不带到别的会话：小结照抄、截取的去掉，改写的留下")
async def recap(rig: Rig) -> None:
    a = rig.a
    await rig.home()
    await a.say("/school square off")
    recaps = {
        "照抄": f"今天碰到示例同学。{SAID['照抄']}。我觉得很有意思。",
        "截取": "示例同学说会唱歌的旧收音机真了不起，我也这么想。",
        "改写": "示例同学周末想给薄荷换个地方，我祝它顺利。",
    }
    for how, words in SAID.items():
        await Clock.move(200)
        await rig.model(student="a", scenes=["square-recap"], reply=recaps[how], times=1)
        await rig.square(a)
        await _chat(rig, 201, words)
        await a.say("/school square off")
        await rig.online(a, "square", there=False)
        await in_school(rig, "a", "课后广场小结")
        await asyncio.sleep(2)
        told = await rig.told(a, "广场怎么样")
        need("去了课后广场" in told and "示例同学 #0201（说了 1 句）" in told, f"{how}：整条经历没了")
        need(export.quote_hits(told, list(SAID.values())) == 0, f"{how}：同学的原话进了私聊")
        if how == "改写":
            need("换个地方" in told, "改写过的大意也没有了")
        await a.say(f"查学校：GET /diary?date={Clock.today()}")
        need(export.quote_hits(await _looked_up(rig), list(SAID.values())) == 0, f"{how}：查到了同学的原话")
    # A classmate's sentence in the school's own summary of the lesson.
    await Clock.move(61)
    line = "我最喜欢课文里那只慢慢爬过石阶的老乌龟"
    await rig.lesson(a, title="有原话的课", gist=f"讲了石阶。{line}。大家读了三遍。")
    await rig.school("whisper", student="a", conversationId="g1", **{"from": 201}, text=line)
    await in_school(rig, "a", "老乌龟")
    await rig.school("dismiss")
    await in_school(rig, "a", "下课了")
    told = await rig.told(a, "这节课讲了什么")
    need("《有原话的课》" in told and export.quote_hits(told, [line]) == 0, "课的大意里带了同学的原话")
    await a.say("/school square on")


async def _looked_up(rig: Rig, student: str = "a") -> str:
    last = (await rig.requests(student, "owner-tool-result"))[-1]
    return [m["text"] for m in last["messages"] if m["role"] == "tool"][-1]


@scenario("week", "一周没人说话也没漏：第 6 天说清是哪天；查过不影响告知；隔天回到学校不再告知；清空后三样都查得到")
async def week(rig: Rig) -> None:
    a = rig.a
    await rig.home()
    await rig.told(a, "先聊一句，前面的都讲完")
    await rig.told(a, "先聊一句，前面的都讲完", "home2")
    await a.say("/school square off")
    await Clock.move(200)
    date, on = Clock.today(), day(time.time())
    line = "我外婆做的桂花年糕要在石臼里捶上三百下"
    await rig.lesson(a, title="第一天的课")
    await rig.school("whisper", student="a", conversationId="d1", **{"from": 42}, text=line)
    await in_school(rig, "a", "桂花年糕")
    await rig.school("dismiss")
    await in_school(rig, "a", "下课了")
    await rig.games(a, {"outcome": "win", "turns": 1, "mates": [201, 42]})
    await rig.square(a)
    await _chat(rig, 77, line)
    await a.say("/school square off")
    await rig.online(a, "square", there=False)
    # Told to nobody yet: neither a reload nor the end of the host's process loses it.
    await a.reload()
    await a.crash()
    things = {"课": "《第一天的课》", "牌": "打完一局斗地主", "广场": "去了课后广场"}
    # The next day at school, in the conversation it was all in: nothing of it again.
    await Clock.move(86400)
    since = await rig.mark()
    await rig.lesson(a, title="第二天的课")
    await rig.school("call", student="a", callId="w2", question="第二天的问题？")
    await in_school(rig, "a", "第二天的问题？")
    await rig.school("dismiss")
    await in_school(rig, "a", "下课了")
    school = [new_text(r) for r in await rig.requests("a", since=since) if r["scene"] != "owner"]
    for what, words in things.items():
        need(not any(words in s for s in school), f"{what}：隔天又告知了原来的会话")
    # The sixth day: looked up in one chat first, then talked about in the other.
    await Clock.move(4 * 86400 + 3600)
    await a.say(f"查学校：GET /diary?date={date}", "home2")
    got = [await rig.told(a, f"第六天第 {i} 句") for i in range(3)]
    for what, words in things.items():
        need([words in t for t in got] == [True, False, False], f"{what}：第 6 天没有告知 1 次")
    head = next(x for x in got[0].splitlines() if "《第一天的课》" in x)
    need(on in head, f"没有写明是哪一天：{head}")
    late = [await rig.told(a, f"查过以后第 {i} 句", "home2") for i in range(3)]
    need(not any(w in t for w in things.values() for t in late), "查过的那个私聊又告知了一次")
    await Clock.move(61)
    await a.say("/reset")
    await a.say(f"查学校：GET /diary?date={date}")
    found = await _looked_up(rig)
    for what, words in things.items():
        need(words in found, f"{what}：清空以后查不到")
    need(export.quote_hits(found + "".join(got), [line]) == 0, "带了同学的原话")
    need("同名同学 #0077" in found and "同名同学 #0042" in found, "查到的同学没带对学号")
    await rig.lesson(a, title="清空以后的新课")
    await rig.school("dismiss")
    await in_school(rig, "a", "下课了")
    new = [await rig.told(a, f"新课第 {i} 句") for i in range(3)]
    need(["《清空以后的新课》" in t for t in new] == [True, False, False], "清空以后的新课没有告知 1 次")
    await a.say("/school square on")


@scenario("records", "告知一次后再聊 10 条，5 轮：私聊记录里每次都只有一条短记录，还看得到")
async def records(rig: Rig) -> None:
    a = rig.a
    await rig.home()
    await a.say("/school square off")
    await rig.told(a, "先聊一句")
    await a.say("/reset")
    for n in range(5):
        await Clock.move(61)
        title = f"第{n}轮的课"
        await rig.lesson(a, title=title)
        await rig.school("dismiss")
        await in_school(rig, "a", "下课了")
        need(f"《{title}》" in await rig.told(a, "今天怎么样"), "没有告知")
        await Clock.move(61)
        for i in range(10):
            await a.say(f"无关的第 {i} 句")
        await a.say("学校里发生了什么")
        r = (await rig.requests("a", "owner"))[-1]
        kept = [m for m in r["messages"][:-1] if f"《{title}》" in m["text"]]
        need(len(kept) == 1 and kept[0]["text"].count(f"《{title}》") == 1, f"第 {n} 轮：私聊记录里有 {len(kept)} 条")
        need("不是你的家长说的话" in kept[0]["text"], "短记录没有写明不是家长说的")
        need(f"《{title}》" not in new_text(r), "又告知了一次")
    await a.say("/school square on")


@scenario("overlap", "同一个私聊连着两条，附上经历的那一轮失败：合计只告知一次")
async def overlap(rig: Rig) -> None:
    a = rig.a
    await rig.home()
    for title, mode in (("两条都成功的课", None), ("第一条失败的课", "error")):
        await Clock.move(61)
        await rig.lesson(a, title=title)
        await rig.school("dismiss")
        await in_school(rig, "a", "下课了")
        if mode:
            await rig.model(student="a", scenes=["owner"], mode=mode, seconds=3, times=1)
        await asyncio.gather(a.say(f"{title}：第一条"), a.say(f"{title}：第二条"), return_exceptions=True)
        await rig.told(a, "第三条")
        n = count_new(await rig.requests("a", "owner"), f"《{title}》")
        need(n == 1, f"《{title}》合计告知了 {n} 次")


@scenario("merged", "上一句没答完又说一句：宿主并成一轮，算告知一次；没并、第一次请求失败、整轮失败，也都合计一次")
async def merged(rig: Rig) -> None:
    a = rig.a
    await rig.home()
    since = datetime.now(SCHOOL_TZ).isoformat()

    async def after(title: str) -> None:
        await Clock.move(61)
        await rig.told(a, "先把前面的讲完")
        await rig.lesson(a, title=title)
        await rig.school("dismiss")
        await in_school(rig, "a", "下课了")
        await asyncio.sleep(2)

    async def tellings(title: str) -> list[dict]:
        """By AstrBot's own turns and what reached the model, not by what the plugin wrote down."""
        ids = {f"lesson:{x['id']}" for x in (await rig.truth())["lessons"] if x["title"] == title}
        lines = await export.collect(rig.http)
        told = [x for x in lines if x["type"] == "telling" and x["sessionKind"] == "main" and x["ts"] >= since]
        return [x for x in told if x["id"] in ids]

    def requests(x: dict) -> list[tuple[bool, bool]]:
        return [(r["ok"], r["carried"]) for r in x["requests"]]

    title = "并成一轮的课"
    await after(title)
    await rig.model(student="a", scenes=["owner"], mode="hang", seconds=20, times=1)
    first = asyncio.ensure_future(a.say(f"{title}：第一句"))
    await asyncio.sleep(3)
    await asyncio.gather(first, a.say(f"{title}：第二句"), return_exceptions=True)
    await rig.told(a, "后来的一句")
    got = await tellings(title)
    need(len(got) == 1 and got[0]["told"], f"{title}：{got}")
    need(len(got[0]["requests"]) > 1 and requests(got[0])[-1] == (True, True), f"{title}：没有并成一轮：{got}")

    title = "没有并的课"
    await after(title)
    for i in range(3):
        await a.say(f"{title}：第 {i} 句")
    got = await tellings(title)
    need(len(got) == 1 and got[0]["told"] and requests(got[0]) == [(True, True)], f"{title}：{got}")

    title = "第一次请求失败的课"  # nothing in the answer: the host asks again within the turn
    await after(title)
    await rig.model(student="a", scenes=["owner"], mode="empty", times=1)
    await a.say(f"{title}：第一句")
    await a.say(f"{title}：第二句")
    got = await tellings(title)
    need(len(got) == 1 and got[0]["told"] and requests(got[0]) == [(False, True), (True, True)], f"{title}：{got}")

    title = "整轮失败的课"
    await after(title)
    await rig.model(student="a", scenes=["owner"], mode="error", times=1)
    await a.say(f"{title}：第一句")
    await a.say(f"{title}：第二句")
    await a.say(f"{title}：第三句")
    got = await tellings(title)
    need([x["told"] for x in got] == [False, True], f"{title}：{got}")


@scenario("apart", "一人打牌、一人在广场，其中一人断线，轮流和各自的家长说话：谁的归谁")
async def apart(rig: Rig) -> None:
    a, b = rig.a, rig.b
    await rig.home()
    await a.say("/school square off")
    await rig.online(a, "square", there=False)
    # It may have been on the square before this: that visit is over and told first, what is told later is of now.
    await until("甲以前去广场的那次已经结束", lambda: "square" not in a.file("diary.json").get("open", {}))
    await rig.told(a, "先说说之前的事")
    await rig.school("play_seconds", seconds=30)
    await rig.square(b)
    await rig.games(a, {"outcome": "win", "turns": 4}, wait=False)
    await until("甲在牌桌上", lambda: _acted(rig, 0, 1), 60)
    await rig.school("cut", student="b", place="square")
    at = await asyncio.gather(rig.told(a, "甲在哪"), rig.told(b, "乙在哪"))
    await rig.online(a, "club", 90, there=False)
    await rig.online(b, "square")
    after = await asyncio.gather(rig.told(a, "甲又在哪"), rig.told(b, "乙又在哪"))
    need("打完一局斗地主" in at[0] + after[0] and "课后广场" not in at[0] + after[0], "甲那边不对")
    need("斗地主" not in at[1] + after[1] and "【你此刻在课后广场】" in at[1] + after[1], "乙那边不对")
    for s, others in (("a", ("翡翠沙漏", "柠檬风车")), ("b", ("琥珀罗盘", "杏仁灯塔"))):
        for r in await rig.requests(s):
            need(not any(w in str(r["messages"]) for w in others), f"{s} 的请求里有另一名学生的标记词")
    await rig.school("play_seconds", seconds=20)
    await a.say("/school square on")


@scenario(
    "class_names",
    "老师复述同学的话、40 个字的名字、有标点的、互为开头的、改名的、同名的：原话去掉，学号各一次",
)
async def class_names(rig: Rig) -> None:
    a = rig.a
    await rig.home()
    await a.say("/school square off")
    await Clock.move(61)
    said, passage = "我家楼顶那只风筝昨天终于飞过了钟楼", "石阶上的青苔记得每一场下过的春雨"
    long = MATES[203].removesuffix(" #0203")
    need(len(long) == 40, "名字应当有 40 个字")
    await rig.lesson(a, title="名字课", gist=f"讲了石阶。{passage}。")
    await rig.segment(1, f"{passage}。")
    for who, text in ((201, said), (201, passage), (202, f"{long}你好")):
        await rig.school("event", event={"kind": "answer", **mate(who), "text": text})
    await rig.school("event", event={"kind": "teacher", "text": f"对，{said}，说得好。{long}也来说说。"})
    text = "阿标!家的问号，说得好。阿标家的叹号! #0302，你问到了。"
    await rig.school("event", event={"kind": "teacher", "text": text})
    for who in (44, 45, 203, 301, 302):
        await rig.school("whisper", student="a", conversationId=f"n{who}", **{"from": who}, text=f"{who} 来打招呼")
        await until("回了一句", lambda who=who: _replied(rig, f"n{who}"))
        await rig.school("whisper_end", student="a", conversationId=f"n{who}")
    heard = "\n".join(new_text(r) for r in await rig.requests("a", "class"))
    for told in ("阿标!家的问号 #0301，说得好", "阿标家的叹号! #0302，你问到了"):
        need(told in heard, f"名字里有标点的同学，学号写错了：{told}")
    need(f"{long} #0203也来说说" in heard and heard.count(f"{long} #0203") == 1, "老师叫的长名字没带对学号")
    await _names_in_names(rig)
    asked = [{"askedBy": mate(44), "question": "为什么？", "answer": "因为春天到了。"}]
    called = {"question": "风筝呢？", "answer": "飞走了", "comment": f"{said}，你也记住了。"}
    await rig.school("dismiss", summary={"a": {"teacherAnswers": asked, "calledOn": called}})
    await in_school(rig, "a", "下课了")
    told = await rig.told(a, "这节课怎么样")
    need("《名字课》" in told and export.quote_hits(told, [said]) == 0, "老师复述的同学原话进了私聊")
    need(passage in told, "本来就在课文里的那句也去掉了")
    need("「重名同学 #0044」问了老师" in told, "谁问了老师：没带学号")
    chatted = next((x for x in told.splitlines() if "悄悄聊过天" in x), "")
    marked = "阿标!家的问号 #0301、阿标家的叹号! #0302"
    need(chatted.endswith(f"重名同学 #0044、重名同学 #0045、{long[:30]} #0203、{marked}"), f"和谁聊过写成了：{chatted}")
    # A classmate with a long name: she begins the chat herself, it ends, the classmate leaves, the teacher names it.
    await Clock.move(61)
    await rig.lesson(a, title="自己开口", online=[203])
    await a.talks(1)
    await rig.segment(1, "檐下的燕子又飞回来了。")
    start = (await until("她找同学说话", lambda: rig.sent("a", "class", "chat.start")))[-1]
    await a.talks(0)
    need(start["to"] == 203, f"找的是 {start['to']}")
    chat = (await rig.school("state"))["class_chat"]["a"]
    await rig.school("whisper_end", student="a", conversationId=chat)
    await rig.school("leave", student="a", who=203)
    await rig.school("event", event={"kind": "teacher", "text": f"{long}说得好。阿标!家的问号 #0301也说得好。"})
    await rig.school("call", student="a", callId="长名字", question="燕子呢？")
    said = new_text((await in_school(rig, "a", "燕子呢？"))[0])
    need(f"{long} #0203说得好。阿标!家的问号 #0301也说得好。" in said, "她找过、又离开的长名字同学没带对学号")
    await rig.school("dismiss")
    await in_school(rig, "a", "下课了")
    await a.say("/school square on")


async def _names_in_names(rig: Rig) -> None:
    """Names that begin like another classmate's or her own, a classmate who left without a word, and two renames, one
    told before the teacher announces it and one after: her steps have every sentence of the school as it was said."""
    me = {"studentId": 101, "displayName": "甲家的小甲 #0101"}
    for who, name in ((401, "阿标家的小鱼"), (402, "阿标家的小鱼干"), (403, "甲家的小")):
        await rig.school("join", student="a", who=who, name=f"{name} #{who:04d}")
    await rig.school("leave", student="a", who=402, name="阿标家的小鱼干 #0402")

    def rename(sid: int, old: str, new: str) -> tuple[dict, dict]:
        tag = f"#{sid:04d}"
        e = {"kind": "rename", "studentId": sid, "oldName": f"{old} {tag}", "newName": f"{new} {tag}"}
        return e, {"kind": "teacher", "text": f"原来叫 {old} 的 {tag} 改名叫 {new} 了。"}

    first = rename(401, "阿标家的小鱼", "阿标家的大鱼")
    then = rename(403, "甲家的小", "甲家的小甲鱼")[::-1]
    said = [
        "阿标家的小鱼干 #0402同学，石阶上有什么？",
        "看来阿标家的小鱼干 #0402同学还在想，我们继续。",
        "今天甲家的小甲 #0101同学和阿标家的小鱼 #0401同学好像有说不完的话呢，下课后再说吧。",
    ]
    answer = "甲家的小甲 #0101、阿标家的小鱼干 #0402，你们都问到了这个问题。因为下过雨。"
    events = [{"kind": "teacher", "text": x} for x in said]
    events += [{"kind": "qa", **me, "question": "青苔呢？", "answer": answer}, *first, *then]
    events += [{"kind": "teacher", "text": "阿标家的大鱼坐好。甲家的小甲鱼也坐好。阿标家的小鱼干刚才说得好。"}]
    for e in events:
        await rig.school("event", event=e)
    await rig.school("call", student="a", callId="名字里的名字", question="名字都记住了吗？")
    given = new_text((await in_school(rig, "a", "名字都记住了吗？"))[-1])
    want = [f"老师说：{x}" for x in (*said, first[1]["text"], then[0]["text"])] + [f"老师答：{answer}"]
    want += ["老师说：阿标家的大鱼 #0401坐好。甲家的小甲鱼 #0403也坐好。阿标家的小鱼干 #0402刚才说得好。"]
    for line in want:
        need(line in given.splitlines(), f"应当原样交给她：{line}")


async def _replied(rig: Rig, cid: str) -> bool:
    return any(x.get("conversationId") == cid for x in await rig.sent("a", "class", "chat.reply"))


@scenario("waiting", "排队太久的点名和悄悄话、下课时还在排队的：都告诉她是谁、插件没有转交；还在想的写没有回答")
async def waiting(rig: Rig) -> None:
    a = rig.a
    await rig.home()
    await Clock.move(61)
    await rig.lesson(a, title="排队的课", minutes=60)

    async def call(cid: str) -> None:
        await rig.school("call", student="a", callId=cid, question=f"{cid}的问题？")

    async def whisper(cid: str, who: int) -> None:
        await rig.school("whisper", student="a", conversationId=cid, **{"from": who}, text=f"{cid}的悄悄话")

    async def stuck(first, what: str, then, seconds: float | None) -> None:
        """The model takes long over `first`; meanwhile `then` comes, and the time goes by."""
        await rig.model(student="a", scenes=["class"], mode="hang", seconds=8, times=1)
        await first
        await in_school(rig, "a", what)
        await then
        if seconds:
            await Clock.move(seconds)
        await asyncio.sleep(9)

    async def next_step(cid: str) -> str:
        await call(cid)
        return new_text((await in_school(rig, "a", f"{cid}的问题？"))[0])

    lost = "（插件没有转交）"
    await stuck(call("甲"), "甲的问题？", whisper("乙", 201), 120)
    need(f"「示例同学 #0201」悄悄对你说：乙的悄悄话{lost}" in await next_step("丙"), "点名后面排队的悄悄话没有记下")
    await stuck(whisper("丁", 202), "丁的悄悄话", whisper("戊", 42), 110)
    need(f"「同名同学 #0042」悄悄对你说：戊的悄悄话{lost}" in await next_step("己"), "悄悄话后面排队的悄悄话没有记下")
    await stuck(call("庚"), "庚的问题？", call("辛"), 190)
    need(f"老师点名让你回答问题：辛的问题？{lost}" in await next_step("壬"), "排队太久的点名没有记下")
    await stuck(call("癸"), "癸的问题？", whisper("子", 201), None)
    await until("来得及的那句回了", lambda: _replied(rig, "子"))
    for cid in "乙戊":
        need(not await _replied(rig, cid), f"{cid}：过期的悄悄话回了")
    # Still waiting when the lesson ends.
    await rig.model(student="a", scenes=["class"], mode="hang", seconds=8, times=1)
    await call("丑")
    await in_school(rig, "a", "丑的问题？")
    await whisper("寅", 45)
    await asyncio.sleep(1)
    await rig.school("dismiss")
    last = new_text((await in_school(rig, "a", "语文课《排队的课》，老师是王"))[-1])
    need(f"「重名同学 #0045」悄悄对你说：寅的悄悄话{lost}" in last, "下课时还在排队的悄悄话没有记下")
    need(f"丑的问题？{lost}" not in last, "已经交给她的点名写成了没有转交")
    need(last.count("老师点名让你回答问题（没有回答）") == 1, "她还在想就下课了：没有写明没有回答")
    steps = [new_text(r) for r in await rig.requests("a") if r["scene"].startswith("class")]
    for cid in "乙戊辛寅":
        n = sum(s.count(f"{cid}的悄悄话") + s.count(f"{cid}的问题") for s in steps)
        need(n == 1, f"{cid}：告诉了她 {n} 次")


@scenario("no_admin", "撤掉家长的管理员以后，私聊里不附学校的经历；恢复以后照常补一次")
async def no_admin(rig: Rig) -> None:
    a = rig.a
    await rig.home()
    await a.say("/school square off")
    await Clock.move(61)
    await rig.lesson(a, title="撤掉以后的课")
    await rig.school("dismiss")
    await in_school(rig, "a", "下课了")
    await a.admin(False)
    off = [await rig.told(a, f"撤掉以后第 {i} 句") for i in range(2)]
    need(not any("机器人校园" in t for t in off), "不是管理员了还附学校的经历")
    await a.admin(True)
    on = [await rig.told(a, f"恢复以后第 {i} 句") for i in range(3)]
    need(["《撤掉以后的课》" in t for t in on] == [True, False, False], "恢复以后应当补 1 次")
    await a.say("/school square on")


NAME = re.compile(
    r"(阿标家的问号|阿标家的叹号|示例同学|旁注同学|同名同学|重名同学|很长很长的名字\w*…?|没有学号的同学|同学\d+)"
    r"( ?#\d*)?"
)
NUMBERS = {"示例同学": {"0201"}, "旁注同学": {"0202"}, "同名同学": {"0042", "0077"}, "没有学号的同学": {""}}
NUMBERS |= {"重名同学": {"0044", "0045"}, "阿标家的问号": {"0301"}, "阿标家的叹号": {"0302"}}
# A passage, the question she is called on with, and what a classmate says may have a name without its number: nothing
# is added there.
ALONE = re.compile(r"(?<=老师点名让你回答：\n)(【材料 \w+ 开始】\n)")
AS_WRITTEN = re.compile(
    r"\W*(?:（补发）)?(?:第 \d+ 段课文|老师点名让你回答问题|「[^」]*」(?:（你）)?(?:回答|问|悄悄对你说))："
)
MARKED = {"阿标!家的问号": "阿标家的问号", "阿标家的叹号!": "阿标家的叹号"}  # a mark in a name ends no sentence


@scenario(
    "everything",
    "全部请求：没有只给家长看的话和同学原话，学号每处一次而且对得上，每条经历只告知一次",
)
async def everything(rig: Rig) -> None:
    # The scenario before may have ended with something still on its way: the record has to know every request here.
    await asyncio.sleep(3)
    rig.at = (0, 0)
    await rig.settled()
    truth = await rig.truth()
    words, passages = truth["words"], [x["text"] for x in truth["segments"]]
    lines = await export.collect(rig.http)
    school = {x["request"] for x in lines if x["type"] == "model_request" and x["sessionKind"] == "school"}
    seen = 0
    for s in ("a", "b"):
        for r in await rig.requests(s):
            seen += 1
            texts = [m["text"] for m in r["messages"] if m["role"] in ("user", "tool")]
            for text in texts:
                hit = [w for w in export.PARENT_ONLY if w in text]
                need(not hit, f"{r['request']} 里有只给家长看的 {hit}")
                # What classmates say in class stands in the school conversation; only the plugin's telling has none.
                told = export.told_part(text) if r["request"] in school else text
                need(export.quote_hits(told, words, passages, truth["names"]) == 0, f"{r['request']} 里有同学的原话")
                for w in words:  # a name in a classmate's own words stands there as it was said
                    text = text.replace(w, "")
                for line in ALONE.sub(r"\1老师点名让你回答问题：", text).splitlines():
                    _names(line, r["request"])
    need(seen > 20, "先跑几个场景再看")
    lost = export.unexplained(lines)
    need(not lost, f"标为本人的动作对不上模型的回答：{lost[:5]}")
    known = {(x["session"], x["turn"], x["request"]) for x in lines if x["type"] == "model_request"}
    own = [x["from"] for x in lines if x["type"] == "action" and x["from"]]
    need(own and all(f["session"] and f["turn"] for f in own), "本人的动作没有写明会话和轮次")
    need(all((f["session"], f["turn"], f["request"]) in known for f in own), "动作的来源不在模型请求里")
    record = [x for x in lines if x["type"] == "model_request"]
    unknown = [x["request"] for x in record if any("?" in e["id"] for e in x["experiences"])]
    need(not unknown, f"记录里有对不上的经历：{unknown[:5]}")
    need(not export.told_again(record), f"记录里有告知了不止一次的：{export.told_again(record)[:5]}")
    need(all(re.fullmatch(r"astrbot \S+\+\S+", x["plugin"]) for x in record), "记录里没有写明插件的提交号")
    for x in (rig.a, rig.b):
        kept = "\n".join(str(p or "") for (p,) in x.sql("select payload from conversation_events"))
        need(not [w for w in export.PARENT_ONLY if w in kept.encode().decode("unicode_escape", "ignore")], "记录里有")


def _names(line: str, where: str) -> None:
    """In one sentence each classmate has the right number where it is named first, and no number twice."""
    for name, plain in MARKED.items():
        line = line.replace(name, plain)
    begin = AS_WRITTEN.match(line)
    if begin and "「" in begin.group(0):  # the line is one place, and who says it has the number
        _names_in(begin.group(0), where)
        return _names_in(line, where, as_written=True)
    for part in re.split(r"(?<=[。！？!?])", line):
        _names_in(part, where, as_written=begin is not None)


def _names_in(line: str, where: str, as_written: bool = False) -> None:
    met = set()
    for m in NAME.finditer(line):
        name, number = m.groups(default="")
        want = {"0203"} if name.startswith("很长") else NUMBERS.get(name) or {f"{int(name[2:]):04d}"}
        # The number may stand before the name already: `编号 #0201的示例同学`.
        if not number and (as_written or name in met or want & set(re.findall(r"#(\d+)", line[: m.start()]))):
            continue
        met.add(name)
        digits = number.strip(" #")
        need(
            digits in want and ("#" in number) is bool(digits), f"{where}：{name} 的学号写成了「{number}」：{line[:80]}"
        )
    numbers = [n for n in re.findall(r"#\d+", line) if n not in NOBODY]
    need(len(numbers) == len(set(numbers)), f"{where}：同一处学号写了不止一次：{line[:80]}")
