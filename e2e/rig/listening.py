"""Scenarios of a student who listens in class: it hears the lesson as it goes on, without speaking up. In real time:
nothing here moves the clock, except to come back after the school conversation could not be opened."""

from __future__ import annotations

import asyncio
import re
import time

from kit import NOBODY, PERSONAS, Clock, Instance, Rig, need, new_text, until
from scenarios import scenario

HEAR, CALLED = "class-listen", "class"
STUCK = "一句迟到的话"


def words(r: dict) -> str:
    """Everything in a request: what is new, and what the conversation has already."""
    return "\n".join(m["text"] for m in r["messages"])


async def steps(rig: Rig, x: Instance, since: int = 0) -> list[dict]:
    """The student's steps in class, as the model got them."""
    return [r for r in await rig.requests(x.student, since=since) if r["scene"].startswith("class")]


async def asked(rig: Rig, x: Instance, since: int = 0) -> list[dict]:
    """The same without the last message of a lesson: the one before may still come."""
    return [r for r in await steps(rig, x, since) if r["scene"] in (HEAR, CALLED)]


async def passage(rig: Rig, n: int, text: str) -> float:
    """When the school sent it."""
    at = time.time()
    await rig.segment(n, text)
    return at


async def answers(rig: Rig, name: str, count: int = 3) -> float:
    """The teacher answers so many classmates within two seconds; when the last one was sent."""
    for i in range(count):
        if i:
            await asyncio.sleep(1.6 / (count - 1))
        at = time.time()
        who = {"studentId": 201, "displayName": "示例同学 #0201", "question": f"{name}第 {i + 1} 问"}
        await rig.school("event", event={"kind": "qa", "askers": [who], "answer": f"{name}第 {i + 1} 答"})
    return at


def three(name: str) -> list[str]:
    return [f"{name}第 {i} 答" for i in (1, 2, 3)]


async def reached(
    rig: Rig, x: Instance, what: str, at: float, seconds: float = 10, *, scene: str = HEAR, since: int = 0
) -> dict:
    """The first request of this kind that newly has `what`, not later than so many seconds after `at`."""

    async def look():
        return [r for r in await steps(rig, x, since) if r["scene"] == scene and what in new_text(r)]

    r = (await until(f"{x.student} 在 {scene} 里得到「{what}」", look, max(1.0, at + seconds - time.time()) + 3))[0]
    need(r["ts"] - at <= seconds, f"「{what}」过了 {r['ts'] - at:.1f} 秒才送到")
    return r


async def answered(rig: Rig, r: dict) -> float:
    async def look():
        return [x for x in await rig.requests(r["student"]) if x["request"] == r["request"] and x["replied"]]

    return (await until("模型答完", look, 90))[0]["replied"]


async def each_once(rig: Rig, x: Instance, texts: list[str], since: int = 0) -> None:
    """Newly given in one request, and once in the whole conversation as the last request has it."""
    got = await steps(rig, x, since)
    for t in texts:
        n = sum(t in new_text(r) for r in got)
        need(n == 1, f"{x.student}：「{t}」新附了 {n} 次")
        need(words(got[-1]).count(t) == 1, f"{x.student}：最后一次请求里「{t}」有 {words(got[-1]).count(t)} 次")


async def heard(rig: Rig, x: Instance, since: int = 0) -> int:
    return len([r for r in await steps(rig, x, since) if r["scene"] == HEAR])


async def in_class(rig: Rig, *who: Instance, title: str, **more) -> None:
    """In a lesson, and nothing left over from before that could come in between."""
    await rig.home()
    await rig.lesson(*who, title=title, **more)
    await asyncio.sleep(1)


async def leave(rig: Rig, *who: Instance) -> None:
    """The lesson is over, and its summary is not left for the next one."""
    await rig.model("clear")
    mark = await rig.mark()
    await rig.school("dismiss")
    for x in who:
        await rig.online(x, "class", there=False)
        await until("课后小结送到", lambda x=x: _summed(rig, x, mark))


async def said(rig: Rig, x: Instance, kind: str, key: str, value: str, seconds: float = 40) -> list[dict]:
    async def look():
        return [m for m in await rig.sent(x.student, "class", kind) if m.get(key) == value and m["accepted"]]

    return await until(f"学校收到 {x.student} 的 {kind}", look, seconds)


async def spoken(rig: Rig, x: Instance) -> list[dict]:
    """Everything it said in class (it also says that it comes in)."""
    return [m for m in await rig.sent(x.student, "class") if m["kind"] != "enter"]


async def hang(rig: Rig, x: Instance, scene: str = HEAR, seconds: float = 600) -> None:
    await rig.model(student=x.student, scenes=[scene], mode="hang", seconds=seconds, reply=STUCK, times=1)


def numbers(title: str, values: list[float]) -> None:
    print(f"  {title}：{len(values)} 次，最长 {max(values):.1f} 秒，各次 {[round(v, 1) for v in values]}", flush=True)


# ---------- what the host has to stand


@scenario(
    "listen_killed",
    "课上的请求到了模型、还没返回，就强制结束宿主：重启后第一次成功的请求里，那段文字正好 1 次",
    alone=True,
)
async def listen_killed(rig: Rig) -> None:
    both = (rig.a, rig.b)
    await in_class(rig, *both, title="强制结束")
    counts = []
    for n, (scene, history) in enumerate([(HEAR, ""), (CALLED, ""), (HEAR, "touched"), (CALLED, "touched")], 1):
        text, after = f"结束前的第 {n} 段（{rig.lesson_id}）。", f"结束后的第 {n} 段（{rig.lesson_id}）。"
        for x in both:
            x.switch(history=history)
            await hang(rig, x, scene)
        mark = await rig.mark()
        at = await passage(rig, 2 * n - 1, text)
        if scene == CALLED:
            for x in both:
                await rig.school("call", student=x.student, callId=f"x{n}", question=f"第 {n} 问？")
        got = await asyncio.gather(*(reached(rig, x, text, at, 20, scene=scene, since=mark) for x in both))
        need(not any(r["replied"] for r in got), "请求已经返回了，没有测到")
        mark = await rig.mark()
        await asyncio.gather(*(x.crash() for x in both))
        await asyncio.gather(*(rig.online(x, "class") for x in both))
        at = await passage(rig, 2 * n, after)
        for x in both:
            r = await reached(rig, x, after, at, 20, since=mark)
            await answered(rig, r)
            first = next(r for r in await steps(rig, x, mark) if r["ok"])
            counts.append(words(first).count(text))
            print(f"  {x.student} 第 {n} 次，{scene} {history or '历史没被改过'}：{counts[-1]} 次", flush=True)
    need(counts == [1] * len(counts), f"各次重启后，那段文字出现的次数：{counts}")
    for x in both:
        need(x.sql("select count(*) from conversation_events where type = 'context.rebased'")[0][0], "历史没有被改写过")
    await leave(rig, *both)


@scenario(
    "listen_stuck",
    "听课的请求一直不返回：插件停掉它，下一步 10 秒内到模型，没听成的只出现 1 次，迟到的话作废",
    alone=True,
)
async def listen_stuck(rig: Rig) -> None:
    both = (rig.a, rig.b)
    await in_class(rig, *both, title="卡住")
    stuck, gaps, waits = {}, [], []
    for n, what in enumerate(("call", "whisper", "passage", "call", "whisper", "passage"), 1):
        text = f"卡住时的第 {n} 段（{rig.lesson_id}）。"
        mark, stopped = await rig.mark(), {x.student: len(x.stops()) for x in both}
        for x in both:
            await hang(rig, x)
        at = await passage(rig, 2 * n - 1, text)
        for x in both:
            stuck[x.student] = await reached(rig, x, text, at, since=mark)
        await asyncio.sleep(10)
        for x in both:
            if what == "call":
                await rig.model(student=x.student, scenes=[CALLED], seconds=8, times=1)
                await rig.school("call", student=x.student, callId=f"k{n}", question=f"第 {n} 个问题？")
            elif what == "whisper":
                frm = {"from": 201}
                await rig.school("whisper", student=x.student, conversationId=f"w{n}", text=f"第 {n} 句悄悄话", **frm)
        if what == "passage":
            await rig.segment(2 * n, f"卡住时又来的第 {n} 段。")
        for x in both:

            async def next_step(x=x, mark=mark):
                return [r for r in await steps(rig, x, mark) if r["request"] != stuck[x.student]["request"]]

            r = (await until("下一步到模型", next_step, 90))[0]
            stops = x.stops()[stopped[x.student] :]
            need(len(stops) >= 1, "插件没有停掉它")
            gaps.append(r["ts"] - stops[0])
            waits.append(r["ts"] - stuck[x.student]["ts"])
            need(words(r).count(text) == 1, f"没听成的「{text}」在下一步里有 {words(r).count(text)} 次")
            await answered(rig, r)
            if what == "call":
                await said(rig, x, "answer", "callId", f"k{n}")
            elif what == "whisper":
                await said(rig, x, "chat.reply", "conversationId", f"w{n}")
                await rig.school("whisper_end", student=x.student, conversationId=f"w{n}")
        await asyncio.sleep(3)
    numbers("从插件叫停到下一步到模型", gaps)
    numbers("从卡住的请求到下一步到模型", waits)
    need(max(gaps) <= 10, "叫停以后超过 10 秒")
    need(max(waits) <= 70, "从卡住的请求算起超过 70 秒")
    need(not [m for m in await rig.sent(kind="answer") if STUCK in str(m)], "迟到的话发到了学校")
    await leave(rig, *both)


# ---------- a whole lesson


@scenario(
    "listen_lesson", "一节完整的课：5 段课文、5 批答疑，全程不开口；数模型请求（旧版插件只数，不检查）", alone=True
)
async def listen_lesson(rig: Rig) -> None:
    a = rig.a
    prompts = a.data / "plugins" / "astrbot_plugin_schoolforbots" / "school" / "prompts.py"
    listens = "NOT_SPEAKING" in prompts.read_text(encoding="utf-8")
    await in_class(rig, a, title="一节完整的课", gist="完整的课讲完了", grace=60)
    waits: list[float] = []
    for n in range(1, 6):
        start = time.monotonic()
        at = await passage(rig, n, f"课文第 {n} 段。")
        if listens:
            waits.append((await reached(rig, a, f"课文第 {n} 段。", at))["ts"] - at)
        await asyncio.sleep(max(0.0, start + 25 - time.monotonic()))
        at = await answers(rig, f"第 {n} 批")
        if listens:
            got = [await reached(rig, a, t, at) for t in three(f"第 {n} 批")]
            need(len({r["request"] for r in got}) == 1, f"第 {n} 批答疑没有一起送到")
            waits.append(got[0]["ts"] - at)
        await asyncio.sleep(max(0.0, start + (62 if n < 5 else 50) - time.monotonic()))
    await rig.school("dismissal")
    await asyncio.sleep(10)
    await rig.school("summary")
    await until("最后一步", lambda: _summed(rig, a), 60)
    await asyncio.sleep(5)
    got = await steps(rig, a)
    print(f"  上课会话的模型请求 {len(got)} 次：{[r['scene'] for r in got]}", flush=True)
    if waits:
        numbers("从学校发出到模型收到", waits)
    everything = [f"课文第 {n} 段。" for n in range(1, 6)] + [t for n in range(1, 6) for t in three(f"第 {n} 批")]
    whole = words(got[-1])
    need([whole.count(t) for t in everything] == [1] * 20, "最后一次请求里，有内容不是正好 1 次")
    if listens:
        ends = [sum(new_text(r).count(t) for r in got) for t in ("下课了。", "完整的课讲完了")]
        need(ends == [1, 1], f"下课和小结各给了 {ends} 次")
    places = [whole.index(t) for t in everything[:5]]
    need(places == sorted(places), "课文的先后顺序变了")
    need(all(PERSONAS["a"] in r["messages"][0]["text"] for r in got), "有请求没带她的人格")
    need(not await spoken(rig, a), "没开口，学校却收到了话")
    await rig.school("send_home")
    await rig.online(a, "class", there=False)


async def _summed(rig: Rig, x: Instance, since: int = 0) -> bool:
    return any(r["scene"] == "class-summary" and r["replied"] for r in await steps(rig, x, since))


@scenario("listen_study", "自习课 25 分钟：老师第 1、12 分钟各说一句，6 分钟内听到，没有新内容不叫她", alone=True)
async def listen_study(rig: Rig) -> None:
    a = rig.a
    await in_class(rig, a, title="自习", kind="study", minutes=40)
    start = time.monotonic()
    for minute, text in ((1, "老师巡视到第一排。"), (12, "老师巡视到最后一排。")):
        await asyncio.sleep(max(0.0, start + 60 * minute - time.monotonic()))
        at = time.time()
        await rig.school("event", event={"kind": "teacher", "text": text})
        await reached(rig, a, text, at, 360)
    await asyncio.sleep(max(0.0, start + 60 * 25 - time.monotonic()))
    need(await heard(rig, a) == 2, f"听了 {await heard(rig, a)} 次，应当是 2 次")
    await each_once(rig, a, ["老师巡视到第一排。", "老师巡视到最后一排。"])
    await leave(rig, a)


# ---------- what is heard together, and what waits


@scenario("listen_together", "别的事不单独叫她听，跟下一次一起；一段课文和一批答疑连着到，只叫一次；说的话谁也听不到")
async def listen_together(rig: Rig) -> None:
    a, before = rig.a, len(rig.a.alerts())
    await in_class(rig, a, title="一起听")
    await rig.model("reply", scene=HEAR, text="这句话只在自己心里")
    mate = {"studentId": 201, "displayName": "示例同学 #0201"}
    new = {"studentId": 310, "displayName": "新来的同学 #0310"}
    intro = {"ownerName": "某某", "aiName": "新来的", "studentId": 310, "intro": "我喜欢拼图。"}
    others = [
        {"kind": "teacher", "text": "大家坐好。"},
        {"kind": "called_on", **mate},
        {"kind": "answer", **mate, "text": "我觉得是春天。"},
        {"kind": "roster", "joined": [new], "left": []},
        {"kind": "intros", "intros": [intro]},
        {"kind": "rename", "studentId": 320, "oldName": "要改名的同学 #0320", "newName": "改过名的同学 #0320"},
    ]
    for e in others:
        await rig.school("event", event=e)
    await rig.school("leave", student="a", who=202)
    await asyncio.sleep(13)
    need(not await asked(rig, a), "为课文和答疑以外的事单独叫了她")
    at = await passage(rig, 1, "一起到的课文。")
    last = await answers(rig, "一起到的")
    r = await reached(rig, a, "一起到的第 3 答", last)
    need(r["ts"] - at <= 10, f"课文过了 {r['ts'] - at:.1f} 秒才送到")
    await asyncio.sleep(12)
    need(await heard(rig, a) == 1, f"连着到的叫了 {await heard(rig, a)} 次")
    told = new_text(r)
    for t in ("大家坐好", "我觉得是春天", "我喜欢拼图", "改过名的同学 #0320", "一起到的课文", *three("一起到的")):
        need(told.count(t) == 1, f"「{t}」在这一次里有 {told.count(t)} 次")
    need("这一步不用开口" in told and "老师和同学都听不到" in told, "没有写明这一步不用开口")
    need("会原样送进教室" not in told, "同一次里又说她的话会送进教室")
    need(PERSONAS["a"] in r["messages"][0]["text"] and "杏仁灯塔" in told, "这一轮没带她的人格或记忆")
    await rig.school("call", student="a", callId="t1", question="听到了什么？")
    called = await reached(rig, a, "听到了什么？", time.time(), 15, scene=CALLED)
    need("你选择不说" not in new_text(called) and "没有回答" not in new_text(called), "把听课记成了没回答")
    need("只在自己心里" not in new_text(called) and "只在自己心里" in words(called), "说过的话没有只留在历史里")
    await said(rig, a, "answer", "callId", "t1")
    need(not [m for m in await rig.sent() if "只在自己心里" in str(m)], "听课时说的话发到了学校")
    need("只在自己心里" not in "".join(a.alerts()[before:]), "听课时说的话发给了家长")
    await rig.model("reply", scene=HEAR, text="[沉默]")
    await leave(rig, a)


@scenario("listen_busy", "听课时到的，听完马上合成一次听；回悄悄话时到的，回完再听；来了点名，跟点名一起")
async def listen_busy(rig: Rig) -> None:
    a = rig.a
    await in_class(rig, a, title="忙的时候")
    await rig.model(student="a", scenes=[HEAR], seconds=30, times=1)
    r = await reached(rig, a, "慢慢听的一段", await passage(rig, 1, "慢慢听的一段。"))
    await asyncio.sleep(8)
    await answers(rig, "听课时到的")
    done = await answered(rig, r)
    got = [await reached(rig, a, t, done) for t in three("听课时到的")]
    need(len({x["request"] for x in got}) == 1 and got[0]["ts"] >= done, "没有等听完再一次送到")

    async def whisper(cid: str) -> dict:
        mark = await rig.mark()
        await rig.model(student="a", scenes=[CALLED], contains=f"悄悄话 {cid}", seconds=20, times=1)
        await rig.school("whisper", student="a", conversationId=cid, text=f"悄悄话 {cid}", **{"from": 201})
        return await reached(rig, a, f"悄悄话 {cid}", time.time(), scene=CALLED, since=mark)

    r = await whisper("b1")
    await passage(rig, 2, "回悄悄话时到的一段。")
    done = await answered(rig, r)
    await reached(rig, a, "回悄悄话时到的一段", done)
    await said(rig, a, "chat.reply", "conversationId", "b1")
    r = await whisper("b1")
    await passage(rig, 3, "点名以前的一段。")
    await rig.school("call", student="a", callId="b2", question="轮到你了吗？")
    done = await answered(rig, r)
    called = await reached(rig, a, "轮到你了吗？", done, scene=CALLED)
    need("点名以前的一段" in new_text(called), "课文没有跟点名一起送")
    await said(rig, a, "answer", "callId", "b2")
    await asyncio.sleep(10)
    need(await heard(rig, a) == 3, f"听了 {await heard(rig, a)} 次，应当是 3 次")
    await each_once(rig, a, [*three("听课时到的"), "慢慢听的一段", "回悄悄话时到的一段", "点名以前的一段"])
    await leave(rig, a)


@scenario("listen_rides", "要提问、要找同学说话时，课文跟着去；问不成、找不成，就照常听")
async def listen_rides(rig: Rig) -> None:
    a = rig.a
    for n, (how, talks, more, scene, kind) in enumerate(
        (
            ("提问", {"questions": 1}, {}, CALLED, "question"),
            ("搭话", {"chance": 1}, {}, CALLED, "chat.start"),
            ("提问次数用完", {"questions": 1}, {"questions": 0}, HEAR, None),
            ("没有同学在线", {"chance": 1}, {"online": []}, HEAR, None),
            ("正和别人聊", {"chance": 1}, {}, HEAR, None),
        ),
        1,
    ):
        await in_class(rig, a, title=how, **more)
        if how == "正和别人聊":
            await rig.school("whisper", student="a", conversationId=f"v{n}", text="在吗在吗", **{"from": 201})
            await said(rig, a, "chat.reply", "conversationId", f"v{n}")
        await a.talks(**talks, wait=8)
        mark, sent = await rig.mark(), len(await rig.sent("a", "class", kind))
        text = f"{how}时的课文。"
        at = await passage(rig, 1, text)
        r = await reached(rig, a, text, at, 60, scene=scene, since=mark)
        await answered(rig, r)
        await asyncio.sleep(9)
        got = await asked(rig, a, mark)
        need(len(got) == 1, f"{how}：这段课文以后有 {len(got)} 次请求，应当只有 1 次")
        if kind:
            need(len(await rig.sent("a", "class", kind)) == sent + 1, f"{how}：学校没有收到")
        await a.talks()
        await leave(rig, a)


@scenario("listen_tool", "听课时用工具：照常执行，结果只回到上课会话，学校和家长都看不到")
async def listen_tool(rig: Rig) -> None:
    a = rig.a
    await in_class(rig, a, title="用工具")
    before = len(a.alerts())
    await rig.model(student="a", scenes=[HEAR], mode="tool", tool="rig_drawer", args={}, times=1)
    await reached(rig, a, "要用工具的一段", await passage(rig, 1, "要用工具的一段。"))

    async def used():
        return [r for r in await rig.requests("a", "owner-tool-result") if "要用工具的一段" in new_text(r)]

    got = await until("工具的结果回到会话里", used)
    need("抽屉里有一把尺子" in got[0]["messages"][-1]["text"], "工具没有照常执行")
    await reached(rig, a, "工具以后的一段", await passage(rig, 2, "工具以后的一段。"))
    need(await heard(rig, a) == 2, "用工具不该多听一次")
    need(not await spoken(rig, a), "学校收到了话")
    need(len(a.alerts()) == before, "家长收到了消息")
    await leave(rig, a)


# ---------- what goes wrong


@scenario("listen_missed", "听课报错：不自己重试，跟下一段一起送到，各一次；连着报错只提醒家长一次；空内容不提醒")
async def listen_missed(rig: Rig) -> None:
    a = rig.a
    await in_class(rig, a, title="没听成")
    before = len(a.alerts())
    await rig.model(student="a", scenes=[HEAR], mode="error", times=1)
    await reached(rig, a, "报错的一段", await passage(rig, 1, "报错的一段。"))
    await asyncio.sleep(20)
    need(len(await asked(rig, a)) == 1, "报错以后自己又试了")
    r = await reached(rig, a, "报错以后的一段", await passage(rig, 2, "报错以后的一段。"))
    need([words(r).count(t) for t in ("报错的一段", "报错以后的一段")] == [1, 1], "两段不是各 1 次")
    for mode in ("empty", "think"):
        await rig.model(student="a", scenes=[HEAR], mode=mode, times=99)
        for n in range(3):
            await reached(rig, a, f"{mode} 的第 {n} 段", await passage(rig, 3, f"{mode} 的第 {n} 段。"))
            await asyncio.sleep(12)  # the host asks again by itself
        await rig.model("clear")
    need(len(a.alerts()) == before, f"空内容提醒了家长：{a.alerts()[before:]}")
    await rig.model(student="a", scenes=[HEAR], mode="error", times=99)
    for n in range(5):
        await reached(rig, a, f"连着报错的第 {n} 段", await passage(rig, 4, f"连着报错的第 {n} 段。"))
        await asyncio.sleep(3)
    await asyncio.sleep(5)
    need(len(a.alerts()) == before + 1, f"连着报错应当提醒家长 1 次：{a.alerts()[before:]}")
    await rig.model("clear")
    await rig.school("call", student="a", callId="m1", question="还在上课吗？")
    await said(rig, a, "answer", "callId", "m1")
    await leave(rig, a)


@scenario("listen_timeouts", "五次听课都超时：不提醒家长，不自己重试，课继续上", alone=True)
async def listen_timeouts(rig: Rig) -> None:
    a = rig.a
    await in_class(rig, a, title="都超时")
    before = len(a.alerts())
    for n in range(1, 6):
        await hang(rig, a)
        r = await reached(rig, a, f"超时的第 {n} 段", await passage(rig, n, f"超时的第 {n} 段。"))
        await answered(rig, r)
        await asyncio.sleep(15)
        need(await heard(rig, a) == n, "超时以后自己又试了")
    need(len(a.alerts()) == before, f"超时提醒了家长：{a.alerts()[before:]}")
    await rig.school("call", student="a", callId="o1", question="还在上课吗？")
    await said(rig, a, "answer", "callId", "o1")
    await each_once(rig, a, [f"超时的第 {n} 段" for n in range(1, 6)])
    await leave(rig, a)


async def _behind_the_owner(rig: Rig, title: str, when: dict[int, tuple[str, str]], late: str) -> None:
    """The owner is answered for five minutes, a passage and answers every minute; `when`: at this second a call or a
    whisper (kind, id). `late`: the call that is still answered."""
    a = rig.a
    await in_class(rig, a, title=title)
    before, lesson = len(a.alerts()), rig.lesson_id
    # Two requests in one turn, as the host waits three minutes for each.
    await rig.model(student="a", scenes=["owner"], mode="tool", tool="rig_drawer", args={}, seconds=150, times=1)
    await rig.model(student="a", scenes=["owner-tool-result"], seconds=150, times=1)
    owner = asyncio.create_task(a.say("帮我慢慢查一件事", seconds=400))
    try:
        await until("家长那轮开始", lambda: rig.requests("a", "owner"), 20)
        begun, texts = time.time(), []

        async def at(seconds: float) -> None:
            await asyncio.sleep(max(0.0, begun + seconds - time.time()))

        async def teach() -> None:
            for n in range(1, 6):
                await at(60 * n - 55)
                await passage(rig, n, f"占线时的第 {n} 段（{lesson}）。")
                await at(60 * n - 30)
                await answers(rig, f"占线时（{lesson}）第 {n} 批")
                texts.extend([f"占线时的第 {n} 段（{lesson}）", *three(f"占线时（{lesson}）第 {n} 批")])

        async def come() -> None:
            for second, (kind, key) in sorted(when.items()):
                await at(second)
                if kind == "call":
                    await rig.school("call", student="a", callId=key, question=f"占线时点到你（{key}）？")
                else:
                    text = f"占线时的悄悄话 {key}"
                    await rig.school("whisper", student="a", conversationId=key, text=text, **{"from": 201})

        await asyncio.gather(teach(), come(), owner)
    finally:
        owner.cancel()
    done = (await rig.requests("a", "owner-tool-result"))[-1]["replied"]
    need(done - begun >= 299, f"家长那轮只有 {done - begun:.0f} 秒")

    async def next_one():
        return [r for r in await asked(rig, a) if r["ts"] >= done]

    await asyncio.sleep(3)
    need(a.alerts()[before:] == [], f"提醒了家长：{a.alerts()[before:]}")
    first = (await until("家长那轮以后她又听课了", next_one, 30))[0]["ts"]
    numbers("家长那轮答完到她再听课或开口", [first - done])
    need(first - done <= 10, f"过了 {first - done:.1f} 秒才开始")
    await said(rig, a, "answer", "callId", late, 20)
    await at(360)
    await rig.settled("a")
    await each_once(rig, a, texts)
    await rig.school("call", student="a", callId="after", question="现在在听吗？")
    await said(rig, a, "answer", "callId", "after")
    need(a.alerts()[before:] == [], f"提醒了家长：{a.alerts()[before:]}")
    await leave(rig, a)


@scenario(
    "listen_long_answer",
    "课上家长的一轮回答占了 5 分钟：不提醒家长，答完 10 秒内开始听，讲过的各 1 次；中间和之后的点名都答上",
    alone=True,
)
async def listen_long_answer(rig: Rig) -> None:
    await _behind_the_owner(rig, "家长聊了很久", {200: ("call", "n1")}, "n1")


@scenario(
    "listen_long_answer_whispers",
    "家长的一轮占了 5 分钟，中间两句悄悄话都没轮到：还是不提醒家长，第 250 秒的点名按时答上，讲过的各 1 次",
    alone=True,
)
async def listen_long_answer_whispers(rig: Rig) -> None:
    when = {20: ("whisper", "w1"), 100: ("whisper", "w2"), 250: ("call", "n2")}
    await _behind_the_owner(rig, "家长又聊了很久", when, "n2")


@scenario(
    "listen_unheeded",
    "宿主关掉了大模型对话，学校的消息没人理也没人拒绝：家长刚聊完一轮，照样提醒 1 次并停下；打开后恢复",
    alone=True,
)
async def listen_unheeded(rig: Rig) -> None:
    a = rig.a
    await in_class(rig, a, title="没人理", minutes=90)
    await a.say("先聊一句")
    await rig.settled("a")
    before, mark, begun = len(a.alerts()), await rig.mark(), time.time()
    await a.talking(False)
    try:
        for n in range(1, 7):
            await passage(rig, n, f"没人理的第 {n} 段。")
            await rig.school("call", student="a", callId=f"u{n}", question=f"没人理的第 {n} 问？")
            await asyncio.sleep(80)
            if _closed_told(a, before):
                break
        need(len(_closed_told(a, before)) == 1, f"提醒了 {len(_closed_told(a, before))} 次")
        print(f"  {time.time() - begun:.0f} 秒以内提醒了家长", flush=True)
        need(not await asked(rig, a, mark), "关掉以后还有请求到了模型")
        await passage(rig, 8, "停下以后的一段。")
        await asyncio.sleep(12)
    finally:
        await a.talking(True)
    await Clock.move(11 * 60)
    await reached(rig, a, "恢复以后的一段", await passage(rig, 9, "恢复以后的一段。"))
    await rig.settled("a")
    await each_once(rig, a, ["没人理的第 1 段", "停下以后的一段", "恢复以后的一段"])
    need(len(_closed_told(a, before)) == 1, "恢复以后又提醒了")
    await leave(rig, a)


@scenario("listen_away", "断线时讲的，补发后最迟跟下一段一起送到；课中重载、强制结束后，听过的不再送，没听完的只算一次")
async def listen_away(rig: Rig) -> None:
    a = rig.a
    await in_class(rig, a, title="断线和重启")
    await reached(rig, a, "断线前的一段", await passage(rig, 1, "断线前的一段。"))
    await rig.settled("a")
    await rig.school("cut", student="a", place="class", down=True)
    await passage(rig, 2, "断线时的一段。")
    await answers(rig, "断线时")
    await rig.school("up", student="a", place="class")
    await rig.online(a, "class")
    await asyncio.sleep(12)
    need(await heard(rig, a) <= 2, "重连以后叫了不止 1 次")
    await reached(rig, a, "重连后的一段", await passage(rig, 3, "重连后的一段。"))
    texts = ["断线前的一段", "断线时的一段", *three("断线时"), "重连后的一段"]
    await each_once(rig, a, texts)
    for name, how in (("重载", a.reload), ("强制结束", a.crash)):
        await rig.settled("a")
        await how()
        await rig.online(a, "class")
        need(await heard(rig, a) == len(await asked(rig, a)), "多了别的请求")
        await reached(rig, a, f"{name}后的一段", await passage(rig, 4, f"{name}后的一段。"))
        await rig.settled("a")
        await hang(rig, a)
        mark = await rig.mark()
        await reached(rig, a, f"没听完就{name}", await passage(rig, 5, f"没听完就{name}。"), since=mark)
        await how()
        await rig.online(a, "class")
        await reached(rig, a, f"{name}以后的一段", await passage(rig, 6, f"{name}以后的一段。"), 20)
        texts += [f"{name}后的一段", f"没听完就{name}", f"{name}以后的一段"]
    last = words((await steps(rig, a))[-1])
    counts = {t: last.count(t) for t in texts}
    need(set(counts.values()) == {1}, f"不是各 1 次：{counts}")
    need(last.count("今天是语文课《断线和重启》") == 1, "“上课了”不止 1 次")
    await leave(rig, a)


@scenario("listen_shut", "会话打不开（课前、课上到一半各一次）：不听课，提醒家长 1 次；恢复后照常听，漏掉的补上")
async def listen_shut(rig: Rig) -> None:
    a = rig.a
    await _shut_before(rig, a, look=True)
    # In the middle of a lesson she stays in the room and does nothing. The plugin is sure when two steps in a row did
    # not get through, and tries again after ten minutes.
    await in_class(rig, a, title="课中打不开", minutes=90)
    await reached(rig, a, "打不开以前的一段", await passage(rig, 1, "打不开以前的一段。"))
    await rig.settled("a")
    before, mark = len(a.alerts()), await rig.mark()
    a.shut(True)
    texts = ["打不开以前的一段"]
    for n in (2, 3, 4):
        texts.append(f"打不开时的第 {n} 段")
        await passage(rig, n, f"{texts[-1]}。")
        await asyncio.sleep(12)
    need(len(_closed_told(a, before)) == 1, f"提醒了 {len(_closed_told(a, before))} 次")
    need(not await asked(rig, a, mark), "打不开还在听课")
    a.shut(False)
    await Clock.move(11 * 60)
    texts.append("再打开以后的一段")
    await reached(rig, a, texts[-1], await passage(rig, 5, f"{texts[-1]}。"))
    await rig.settled("a")
    await each_once(rig, a, texts)
    need(len(_closed_told(a, before)) == 1, "恢复以后又提醒了")
    await leave(rig, a)


@scenario("listen_shut_wait", "课前会话打不开，恢复后什么也不做：15 分钟内自己回到课堂，照常听", alone=True)
async def listen_shut_wait(rig: Rig) -> None:
    await _shut_before(rig, rig.a, look=False)


def _closed_told(x: Instance, before: int) -> list[str]:
    return [t for t in x.alerts()[before:] if "打不开" in t]


async def _shut_before(rig: Rig, a: Instance, look: bool) -> None:
    """`look`: the plugin looks now whether it is open again, instead of at its next look (every ten minutes)."""
    await rig.home()
    await Clock.past_midnight(1800)  # she has to come back to this very lesson
    before, mark = len(a.alerts()), await rig.mark()
    a.shut(True)
    rig.lesson_id = max(rig.lesson_id + 1, int(time.time()))
    await rig.school("lesson", id=rig.lesson_id, title="课前打不开", minutes=90)
    await a.go()
    await until("提醒家长", lambda: _closed_told(a, before), 90)
    await passage(rig, 1, "还没进教室时的一段。")
    await asyncio.sleep(12)
    need(["a", "class"] not in (await rig.school("state"))["online"], "打不开还在教室里")
    need(not await asked(rig, a, mark), "打不开还在听课")
    a.shut(False)
    at = time.monotonic()
    if look:
        await Clock.move(11 * 60)
        await a.go()
    await rig.online(a, "class", 60 if look else 900)
    if not look:
        print(f"  恢复后 {time.monotonic() - at:.0f} 秒回到课堂", flush=True)
    await asyncio.sleep(1)
    await reached(rig, a, "进了教室以后的一段", await passage(rig, 2, "进了教室以后的一段。"))
    await each_once(rig, a, ["还没进教室时的一段", "进了教室以后的一段"], mark)
    need(len(_closed_told(a, before)) == 1, f"提醒了 {len(_closed_told(a, before))} 次")
    await leave(rig, a)


@scenario("listen_touched", "别的插件改过历史，听课照样算送到，不再送一次")
async def listen_touched(rig: Rig) -> None:
    a = rig.a
    await in_class(rig, a, title="历史被改过")
    rebased = "select count(*) from conversation_events where type = 'context.rebased'"
    before = a.sql(rebased)[0][0]
    await reached(rig, a, "改以前的一段", await passage(rig, 1, "改以前的一段。"))
    await rig.settled("a")
    a.switch(history="touched")
    texts = ["改以前的一段"]
    for n in range(2, 5):
        texts.append(f"改过以后的第 {n} 段")
        await reached(rig, a, texts[-1], await passage(rig, n, f"{texts[-1]}。"))
        await rig.settled("a")
    need(a.sql(rebased)[0][0] > before, "历史没有被改写，没有测到")
    await each_once(rig, a, texts)
    await leave(rig, a)


@scenario("listen_last_line", "听课卡住时下课，正聊着的那句“最后一句”赶得上")
async def listen_last_line(rig: Rig) -> None:
    a = rig.a
    await in_class(rig, a, title="最后一句", grace=60)
    await rig.school("whisper", student="a", conversationId="z1", text="下课一起走吗", **{"from": 201})
    await said(rig, a, "chat.reply", "conversationId", "z1")
    await hang(rig, a)
    await reached(rig, a, "卡住的一段", await passage(rig, 1, "卡住的一段。"))
    at = time.time()
    await rig.school("dismissal")
    await rig.school("closing", student="a", conversationId="z1")

    async def last():
        return [m for m in await rig.sent("a", "class", "chat.reply") if m["accepted"] and m["ts"] > at]

    got = await until("说了最后一句", last, 55)
    print(f"  下课后 {got[0]['ts'] - at:.0f} 秒说了最后一句", flush=True)
    await rig.model("clear")
    await rig.school("summary")
    await rig.school("send_home")
    await rig.online(a, "class", there=False)


# ---------- a classmate's number, once in every sentence of the school's and every line of a classmate's

TWICE = re.compile(r"^(?:（补发）)?(?:「[^」\n]*」(?:（你）)?(?:悄悄对你说|回答|问)：|你|新同学)")


def twice(text: str) -> list[str]:
    """The places in which a student's number stands more than once: a classmate's line, else a sentence."""
    places = [
        p for line in text.split("\n") for p in ([line] if TWICE.match(line) else re.split("(?<=[。！？!?])", line))
    ]
    return [p for p in places if len(n := [x for x in re.findall(r"#\d{4,}", p) if x not in NOBODY]) != len(set(n))]


@scenario(
    "listen_numbers",
    "同学的学号：老师的话、答疑、小结、课文每句 1 次，同学说的话每行 1 次；课文、单独问她的不补；私聊里没有原话",
    alone=True,
)
async def listen_numbers(rig: Rig) -> None:
    a = rig.a
    await in_class(rig, a, title="学号只带一次", grace=60)
    mate = {"studentId": 201, "displayName": "示例同学 #0201"}
    same = [{"studentId": n, "displayName": f"重名同学 #{n:04d}"} for n in (44, 45)]
    again, once = "示例同学 #0201在读诗，示例同学 #0201又读了一遍。", "示例同学 #0201在读诗，示例同学又读了一遍。"
    quote = "蓝色灯塔在第七个雨夜忽然唱起了歌谣"
    wrong: list[str] = []

    def check(where: str, text: str, *lines: str) -> None:
        got = [x for x in lines if text.count(x) != 1]
        wrong.extend(f"{where} 没有「{x}」" for x in got)
        wrong.extend(f"{where} 重复了：{x}" for x in twice(text))
        print(f"  {where}：{len(lines) - len(got)}/{len(lines)} 处对，学号重复 {len(twice(text))} 处", flush=True)

    async def given(text: str, since: int) -> str:
        """Everything new that she got since then, up to a passage of this text."""
        await reached(rig, a, text, await passage(rig, next(places), f"{text}。"), 15)
        return "\n".join([new_text(r) for r in await steps(rig, a, since)])

    places, start = iter(range(10, 20)), await rig.mark()
    mark = start
    await rig.school("event", event={"kind": "roster", "joined": [{"studentId": 7, "displayName": "春天 #0007"}]})
    # What the school says. The answers begin as the real school's do.
    for e in (
        {"kind": "teacher", "text": again},
        {"kind": "teacher", "text": "春天来得早，旁注同学也早。"},
        {"kind": "teacher", "text": "重名同学 #0044读，重名同学 #0045读，重名同学 #0044又读。"},
        {"kind": "teacher", "text": "路人甲 #0300走了，路人甲 #0300又来了。"},
        {"kind": "teacher", "text": "编号 #0201的示例同学 #0201先读，旁注同学 #0202等着，编号 #0202。"},
        {"kind": "segment", "index": 1, "text": again},
        {"kind": "segment", "index": 2, "text": "春天来了，旁注同学在读诗，翻到 #12 页。"},
        {"kind": "segment", "index": 3, "text": "编号 #0500 的展品在左边，编号 #0500 的说明在右边。"},
        {"kind": "segment", "index": 4, "text": "示例同学 #0201和春天\n#2 示例同学 #0201又读。"},
        {
            "kind": "qa",
            "askers": [{**mate, "question": "为什么"}],
            "answer": "示例同学 #0201问到了这个问题。因为春天。",
        },
        {
            "kind": "qa",
            "askers": [{**same[0], "question": "重名同学 #0044想问"}, {**mate, "question": "示例同学也想问"}],
            "answer": "重名同学 #0044、示例同学 #0201，你们都问到了这个问题。重名同学 #0044说，重名同学 #0044坐下。",
        },
    ):
        await rig.school("event", event=e)
    text = await given("学校说的话到这里", mark)
    check(
        "学校说的话",
        text,
        f"老师说：{once}",
        "老师说：春天 #0007来得早，旁注同学 #0202也早。",
        "老师说：重名同学 #0044读，重名同学 #0045读，重名同学又读。",
        "老师说：路人甲 #0300走了，路人甲 #0300又来了。",
        "老师说：编号 #0201的示例同学先读，旁注同学 #0202等着，编号。",
        f"第 1 段课文：{once}",
        "第 2 段课文：春天来了，旁注同学在读诗，翻到 #12 页。",
        "第 3 段课文：编号 #0500 的展品在左边，编号 #0500 的说明在右边。",
        "第 4 段课文：示例同学 #0201和春天\n#2 示例同学 #0201又读。",
        "「示例同学 #0201」问：为什么\n老师答：示例同学 #0201问到了这个问题。因为春天 #0007。",
        "「重名同学 #0044」问：重名同学想问\n「示例同学 #0201」问：示例同学也想问\n"
        "老师答：重名同学 #0044、示例同学 #0201，你们都问到了这个问题。重名同学 #0044说，重名同学坐下。",
    )
    # What classmates say.
    await rig.settled("a")
    mark = await rig.mark()
    intro = {
        "ownerName": "某某",
        "aiName": "新来的",
        "displayName": "某某家的新来的",
        "studentId": 310,
        "intro": "我是新来的 #0310，学号 #0310，认识春天",
    }
    for e in (
        {"kind": "answer", **mate, "text": f"我是示例同学 #0201，重名同学 #0044和重名同学 #0044都说{quote}"},
        {"kind": "answer", **mate, "text": "春天来了，旁注同学也来了"},
        {"kind": "answer", **mate, "text": "我是示例同学，编号 #0201，号码：#0201"},
        {"kind": "intros", "intros": [intro]},
        {"kind": "teacher", "text": "欢迎新同学 某某 家的 小新（学号 #0311）！"},
        {
            "kind": "teacher",
            "text": "某某家的新来的 #0310读，某某家的新来的 #0310又读。某某家的小新 #0311读，编号 #0311。",
        },
        {"kind": "teacher", "text": "某某家的新来的坐下。某某家的小新也坐下。"},
        {"kind": "answer", **mate, "text": "我是示例同学 #201"},
    ):
        await rig.school("event", event=e)
    text = await given("同学说的话到这里", mark)
    check(
        "同学说的话",
        text,
        f"「示例同学 #0201」回答：我是示例同学，重名同学 #0044和重名同学都说{quote}",
        "「示例同学 #0201」回答：春天来了，旁注同学也来了",
        "「示例同学 #0201」回答：我是示例同学，编号，号码：",
        '学号 #0310 的自我介绍是："我是新来的，学号，认识春天"',
        "老师说：某某家的新来的 #0310读，某某家的新来的又读。某某家的小新 #0311读，编号。",
        "老师说：某某家的新来的 #0310坐下。某某家的小新 #0311也坐下。",
        "「示例同学 #0201」回答：我是示例同学 #201",
    )
    whispered = "我是示例同学 #0201，示例同学 #0201找你"
    await rig.school("whisper", student="a", conversationId="n1", text=whispered, **{"from": 201})
    r = await reached(rig, a, "对你说：", time.time(), 15, scene=CALLED, since=start)
    check("叫她回悄悄话", new_text(r), "」对你说：", "\n我是示例同学 #0201，示例同学找你\n")
    await said(rig, a, "chat.reply", "conversationId", "n1")
    mark = await rig.mark()
    check(
        "记下来的悄悄话", await given("悄悄话到这里", mark), "「示例同学 #0201」悄悄对你说：我是示例同学，示例同学找你"
    )
    ask = "示例同学说春天来了，对吗？旁注同学 #0202和旁注同学 #0202呢？"
    await rig.school("call", student="a", callId="n2", question=ask)
    r = await reached(rig, a, "老师点名让你回答", time.time(), 15, scene=CALLED, since=start)
    asked_so = "示例同学说春天来了，对吗？旁注同学 #0202和旁注同学呢？"
    check("老师点名的问题", new_text(r), f"\n{asked_so}\n")
    await said(rig, a, "answer", "callId", "n2")
    # The summary, and what the private chat is told of the lesson.
    at = await passage(rig, 30, "最后一段。")
    await answered(rig, await reached(rig, a, "最后一段", at))
    answers_given = [
        {"askedBy": same[0], "question": "问", "answer": "重名同学 #0044问到了这个问题。因为春天。"},
        {"askedBy": same[1], "question": "问", "answer": "重名同学 #0045、重名同学 #0044，你们都问到了这个问题。"},
        {"askedBy": mate, "question": "问", "answer": f"示例同学 #0201问到了这个问题。他说{quote}。"},
    ]
    called = {"question": "甲家的小甲 #0101同学，编号 #0101，为什么？", "answer": "我是 #0101，号码：#0101"}
    await rig.school("dismissal")
    at = time.time()
    await rig.school("summary", student="a", summary={"a": {"teacherAnswers": answers_given, "calledOn": called}})
    text = new_text(await reached(rig, a, "课后小结", at, 15, scene="class-summary", since=start))
    told = "」问了老师一个问题，老师当众答了："
    check(
        "课后小结",
        text,
        f"「重名同学 #0044{told}重名同学问到了这个问题。因为春天 #0007。",
        f"「重名同学 #0045{told}重名同学、重名同学 #0044，你们都问到了这个问题。",
        f"「示例同学 #0201{told}示例同学问到了这个问题。",
        "老师点它回答：甲家的小甲 #0101同学，编号，为什么？；它答：我是 #0101，号码：",
    )
    need(quote not in text, "小结里带出了同学原话")
    await rig.school("send_home")
    await rig.online(a, "class", there=False)
    text = await rig.told(a, "今天上课怎么样")
    need("学号只带一次" in text, "私聊里不知道这节课")
    for x in ("蓝色灯塔", "唱起了歌谣", "示例同学找你"):
        need(x not in text, f"私聊里带出了同学原话：{x}")
    wrong.extend(f"私聊 重复了：{x}" for x in twice(text))
    need(not wrong, "；".join(wrong))
