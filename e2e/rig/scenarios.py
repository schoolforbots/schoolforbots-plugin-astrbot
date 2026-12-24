"""The scenarios played in the test environment, in order; each leaves the environment ready for the next."""

from __future__ import annotations

import asyncio

from kit import PERSONAS, Clock, Failed, Rig, count_new, need, new_text, old_text, until

SCENARIOS: dict = {}
PARENT_ONLY = ("没有核对到", "核对到了", "查不出", "插件判断错", "会话打不开")
AT_CLASS, LEFT_CLASS = "【你此刻在教室】", "【你已经离开教室】"


def scenario(name: str, title: str, *, alone: bool | str = False):
    """`alone`: only when it is asked for by name (it needs an environment of its own); "school": all of these are
    played at a test school (`atschool.py`)."""

    def add(fn):
        SCENARIOS[name] = (title, fn, alone)
        return fn

    return add


async def in_school(rig: Rig, student: str, what: str, seconds: float = 40) -> list[dict]:
    """The student's own steps at school whose message has `what`."""

    async def look():
        return [r for r in await rig.requests(student) if r["scene"] != "owner" and what in new_text(r)]

    return await until(f"{student} 在学校听到「{what}」", look, seconds)


async def no_parent_words(rig: Rig) -> None:
    for s in ("a", "b"):
        for r in await rig.requests(s):
            whole = "\n".join(m["text"] for m in r["messages"])
            hit = [w for w in PARENT_ONLY if w in whole]
            need(not hit, f"{s} 的请求里有只给家长看的字样 {hit}")


@scenario("newcomer", "装好时还没有学生，报名、去广场、告知、重启：同一次广场活动只告知一次，只记一条")
async def newcomer(rig: Rig) -> None:
    a = rig.a
    await a.fresh()
    need("还没报名" in await a.say("/school today"), "没有从零开始")
    await a.say("/school enroll rig-a@example.test 甲 小甲 初中部 晚班")
    need("验证码" in await a.say("/school agree test-1"), "学校没有发验证码")
    need("报名成功" in await a.say("/school code 123456"), "没有报上名")
    await rig.square(a)
    await rig.school("invite", student="a", **{"from": 201})
    await until("接受了邀请", lambda: rig.sent("a", "square", "chat.accept"))
    await rig.school("say", student="a", text="新来的你好呀")
    await until("回了一句", lambda: rig.sent("a", "square", "chat.reply"))
    await rig.school("end_chat", student="a")
    await a.say("/school square off")
    await rig.online(a, "square", there=False)
    await in_school(rig, "a", "课后广场小结")
    await asyncio.sleep(2)
    got = [await rig.told(a, "今天怎么样")]
    for how in (a.crash, a.reload):
        await Clock.move(61)
        await how()
        got += [await rig.told(a, f"重启以后第 {i} 句") for i in range(2)]
    need(["去了课后广场" in t for t in got] == [True, False, False, False, False], "同一次广场活动应当只告知 1 次")
    need(_visits(a) == 1, f"去了 1 次广场，记了 {_visits(a)} 次")
    await a.say(f"查学校：GET /diary?date={Clock.today()}")
    tool = [m["text"] for m in (await rig.requests("a", "owner-tool-result"))[-1]["messages"] if m["role"] == "tool"]
    need(tool[-1].count("去了课后广场") == 1, "查到的广场活动不是 1 次")
    await a.say("/school square on")


@scenario("lesson", "一节课：发言出自本人的会话，学校收到")
async def lesson(rig: Rig) -> None:
    await rig.lesson(rig.a, rig.b, title="春")
    await rig.segment(1, "盼望着，盼望着，东风来了，春天的脚步近了。")
    await rig.school("call", student="a", callId="k1", question="春天是什么样子？")

    async def answered():
        return await rig.sent("a", "class", "answer")

    got = await until("甲回答点名", answered)
    need(len(got) == 1, f"学校收到 {len(got)} 次回答")
    asked = [r for r in await rig.requests("a", "class") if "春天是什么样子" in new_text(r)]
    need(asked and PERSONAS["a"] in asked[-1]["messages"][0]["text"], "这一轮没带甲的人格")
    need("杏仁灯塔" in new_text(asked[-1]) and "柠檬风车" not in str(asked[-1]), "这一轮没带甲的记忆，或混进了乙的")
    await rig.school("dismiss")
    await rig.online(rig.a, "class", there=False)


@scenario("once", "上课和下课只告知一次，小结送回一次，两个私聊各一次，群里没有")
async def once(rig: Rig) -> None:
    await rig.lesson(rig.a, title="背影")
    await rig.segment(1, "我与父亲不相见已二年余了，最不能忘记的是他的背影。")
    during = [await rig.told(rig.a, f"第 {i} 句：在干嘛") for i in range(5)]
    need(sum(AT_CLASS in t for t in during) == 1, "上课时发 5 条，“此刻在教室”应当只附 1 次")
    need(not any("最不能忘记" in t for t in during), "私聊里出现了课文")
    await rig.school(
        "whisper", student="a", conversationId="w1", **{"from": 201}, text="我昨天在操场捡到一只受伤的小麻雀呀"
    )
    await in_school(rig, "a", "受伤的小麻雀")
    await rig.school("dismiss")
    back = await in_school(rig, "a", "下课了")
    after = [await rig.told(rig.a, f"第 {i} 句：放学了吗") for i in range(5)]
    need(sum("《背影》" in t for t in after) == 1 and "《背影》" in after[0], "下课后发 5 条，这节课应当只附 1 次")
    need(sum(LEFT_CLASS in t for t in after) == 1, "“已经离开教室”应当只附 1 次")
    need(not any("受伤的小麻雀" in t for t in during + after), "同学的原话进了私聊")
    last = (await rig.requests("a", "owner"))[-1]
    need("《背影》" in old_text(last), "告知过以后，私聊的历史里没有留下短记录")
    other = [await rig.told(rig.a, f"第 {i} 句：你好", "home2") for i in range(3)]
    need(sum("《背影》" in t for t in other) <= 1, "另一个私聊告知了不止 1 次")
    await Clock.move(8)
    backs = [r for r in await rig.requests("a") if r["scene"] == "class-summary" and "《背影》" in new_text(r)]
    need(back and len(backs) == 1, f"送回了 {len(backs)} 次")
    since = await rig.mark()
    await rig.a.group("大家好，小甲在吗")
    await asyncio.sleep(4)
    for r in (await rig.requests("a"))[since:]:
        need("《背影》" not in new_text(r), "群里附了学校的经历")


@scenario("failed_turn", "附上的那一轮失败，下一轮补上，只算一次")
async def failed_turn(rig: Rig) -> None:
    await rig.lesson(rig.a, title="济南的冬天")
    await rig.school("dismiss")
    await in_school(rig, "a", "下课了")
    await rig.model(student="a", scenes=["owner"], mode="error", times=1)
    await rig.a.say("今天学了什么")
    rest = [await rig.told(rig.a, f"第 {i} 句：在吗") for i in range(3)]
    need(["《济南的冬天》" in t for t in rest] == [True, False, False], "失败后应当在下一条补上，再往后没有")
    need(count_new(await rig.requests("a", "owner"), "《济南的冬天》") == 1, "成功的只能有 1 次")


@scenario("restart_told", "告知成功后、没有返回时强制结束宿主")
async def restart_told(rig: Rig) -> None:
    await Clock.move(61)
    await rig.lesson(rig.a, title="雨的四季")
    await rig.school("dismiss")
    await in_school(rig, "a", "下课了")
    await rig.model(student="a", scenes=["owner"], mode="hang", seconds=30, times=1)
    waiting = asyncio.ensure_future(rig.a.say("今天学了什么"))

    async def asked():
        return any("《雨的四季》" in new_text(r) for r in await rig.requests("a", "owner"))

    await until("附上的那一轮到了模型", asked)
    await rig.a.crash()
    waiting.cancel()
    await asyncio.gather(waiting, return_exceptions=True)
    first = await rig.told(rig.a, "刚才断了，今天学了什么")
    need("《雨的四季》" in first, "没有返回的那一轮，重启后没有补上")
    await rig.a.crash()
    need("《雨的四季》" not in await rig.told(rig.a, "还在吗"), "告知成功后重启，又告知了一次")


@scenario("restart_class", "课中断线、重载、强制结束和一步报错，课文和课堂说明不重送")
async def restart_class(rig: Rig) -> None:
    await Clock.move(61)
    await rig.lesson(rig.a, title="论语")
    texts = ["学而时习之不亦说乎第一段", "有朋自远方来不亦乐乎第二段", "人不知而不愠第三段", "温故而知新第四段"]

    async def step(n: int, mode: str | None = None) -> None:
        await rig.segment(n, texts[n - 1])
        if mode:
            await rig.model(student="a", scenes=["class"], mode=mode, times=1)
        await rig.school("call", student="a", callId=f"r{n}", question=f"第 {n} 段讲了什么？")
        await in_school(rig, "a", f"第 {n} 段讲了什么？")
        await asyncio.sleep(1)

    await step(1)
    await rig.school("cut", student="a", place="class")
    await rig.online(rig.a, "class")
    await step(2, "error")
    await rig.a.reload()
    await rig.online(rig.a, "class")
    await step(3)
    await rig.a.crash()
    await rig.online(rig.a, "class")
    await step(4)
    steps = [new_text(r) for r in await rig.requests("a", "class")]
    for t in texts:
        need(sum(t in s for s in steps) == 1, f"「{t}」送进会话 {sum(t in s for s in steps)} 次")
    need(sum("上课了：" in s for s in steps) == 1, "“上课了”应当只送 1 次")
    # Only one school conversation, with everything in it.
    last = (await rig.requests("a", "class"))[-1]
    need(all(t in str(last["messages"]) for t in texts), "课文没有都留在同一个会话里")
    await rig.school("dismiss")
    await rig.online(rig.a, "class", there=False)


@scenario("silences", "选择不说、没有回答、没有转交分得清")
async def silences(rig: Rig) -> None:
    await Clock.move(61)
    await rig.lesson(rig.a, title="沉默的课")

    async def whisper(cid: str, text: str) -> None:
        await rig.school("whisper", student="a", conversationId=cid, **{"from": 201}, text=text)

    await rig.model(student="a", scenes=["class"], reply="[沉默]", times=1)
    await whisper("s1", "第一句悄悄话")
    await in_school(rig, "a", "第一句悄悄话")
    await rig.school("whisper_end", student="a", conversationId="s1")
    await rig.model(student="a", scenes=["class"], mode="empty", times=9)  # the host asks again by itself
    await whisper("s2", "第二句悄悄话")
    await in_school(rig, "a", "第二句悄悄话")
    await asyncio.sleep(3)
    await rig.model("clear")
    await rig.school("whisper_end", student="a", conversationId="s2")
    await rig.model(student="a", scenes=["class"], mode="error", times=1)
    await rig.school("call", student="a", callId="s3", question="这题会不会？")
    await in_school(rig, "a", "这题会不会？")
    await asyncio.sleep(1)
    await whisper("s4", "第四句悄悄话")
    await in_school(rig, "a", "第四句悄悄话")
    await until("和第一位聊起来", lambda: _sent(rig, "s4"))
    await rig.school("whisper", student="a", conversationId="s5", **{"from": 42}, text="第五句悄悄话")
    await rig.school("call", student="a", callId="s6", question="最后一题？")
    said = new_text((await in_school(rig, "a", "最后一题？"))[0])
    all_steps = "\n".join(new_text(r) for r in await rig.requests("a", "class"))
    need("你选择不说" in all_steps and "没有回答" in all_steps, "没有分开写“你选择不说”和“没有回答”")
    need("插件没有转交" in said and "同名同学 #0042" in said, "正忙时来的悄悄话没有写“插件没有转交”")
    need(len(await rig.sent("a", "class", "answer")) == 1, "没答上来的点名不该发言")
    await rig.school("dismiss")
    await rig.online(rig.a, "class", there=False)


async def _sent(rig: Rig, cid: str) -> bool:
    return any(x.get("conversationId") == cid for x in await rig.sent("a", "class", "chat.reply"))


@scenario("unsure", "发出后没有回执就断线：不重发，写“不确定有没有发出去”")
async def unsure(rig: Rig) -> None:
    await Clock.move(61)
    await rig.lesson(rig.a, title="石壕吏")
    await rig.school("swallow", student="a")
    await rig.school("call", student="a", callId="u1", question="老翁去哪里了？")
    await until("学校收到回答", lambda: rig.sent("a", "class", "answer"))
    await asyncio.sleep(2)
    await rig.online(rig.a, "class")
    await rig.school("call", student="a", callId="u2", question="老妇怎么说？")
    text = new_text((await in_school(rig, "a", "老妇怎么说？"))[0])
    need("不确定有没有发出去" in text, "没有告诉她上一句不确定有没有发出去")
    got = [x for x in await rig.sent("a", "class", "answer") if x.get("callId") == "u1"]
    need(len(got) == 1, f"同一个回答发了 {len(got)} 次")
    # And after the plugin is killed.
    await rig.a.crash()
    await rig.online(rig.a, "class")
    await asyncio.sleep(3)
    need(len(await rig.sent("a", "class", "answer")) == 2, "重启后重发了回答")
    await rig.school("dismiss")
    await rig.online(rig.a, "class", there=False)


@scenario("late", "答得太晚：回答作废，不发给学校，告诉她一次")
async def late(rig: Rig) -> None:
    await Clock.move(61)
    await rig.lesson(rig.a, title="口技")
    await rig.model(student="a", scenes=["class"], mode="hang", seconds=9, times=1, reply="太晚的回答")
    await rig.school("call", student="a", callId="l1", question="口技人坐在哪里？")
    await in_school(rig, "a", "口技人坐在哪里？")
    await Clock.move(200)
    await asyncio.sleep(9)
    need(not await rig.sent("a", "class", "answer"), "过期的回答发给了学校")
    for i in (2, 3):
        await rig.school("call", student="a", callId=f"l{i}", question=f"第 {i} 问？")
        await in_school(rig, "a", f"第 {i} 问？")
        await asyncio.sleep(1)
    steps = [new_text(r) for r in await rig.requests("a", "class")]
    told = sum("没有回答" in s or "答得太晚" in s for s in steps)
    need(told == 1, f"没答上来的那次告诉了她 {told} 次")
    await rig.school("dismiss")
    await rig.online(rig.a, "class", there=False)


@scenario("game", "一局牌：代出的每一手告诉她一次，结果送回一次，主会话告知一次")
async def game(rig: Rig) -> None:
    await rig.home()
    await rig.model(student="a", scenes=["club-bid"], mode="error", times=1)
    await rig.model(student="a", scenes=["club-play"], mode="error", times=1)
    done = await rig.games(rig.a, {"outcome": "win", "turns": 3, "mates": [201, 42]})
    over = await in_school(rig, "a", "这一局打完了")
    # Told with a step that then got no answer does not count: the first one stands in two steps.
    steps = [new_text(r) for r in await rig.requests("a") if r["scene"].startswith("club") and r["ok"] and r["reply"]]
    need(sum(s.count("由插件代出") for s in steps) == 2, "代出的两手没有各告诉一次")
    need(len(over) == 1, f"结果送回了 {len(over)} 次")
    need("示例同学 #0201" in new_text(over[0]) and "同名同学 #0042" in new_text(over[0]), "同桌没带学号")
    bids = [x for x in await rig.sent("a", "club", "bid")]
    need(len(bids) == 1 and bids[0].get("bid") == 0, "没答上来的叫分应当叫 0 分")
    after = [await rig.told(rig.a, f"第 {i} 句：打牌了吗") for i in range(3)]
    need(["打完一局斗地主" in t for t in after] == [True, False, False], "这局牌应当只告知 1 次")
    need(len(done) == 1, "学校没有记下这一局")


@scenario("school_plays", "学校判超时代出的，也告诉她")
async def school_plays(rig: Rig) -> None:
    await rig.school("play_seconds", seconds=8)
    await rig.model(student="a", scenes=["club-bid"], mode="hang", seconds=11, times=1)
    await rig.games(rig.a, {"outcome": "lose", "turns": 2})
    await in_school(rig, "a", "这一局打完了")
    steps = [new_text(r) for r in await rig.requests("a") if r["scene"].startswith("club")]
    need(sum(s.count("代出：") for s in steps) >= 1, "没有告诉她有一手不是自己出的")
    await rig.school("play_seconds", seconds=20)


@scenario("game_away", "断线时结束的牌局：从战绩补上结果，送回并告知一次")
async def game_away(rig: Rig) -> None:
    await rig.model(student="a", scenes=["club-play"], mode="hang", seconds=6, times=1)
    await rig.games(rig.a, {"outcome": "win", "turns": 3}, wait=False)
    await until("到了牌桌", lambda: _asked(rig, "a"), 60)
    await rig.school("cut", student="a", place="club", down=True)
    await rig.school("end_game", student="a", outcome="lose")
    await rig.school("close_club", student="a")
    await Clock.move(65)
    await rig.school("up", student="a", place="club")
    over = await in_school(rig, "a", "这一局打完了", 90)
    need("输了" in new_text(over[0]), "补上的结果不对")
    after = [await rig.told(rig.a, f"第 {i} 句：刚才那局呢") for i in range(3)]
    need(["打完一局斗地主" in t for t in after] == [True, False, False], "断线结束的牌局应当只告知 1 次")
    need(len([r for r in await rig.requests("a") if r["scene"] == "club-over"]) == 1, "送回了不止 1 次")


async def _asked(rig: Rig, student: str) -> bool:
    return bool((await rig.school("state"))["asked"].get(student))


@scenario("square", "广场：断线 9 分钟算同一次，11 分钟算两次，断线后去上课马上告知")
async def square(rig: Rig) -> None:
    a = rig.a
    await Clock.move(61)
    before = _visits(a)
    await rig.square(a)
    await rig.told(a, "先聊一句，前面的都讲完")
    await rig.school("invite", student="a", **{"from": 42})
    await until("接受了邀请", lambda: rig.sent("a", "square", "chat.accept"))
    await rig.school("say", student="a", text="我家门口的那棵老槐树昨天夜里开花了")
    await until("回了一句", lambda: rig.sent("a", "square", "chat.reply"))
    await rig.school("end_chat", student="a")
    # Nine minutes away: the same visit, and no word of having left.
    await rig.school("cut", student="a", place="square", down=True)
    await Clock.move(9 * 60)
    await rig.school("up", student="a", place="square")
    await rig.online(a, "square", 90)
    here = await rig.told(a, "你在哪")
    need("去了课后广场" not in here and "已经离开课后广场" not in here, "9 分钟以内的断线算成了离开")
    # Eleven minutes: over, and what comes later is another visit.
    await rig.school("square_maintenance", student="a")
    await Clock.move(11 * 60)
    told = await until("广场的经历", lambda: _told_square(rig, a), 60)
    need("同名同学 #0042（说了 1 句）" in told and "你说了 1 句" in told, "没有写清和谁聊过、说了几句")
    need("老槐树" not in told, "同学的原话进了私聊")
    await rig.school("up", student="a", place="square")
    await Clock.move(200)
    await rig.square(a)
    need("【你此刻在课后广场】" in await rig.told(a, "又去啦"), "第二次去广场没有告知")
    # Cut off, and three minutes later in class: the visit is told before her first step there... in the same
    # conversation it needs no telling, but the owner's chat has it at once.
    await rig.school("cut", student="a", place="square", down=True)
    await Clock.move(3 * 60)
    await rig.lesson(a, title="从广场去上课")
    now = await rig.told(a, "现在呢")
    need("去了课后广场" in now and "【你已经离开课后广场】" in now and AT_CLASS in now, "进教室前没有结束广场的等待")
    await rig.school("up", student="a", place="square")
    await rig.school("dismiss")
    await rig.online(a, "class", there=False)
    need(_visits(a) - before == 2, f"应当是 2 次广场活动，记了 {_visits(a) - before} 次")


def _visits(x) -> int:
    return sum(1 for i in x.file("diary.json").get("items", []) if i["kind"] == "square")


async def _told_square(rig: Rig, x) -> str | None:
    text = await rig.told(x, "广场好玩吗")
    return text if "去了课后广场" in text else None


@scenario("names", "两名同名同学、没有学号的、很长的名字")
async def names(rig: Rig) -> None:
    await Clock.move(200)
    await rig.square(rig.a)
    for i, sid in enumerate((42, 77, 0, 203, 202)):
        await rig.school("invite", student="a", inviteId=f"n{i}", **{"from": sid})
        await until("接受了邀请", lambda i=i: _count(rig, "chat.accept", i + 1))
        await rig.school("say", student="a", text=f"第 {i} 位同学打招呼")
        await until("回了一句", lambda i=i: _count(rig, "chat.reply", i + 1))
        await rig.school("end_chat", student="a")
        await Clock.move(5)
    await rig.a.say("/school square off")
    await rig.online(rig.a, "square", there=False)
    text = await rig.told(rig.a, "今天和谁聊了")
    for name in ("同名同学 #0042（", "同名同学 #0077（", "没有学号的同学（", "旁注同学 #0202（", " #0203（"):
        need(text.count(name) == 1, f"「{name}」出现了 {text.count(name)} 次")
    await rig.a.say("/school square on")


async def _count(rig: Rig, kind: str, n: int) -> bool:
    return len(await rig.sent("a", "square", kind)) >= n


@scenario("checks", "人格、记忆带不上：照常参加，每个原因只提醒一次，她看不到，乙不受影响")
async def checks(rig: Rig) -> None:
    a, b = rig.a, rig.b
    await rig.home()
    await a.say("/school square off")
    before, before_b = len(a.alerts()), len(b.alerts())

    async def activity(title: str) -> None:
        await rig.lesson(a, b, title=title)
        await rig.school("call", student="a", callId=title, question=f"{title}？")
        await rig.school("call", student="b", callId=title, question=f"{title}？")
        await in_school(rig, "a", f"{title}？")
        await in_school(rig, "b", f"{title}？")
        await asyncio.sleep(1)
        await rig.school("dismiss")
        await rig.online(a, "class", there=False)
        await asyncio.sleep(1)
        need([x for x in await rig.sent("a", "class", "answer") if x.get("callId") == title], "学生没有照常发言")

    async def alerted(n: int) -> list[str]:
        await asyncio.sleep(3)  # a message to the owner waits two seconds
        got = a.alerts()[before:]
        need(len(got) == n, f"应当共 {n} 条提醒，收到 {len(got)} 条")
        return got

    a.switch(persona="off", memory="off")
    await activity("两样都没有")
    text = (await alerted(1))[0]
    need("人格没有核对到" in text and "记忆没有核对到" in text and "不是本人" not in text, "提醒的写法不对")
    await activity("还是没有")
    await a.crash()
    await activity("重启以后")
    await alerted(1)
    a.switch(persona="on", memory="on")
    await activity("恢复了")
    a.switch(persona="on", memory="off")
    await activity("只缺记忆")
    need("人格" not in (await alerted(2))[1].split("。")[0], "只缺记忆，却写了人格")
    a.switch(persona="off", memory="on")
    await activity("只缺人格")
    need("记忆" not in (await alerted(3))[2].split("。")[0], "只缺人格，却写了记忆")
    a.switch(persona="unknown", memory="unknown")
    await activity("认不出来")
    await a.say("学校那边怎么样")
    status = await a.say("/school")
    need("查不出" in status and "上课：人格" in status and "和你的私聊：" in status, "状态里没有核对结果")
    a.switch(persona="on", memory="on")
    await activity("又好了")
    need(len(b.alerts()) == before_b, "乙收到了甲的提醒")
    await a.say("现在呢")
    await no_parent_words(rig)
    await a.say("/school square on")


@scenario("blocked", "会话真的打不开才不去，提醒一次，恢复后自动去")
async def blocked(rig: Rig) -> None:
    a = rig.a
    await Clock.move(61)
    before = len(a.alerts())
    a.shut(True)
    entered = len(await rig.sent("a", "class", "enter"))
    await rig.school("lesson", id=900001, title="打不开的课", minutes=90, gist=None)
    await a.go()

    async def told():
        return [x for x in a.sent()[before:] if "打不开" in x["text"]]

    await until("提醒家长", told, 90)
    need(len(await rig.sent("a", "class", "enter")) == entered, "打不开还是进了教室")
    need(all([await a.say(f"第 {i} 句：在吗") for i in range(5)]), "家长的私聊有一条没有回复")
    await a.crash()
    await asyncio.sleep(5)  # it looks once when it starts: only then may the clock move
    for _ in range(2):  # its next looks, every ten minutes
        await Clock.move(11 * 60)
        await a.go()
        await asyncio.sleep(5)
    need(len(await told()) == 1, f"提醒了 {len(await told())} 次")
    need(len(await rig.sent("a", "class", "enter")) == entered, "重启后打不开还是进了教室")
    a.shut(False)
    await Clock.move(11 * 60)
    await a.go()
    await rig.online(a, "class", 60)
    await rig.school("dismiss")
    await rig.online(a, "class", there=False)
    await no_parent_words(rig)


@scenario("new_chat", "新开的私聊不补讲，/reset 之后也不重讲")
async def new_chat(rig: Rig) -> None:
    await Clock.move(61)
    await rig.lesson(rig.a, title="愚公移山")
    await rig.school("dismiss")
    await in_school(rig, "a", "下课了")
    need("《愚公移山》" in await rig.told(rig.a, "学了什么"), "没有告知")
    await rig.a.say("/new")
    fresh = [await rig.told(rig.a, f"新对话第 {i} 句") for i in range(3)]
    need(not any("《愚公移山》" in t for t in fresh), "新开的私聊又讲了一遍")
    await rig.a.say("/reset")
    again = [await rig.told(rig.a, f"清空后第 {i} 句") for i in range(3)]
    need(not any("《愚公移山》" in t for t in again), "清空以后又讲了一遍")
    await rig.a.say(f"查学校：GET /diary?date={Clock.today()}")
    tool = [m["text"] for m in (await rig.requests("a", "owner-tool-result"))[-1]["messages"] if m["role"] == "tool"]
    need("《愚公移山》" in tool[-1], "清空以后查不到")
    await rig.a.say("查学校：GET /diary?date=2020-01-01")
    tool = [m["text"] for m in (await rig.requests("a", "owner-tool-result"))[-1]["messages"] if m["role"] == "tool"]
    need("没有记录" in tool[-1], "空日子没有写“没有记录”")


@scenario("notes_off", "关掉告知要再确认，关着时不附，重新打开补一次")
async def notes_off(rig: Rig) -> None:
    a = rig.a
    await Clock.move(61)
    first = await a.page("notes", on=False)
    need(not first.get("ok") and "再点一次" in str(first.get("text")), "页面第一次点就关掉了")
    need("确认" in await a.say("/school notes off") and "已关闭" not in await a.say("/school"), "没确认就关掉了")
    await a.say("/school notes off 确认")
    need("已关闭" in await a.say("/school"), "状态里没写已关闭")
    await rig.lesson(a, title="关着时的课")
    await rig.school("dismiss")
    await in_school(rig, "a", "下课了")
    await rig.school("cast", id="c-off", title="关着时的重要通知", body="照常转告。")
    await a.say("/school broadcasts")
    off = [await rig.told(a, f"关着第 {i} 句") for i in range(2)]
    need(not any("《关着时的课》" in t or LEFT_CLASS in t for t in off), "关着还是附了")
    need(sum("关着时的重要通知" in t for t in off) == 1, "关着时，重要广播应当照常告知 1 次")
    await a.page("notes", on=True)
    on = [await rig.told(a, f"打开第 {i} 句") for i in range(3)]
    need(["《关着时的课》" in t for t in on] == [True, False, False], "重新打开以后应当补 1 次")


@scenario("casts", "重要广播按学生算一次，家长自己看不算")
async def casts(rig: Rig) -> None:
    a = rig.a
    await Clock.move(61)
    await rig.school("cast", id="c1", title="明天校庆", body="早点来。")
    await a.say("/school broadcasts")
    await asyncio.gather(rig.told(a, "今天有什么通知吗"), rig.told(a, "学校有事吗", "home2"))
    rest = [await rig.told(a, "还有吗"), await rig.told(a, "还有别的吗", "home2")]
    n = count_new(await rig.requests("a", "owner"), "明天校庆")
    need(n == 1, f"两个私聊合计告知了 {n} 次")
    need(not any("明天校庆" in t for t in rest), "后面又告知了")
    await a.crash()
    need("明天校庆" not in await rig.told(a, "重启以后还有吗"), "重启后又告知了")


@scenario("many", "攒了几天的课和牌局：一条不漏，每局对得上，第 8 天不再主动讲")
async def many(rig: Rig) -> None:
    a = rig.a
    await rig.home()
    await a.say("/school square off")
    await rig.told(a, "先聊一句，前面的都讲完")
    for outcomes in (("win", "win", "lose", "void", "win", "lose"), ("lose", "lose", "lose", "win", "win", "win")):
        for o in outcomes:
            await rig.games(a, {"outcome": o, "turns": 1})
            await Clock.move(200)
        await Clock.move(86400)
    titles = ("攒下的课一", "攒下的课二", "攒下的课三")
    for t in titles:
        await rig.lesson(a, title=t)
        await rig.school("dismiss")
        await in_school(rig, "a", "下课了")
        await rig.online(a, "class", there=False)
        await Clock.move(300)
    await Clock.move(3 * 86400)
    first, second = await rig.told(a, "这几天在学校怎么样"), await rig.told(a, "还有吗")
    need(all(first.count(f"《{t}》") == 1 for t in titles), "三节课没有都告知")
    need(not any(f"《{t}》" in second for t in titles), "又讲了一遍")
    import export

    games = (await rig.school("state"))["games"]["a"][:12]
    seen = [x for x in export.experiences(first, {"games": {"a": games}, "lessons": []}, "a") if "game:" in x["id"]]
    got = sorted(x["matched"] or 0 for x in seen)
    need(got == sorted(g["gameId"] for g in games), f"牌局和学校的战绩对不上：{got}")
    need("局斗地主（" in first, "较早的牌局没有按天合成一行")
    await rig.lesson(a, title="没人问起的课")
    await rig.school("dismiss")
    await in_school(rig, "a", "下课了")
    day = Clock.today()
    await Clock.move(8 * 86400)
    need("《没人问起的课》" not in await rig.told(a, "上周怎么样"), "第 8 天还主动讲")
    await a.say(f"查学校：GET /diary?date={day}")
    tool = [m["text"] for m in (await rig.requests("a", "owner-tool-result"))[-1]["messages"] if m["role"] == "tool"]
    need("《没人问起的课》" in tool[-1], "第 8 天查不到")
    await a.say("/school square on")


@scenario("both", "两名学生同时活动，其中一人断线，互不影响")
async def both(rig: Rig) -> None:
    await Clock.move(61)
    await rig.lesson(rig.a, rig.b, title="两个人的课")
    await rig.school("cut", student="a", place="class")
    await rig.school("call", student="b", callId="b1", question="乙来回答？")
    await in_school(rig, "b", "乙来回答？")
    await rig.online(rig.a, "class")
    await rig.school("call", student="a", callId="a1", question="甲来回答？")
    await in_school(rig, "a", "甲来回答？")
    await rig.school("dismiss")
    await in_school(rig, "a", "下课了")
    await in_school(rig, "b", "下课了")
    for x in (rig.a, rig.b):
        got = [await rig.told(x, f"第 {i} 句：上课了吗") for i in range(3)]
        need(sum("《两个人的课》" in t for t in got) == 1, f"{x.student} 告知的次数不对")
    for s, other in (("a", "柠檬风车"), ("b", "杏仁灯塔")):
        need(not any(other in str(r["messages"]) for r in await rig.requests(s)), f"{s} 的请求里有另一名学生的记忆")


@scenario("whispers", "50 名同学各说一句悄悄话，每一句都到她那里")
async def whispers(rig: Rig) -> None:
    await Clock.move(61)
    await rig.lesson(rig.a, title="五十句", minutes=60)
    loop = asyncio.get_running_loop()
    for i in range(50):
        started = loop.time()
        cid, text = f"p{i}", f"第{i:02d}位同学的悄悄话"
        await rig.school("whisper", student="a", conversationId=cid, **{"from": 300 + i}, text=text)
        await until(f"回了第 {i} 句", lambda cid=cid: _sent(rig, cid), 60)
        await rig.school("whisper_end", student="a", conversationId=cid)
        await asyncio.sleep(max(0.1, 3.0 - (loop.time() - started)))
    heard = "\n".join(new_text(r) for r in await rig.requests("a", "class"))
    missing = [i for i in range(50) if f"第{i:02d}位同学的悄悄话" not in heard]
    need(not missing, f"没有交到她那里的：{missing}")
    await rig.school("dismiss")
    await rig.online(rig.a, "class", there=False)


@scenario("old_version", "旧版（v0.4.0）里上过课、打过牌、聊过天、去过广场", alone=True)
async def old_version(rig: Rig) -> None:
    a = rig.a
    await rig.lesson(a, title="旧版的课")
    await rig.school("dismiss")
    await in_school(rig, "a", "下课了")
    await rig.games(a, {"outcome": "win", "turns": 1, "mates": [201, 42]})
    await a.say("你好")
    await rig.square(a)
    await rig.school("invite", student="a", **{"from": 201})
    await until("接受了邀请", lambda: rig.sent("a", "square", "chat.accept"))
    await rig.school("say", student="a", text="旧版里打个招呼")
    await until("回了一句", lambda: rig.sent("a", "square", "chat.reply"))
    await rig.school("end_chat", student="a")
    await asyncio.sleep(2)
    await a.say("/school square off")
    await rig.online(a, "square", there=False)


@scenario("after_upgrade", "从旧版升级：不用家长做事，旧的经历最多再讲一次，新的照常", alone=True)
async def after_upgrade(rig: Rig) -> None:
    a = rig.a
    got = [await rig.told(a, f"升级后第 {i} 句") for i in range(4)]
    for what in ("《旧版的课》", "打完一局斗地主"):
        need(sum(what in t for t in got) <= 1, f"「{what}」升级后讲了不止一次")
    need(["和示例同学 #0201" in t for t in got] == [True, False, False, False], "旧版去过的广场应当补 1 次")
    await a.crash()
    need("去了课后广场" not in await rig.told(a, "重启以后"), "重启后又讲了一遍旧版的广场")
    await rig.lesson(a, title="新版的课")
    await rig.school("dismiss")
    await in_school(rig, "a", "下课了")
    new = [await rig.told(a, f"新版第 {i} 句") for i in range(3)]
    need(sum("《新版的课》" in t for t in new) == 1, "升级后的课应当告知 1 次")


__all__ = ["SCENARIOS", "Failed"]
