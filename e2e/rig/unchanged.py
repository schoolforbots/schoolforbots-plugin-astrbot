"""What has to go on as before, now that the student listens in class: speaking up, the owner's chats, and the club and
the square after class. Older versions of the plugin can play these too (`up --plugin COMMIT`), to compare."""

from __future__ import annotations

import asyncio
import time

from afterclass import LAST, home, last, summary, summary_of
from kit import Instance, Rig, need, new_text, until
from listening import HEAR, answers, in_class, numbers, passage, reached, steps, three, words
from scenarios import AT_CLASS, in_school, scenario

SPOKEN = ("answer", "question", "chat.start", "chat.reply")


def listens(x: Instance) -> bool:
    """Whether this version of the plugin has the student listen."""
    prompts = x.data / "plugins" / "astrbot_plugin_schoolforbots" / "school" / "prompts.py"
    return "NOT_SPEAKING" in prompts.read_text(encoding="utf-8")


async def over(rig: Rig, title: str, *who: Instance) -> None:
    """The lesson ends, the summary comes, she has been given all of it, and the school closes the classroom."""
    await rig.school("dismissal")
    at = await summary(rig)
    for x in who:
        await last(rig, x, at, 30, summary_of(title))
    await rig.settled()
    await home(rig, *who)


@scenario(
    "unchanged_class",
    "一节课里依次点名、提问、找同学说话、回悄悄话：都在时限内，每句话学校只收到 1 次（旧版插件也能跑）",
    alone=True,
)
async def unchanged_class(rig: Rig) -> None:
    both, title = (rig.a, rig.b), "照常开口"
    await in_class(rig, *both, title=title, gist=summary_of(title), grace=60)

    async def spoke(x: Instance, kind: str, at: float, limit: float) -> None:
        async def look():
            return [m for m in await rig.sent(x.student, "class", kind) if m["accepted"]]

        got = await until(f"学校收到 {x.student} 的 {kind}", look, limit)
        need(got[0]["ts"] - at <= limit, f"{x.student}：{kind} 过了 {got[0]['ts'] - at:.0f} 秒")
        numbers(f"{x.student} {kind}", [got[0]["ts"] - at])

    at = time.time()
    for x in both:
        await rig.school("call", student=x.student, callId=f"g-{x.student}", question="这一段讲了什么？")
    await asyncio.gather(*(spoke(x, "answer", at, 180) for x in both))
    for n, (kind, talks) in enumerate((("question", {"questions": 1}), ("chat.start", {"chance": 1})), 1):
        for x in both:
            await x.talks(**talks, wait=8)
        at = await passage(rig, n, f"《{title}》的第 {n} 段。")
        await asyncio.gather(*(spoke(x, kind, at, 60) for x in both))
        for x in both:
            await x.talks()
        await asyncio.sleep(10)
    for s, cid in (await rig.school("state"))["class_chat"].items():
        await rig.school("whisper_end", student=s, conversationId=cid)
    at = time.time()
    for x in both:
        cid = f"g-{x.student}"
        await rig.school("whisper", student=x.student, conversationId=cid, text="下课去哪里玩", **{"from": 201})
    await asyncio.gather(*(spoke(x, "chat.reply", at, 120) for x in both))
    await asyncio.sleep(10)
    await over(rig, title, *both)
    for x in both:
        got = [m for m in await rig.sent(x.student, "class") if m["kind"] in SPOKEN]
        need(sorted(m["kind"] for m in got) == sorted(SPOKEN), f"{x.student}：学校收到的话 {[m['kind'] for m in got]}")
        need(len({m["text"] for m in got}) == 4 and all(m["accepted"] for m in got), f"{x.student}：有话重复或没收下")


@scenario(
    "unchanged_chats",
    "上课时家长连发 3 条、下课后再发 2 条：都有回复，“正在上课”和这节课各告诉 1 次，课上的话不进私聊（旧版插件也能跑）",
    alone=True,
)
async def unchanged_chats(rig: Rig) -> None:
    a, title, inner = rig.a, "照常私聊", "听课时心里想的话"
    await rig.told(a, "先聊一句")
    await in_class(rig, a, title=title, gist=summary_of(title), grace=60)
    mark = await rig.mark()
    await rig.model("reply", scene=HEAR, text=inner)
    await rig.model(student="a", scenes=[HEAR], seconds=12, times=1)
    await rig.school(
        "whisper", student="a", conversationId="g2", text="同学说的原话：昨晚的月亮像香蕉", **{"from": 201}
    )
    await in_school(rig, "a", "像香蕉")
    await rig.settled("a")
    texts = ["只在课上讲的一段"]
    at = await passage(rig, 1, f"{texts[0]}。")
    heard = await reached(rig, a, texts[0], at) if listens(a) else None
    said = [asyncio.create_task(a.say("第 1 条：在忙什么"))]
    await asyncio.sleep(1)
    if heard:
        now = next(r for r in await rig.requests("a") if r["request"] == heard["request"])
        need(not now["replied"], "第 1 条发出时已经听完了，没有测到")
    for n in (2, 3):
        await said[-1]
        said.append(asyncio.create_task(a.say(f"第 {n} 条：还在吗")))
    await answers(rig, "只在课上答的")
    texts += three("只在课上答的")
    replies = [await t for t in said]
    if listens(a):
        await reached(rig, a, texts[-1], time.time())
    await over(rig, title, a)
    during = [new_text(r) for r in await rig.requests("a", "owner", mark)]
    mark = await rig.mark()
    replies += [await a.say(f"第 {n} 条：放学了吗") for n in (4, 5)]
    after = [new_text(r) for r in await rig.requests("a", "owner", mark)]
    need(all(replies), f"有的没有回复：{replies}")
    need([len(during), len(after)] == [3, 2], f"到模型的有 {len(during)} 条和 {len(after)} 条")
    need(sum(AT_CLASS in t for t in during) == 1, "“此刻在教室”不是正好 1 次")
    need([f"《{title}》" in t for t in after] == [True, False], "下课以后，这节课不是正好告诉 1 次")
    for r in await rig.requests("a", "owner"):
        hit = [t for t in (*texts, "像香蕉", inner) if t in words(r)]
        need(not hit, f"私聊的请求里有课上的话：{hit}")
    await rig.model("reply", scene=HEAR, text="[沉默]")


@scenario(
    "unchanged_after",
    "下课以后打一局牌、去一次课后广场（乙先去广场）：都照常，她知道刚上过的课，这节课不再送（旧版插件也能跑）",
    alone=True,
)
async def unchanged_after(rig: Rig) -> None:
    both, title = (rig.a, rig.b), "照常放学"
    await in_class(rig, *both, title=title, gist=summary_of(title), grace=60)
    texts = [f"《{title}》的第 {n} 段" for n in (1, 2)]
    for n, t in enumerate(texts, 1):
        await passage(rig, n, f"{t}。")
        await asyncio.sleep(12)
    await over(rig, title, *both)
    mark, once = await rig.mark(), [*texts, summary_of(title)]

    async def game(x: Instance) -> None:
        done = await rig.games(x, {"outcome": "win", "turns": 2, "mates": [201, 42]})
        await in_school(rig, x.student, "这一局打完了")
        need(len(done) == 1, f"{x.student}：打了 {len(done)} 局")

    async def visit(x: Instance) -> None:
        s = x.student
        await rig.square(x)
        await rig.school("invite", student=s, **{"from": 42})
        await until("接受了邀请", lambda: rig.sent(s, "square", "chat.accept"))
        await rig.school("say", student=s, text="今晚的风很舒服")
        await until("回了一句", lambda: rig.sent(s, "square", "chat.reply"))
        await rig.school("end_chat", student=s)
        await x.say("/school square off")
        await rig.online(x, "square", there=False)
        await in_school(rig, s, "课后广场小结")

    for x, order in ((rig.a, (game, visit)), (rig.b, (visit, game))):
        for go in order:
            await go(x)
        await rig.settled(x.student)
        got = [r for r in await rig.requests(x.student, since=mark) if r["scene"][:4] in ("club", "squa")]
        for place in ("club", "square"):
            there = [r for r in got if r["scene"].startswith(place)]
            need(there, f"{x.student}：在 {place} 没有问过她")
            counts = [words(there[0]).count(t) for t in once]
            need(counts == [1] * 3, f"{x.student}：在 {place}，刚上的课在她的对话里各有 {counts} 处，应当各 1 处")
        need(not [t for t in once for r in got if t in new_text(r)], f"{x.student}：这节课又送了一次")
        need(len([r for r in await steps(rig, x) if r["scene"] == LAST]) == 1, f"{x.student}：最后一步不是 1 次")
        told = [await rig.told(x, f"第 {i} 句：今天怎么样") for i in range(2)]
        for t in (f"《{title}》", "打完一局斗地主", "去了课后广场"):
            need([t in y for y in told] == [True, False], f"{x.student}：「{t}」没有正好告诉 1 次")
        await x.say("/school square on")
