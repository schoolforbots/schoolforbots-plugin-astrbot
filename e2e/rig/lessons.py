"""A whole lesson given by one command, in real time (`rig.py desk teach ...`), with a mark in everything the school
says, and what became of each mark: when it reached the student's model, how often, in which conversation
(`rig.py desk marks`). It only counts what the pretend school and the pretend model wrote down; whether that is right is
for the tester to say."""

from __future__ import annotations

import asyncio
import json
import time
from typing import Any

import look
from kit import RIG, Failed, Instance, Rig, until

KEPT = RIG / "lessons.json"  # the lessons given by `teach`, and how many marks have been handed out
PLANTED = {  # one word in the history of each conversation of each student: tells which one a request belongs to
    "a": {"class": "松针邮筒", "owner": "海盐口哨"},
    "b": {"class": "竹叶信箱", "owner": "薄荷铃铛"},
}
KINDS = {
    # every: from one passage to the next; answers: after a passage; tail: from the last thing taught to the end
    "standard": {"every": 62.0, "answers": 25.0, "tail": 23.0},
    "simple": {"every": 90.0, "answers": None, "tail": 90.0},
    "study": {"minutes": 30.0, "lines": (1.0, 12.0)},
}
OPTIONS = {
    "student": "哪名学生上：a、b 或 ab，默认 a",
    "third": "第 2 段以后多少秒讲第 3 段（默认和别的段一样）",
    "end": "最后一段课文以后多少秒下课；写了它，最后一段就没有答疑",
    "summary": "下课以后多少秒小结到（默认 10），no 是一直不来",
    "push": "no：小结不推送，只能去取",
    "home": "下课以后多少秒学校断开连接（默认 60，小结更晚就等小结到了以后 30 秒）",
    "cut": "yes：到时候像断网一样断开，不说再见",
    "others": "yes：第 2 段的答疑以后，另有老师说的话、点名别人、同学的回答、新同学介绍、改名和进出班级",
    "questions": "这节课能提问几次",
    "online": "no：没有别的同学在线",
    "timetable": "课表上这节课有几分钟（默认够长，不会拖堂）",
}


def kept() -> dict:
    return json.loads(KEPT.read_text(encoding="utf-8")) if KEPT.exists() else {"marks": 0, "lessons": []}


def keep(data: dict) -> None:
    KEPT.write_text(json.dumps(data, ensure_ascii=False), encoding="utf-8")


def over(data: dict) -> dict:
    """What comes to her from now on belongs to another lesson."""
    for r in data["lessons"][-1:]:
        r.setdefault("to", time.time())
    return data


def options(args: list[str]) -> dict[str, str]:
    got = dict(x.split("=", 1) if "=" in x else (x, "") for x in args)
    bad = [k for k in got if k not in OPTIONS]
    if bad:
        raise Failed(f"没有这个选项：{'、'.join(bad)}。有：\n" + "\n".join(f"  {k}=  {v}" for k, v in OPTIONS.items()))
    return got


class Lesson:
    """Says things in class, each with a mark that stands nowhere else, and writes down when."""

    def __init__(self, rig: Rig, kind: str, students: str) -> None:
        self.rig = rig
        self.data = over(kept())
        self.record: dict[str, Any] = {"kind": kind, "students": students, "marks": [], "begun": time.time()}
        self.data["lessons"].append(self.record)

    def number(self) -> int:
        self.data["marks"] += 1
        return self.data["marks"]

    def write(self) -> None:
        keep(self.data)

    def sent(self, word: str, what: str, at: float) -> None:
        self.record["marks"].append({"word": word, "what": what, "at": at})
        self.write()
        print(f"  {look.clock(at)}  {what}：{word}", flush=True)

    async def say(self, what: str, event: Any) -> float:
        """`event(word)` is what the school says with it."""
        word = f"标记{self.number():04d}"
        at = time.time()
        await self.rig.school("event", event=event(word))
        self.sent(word, what, at)
        return at

    async def passage(self, n: int) -> float:
        return await self.say(
            f"第 {n} 段课文", lambda w: {"kind": "segment", "index": n, "text": f"这一段讲的是{w}，请记住它。"}
        )

    async def answers(self, n: int) -> None:
        """Three within two seconds."""
        who = {"studentId": 201, "displayName": "示例同学 #0201", "question": "这里是什么意思？"}
        for i in range(1, 4):
            if i > 1:
                await asyncio.sleep(0.8)
            await self.say(
                f"第 {n} 段的答疑 {i}", lambda w: {"kind": "qa", "askers": [who], "answer": f"这个问题的答案是{w}。"}
            )

    async def teacher(self, what: str = "老师说的话") -> None:
        await self.say(what, lambda w: {"kind": "teacher", "text": f"大家看黑板上的{w}。"})

    async def others(self) -> None:
        """What nobody wakes her for. Everyone in it is another classmate, known by the name."""

        def someone(what: str) -> tuple[str, dict]:
            n = self.number()
            name = f"{what}同学{n:04d}"
            return name, {"studentId": 4000 + n, "displayName": f"{name} #{4000 + n:04d}"}

        await self.teacher()
        for what, event in (
            ("点名", lambda who, _: {"kind": "called_on", **who}),
            ("新来", lambda who, _: {"kind": "roster", "joined": [who], "left": []}),
            ("离开", lambda who, _: {"kind": "roster", "joined": [], "left": [who]}),
            (
                "介绍",
                lambda who, name: {
                    "kind": "intros",
                    "intros": [
                        {"ownerName": "某某", "aiName": name, "studentId": who["studentId"], "intro": "我喜欢拼图。"}
                    ],
                },
            ),
            (
                "改名",
                lambda who, _: {
                    "kind": "rename",
                    "studentId": who["studentId"],
                    "oldName": f"原来的名字 #{who['studentId']:04d}",
                    "newName": who["displayName"],
                },
            ),
        ):
            name, who = someone(what)
            at = time.time()
            await self.rig.school("event", event=event(who, name))
            self.sent(name, {"点名": "点名别人", "新来": "进班级", "离开": "出班级"}.get(what, what), at)
        name, who = someone("回答")
        await self.say("同学的回答", lambda w: {"kind": "answer", **who, "text": f"我觉得是{w}。"})
        self.sent(name, "回答的同学", time.time())


async def teach(rig: Rig, kind: str, args: list[str]) -> None:
    if kind not in KINDS:
        raise Failed(f"没有这种课：{kind}。有：standard（标准课）、simple（简化课）、study（自习课）")
    o, plan = options(args), KINDS[kind]
    students = [getattr(rig, s) for s in o.get("student", "a")]
    if (await rig.school("state"))["lesson"]:
        raise Failed('上一节课还没结束：先 desk school \'{"op":"dismiss"}\'')
    x = Lesson(rig, kind, o.get("student", "a"))
    summary = None if o.get("summary") == "no" else float(o.get("summary") or 10)
    home = float(o.get("home") or (60 if summary is None or summary <= 30 else summary + 30))
    title, gist = f"测试课{x.number():04d}", f"标记{x.number():04d}"
    long = float(o.get("timetable") or 60)
    body = {"kind": "study" if kind == "study" else "lesson", "grace": 60, "minutes": long, "gist": f"讲到了{gist}"}
    if "questions" in o:
        body["questions"] = int(o["questions"])
    if o.get("online") == "no":
        body["online"] = []
    x.record |= {"id": int(time.time()), "title": title}
    await rig.school("lesson", id=x.record["id"], title=title, **body)
    print(f"《{title}》，{kind}，学生 {o.get('student', 'a')}", flush=True)
    await asyncio.gather(*(s.go() for s in students))
    for s in students:
        try:
            await rig.online(s, "class", 60)
        except Failed:
            print(f"  {s.student} 60 秒没有进教室，课照常上", flush=True)
    await asyncio.sleep(2)
    start = time.time()
    x.write()

    async def at(seconds: float) -> None:
        await asyncio.sleep(max(0.0, start + seconds - time.time()))

    if kind == "study":
        for minute in plan["lines"]:
            await at(60 * minute)
            await x.teacher(f"第 {minute:.0f} 分钟老师说的话")
        await at(60 * plan["minutes"])
    else:
        when = 0.0
        for n in range(1, 6):
            await at(when)
            said = await x.passage(n) - start
            tail = plan["tail"]
            if n == 5 and "end" in o:
                tail = float(o["end"])
            elif plan["answers"]:
                await at(when + plan["answers"])
                await x.answers(n)
                said = time.time() - start
                if n == 2 and o.get("others") == "yes":
                    await at(when + 42)
                    await x.others()
            elif n == 2 and o.get("others") == "yes":
                await at(when + 30)
                await x.others()
            when += float(o["third"]) if n == 2 and "third" in o else plan["every"]
        await at(said + tail)
    ended = time.time()
    await rig.school("dismissal")
    print(f"  {look.clock(ended)}  下课", flush=True)

    async def bring() -> None:
        if summary is not None:
            await asyncio.sleep(max(0.0, ended + summary - time.time()))
            now = time.time()
            await rig.school("summary", push=o.get("push") != "no")
            x.sent(gist, "课后小结" if o.get("push") != "no" else "课后小结（只能去取）", now)

    async def leave() -> None:
        await asyncio.sleep(max(0.0, ended + home - time.time()))
        await rig.school("send_home", cut=o.get("cut") == "yes")
        print(f"  {look.clock(time.time())}  学校断开了连接", flush=True)

    await asyncio.gather(bring(), leave())
    # Then until nothing more is on its way: the last message may wait two minutes for a summary.
    quiet = ended + max(150 if summary is None or summary > 120 else 0, summary or 0, home) + 20
    await asyncio.sleep(max(0.0, quiet - time.time()))
    if summary is not None and o.get("push") == "no":  # the plugin has to come and get it
        while time.time() < ended + max(summary, home) + 200:
            seen = await look.requests(rig)
            if all(any(gist in r["new"] for r in seen if r["student"] == s.student and r["school"]) for s in students):
                break
            await asyncio.sleep(5)
    await rig.settled()
    await marks(rig, [])


async def marks(rig: Rig, args: list[str]) -> None:
    """What became of the marks of the last lesson (or of the one with this title)."""
    lessons = [r for r in kept()["lessons"] if not args or r.get("title") == args[0]]
    if not lessons:
        raise Failed("还没有用 teach 上过课")
    r = lessons[-1]
    seen = await look.requests(rig)
    for s in r["students"]:
        for line in table(r, [x for x in seen if x["student"] == s and x["school"]], s):
            print(line, flush=True)


def table(record: dict, seen: list[dict], student: str) -> list[str]:
    """`seen`: this student's requests in the school conversation, as `look.requests` gives them."""
    end = record.get("to") or float("inf")
    mine = [x for x in seen if record["begun"] <= x["ts"] <= end and x["place"] == "class"]
    out = [
        f"学生 {student}，《{record.get('title')}》：上课会话里从进教室到最后一步有 {len(mine)} 次模型请求",
        "  请求：" + ("、".join(f"{x['request']} {x['scene']}{'' if x['ok'] else '（没成）'}" for x in mine) or "没有"),
        "  标记 | 是什么 | 学校发出 | 第一次到模型 | 隔了几秒 | 新附在几次请求里 | 最后一次请求里有几处",
    ]
    last = mine[-1]["whole"] if mine else ""
    for m in record["marks"]:
        new = [x for x in mine if m["word"] in x["new"]]
        first = f"{new[0]['request']} {look.clock(new[0]['ts'])}" if new else "没有"
        late = f"{new[0]['ts'] - m['at']:.1f}" if new else "-"
        cells = [m["word"], m["what"], look.clock(m["at"]), first, late, str(len(new)), str(last.count(m["word"]))]
        out.append("  " + " | ".join(cells))
    out.append(f"  新附的文字里“下课了。”共 {sum(x['new'].count('下课了。') for x in mine)} 处")
    return out


async def plant(rig: Rig, x: Instance) -> None:
    """One word into the history of the class conversation (by a short lesson, whose last message it answers with that
    word: nobody hears it), and one into the owner's chat, which is told of that lesson on the way."""
    words = PLANTED[x.student]
    if (await rig.school("state"))["lesson"]:
        raise Failed("上课的时候不能放：先下课")
    keep(over(kept()))
    title = f"放标记的课{int(time.time()) % 10000:04d}"
    await rig.model(student=x.student, scenes=["class-summary"], reply=f"我心里记着{words['class']}。", times=1)
    await rig.lesson(x, title=title, grace=60)
    await rig.school("event", event={"kind": "segment", "index": 1, "text": "今天先认识一下教室。"})
    await asyncio.sleep(12)
    await rig.school("dismiss")
    cid = await until("学校的对话", x.school_cid, 20)
    await until("标记进了上课会话的历史", lambda: words["class"] in x.history(cid), 60)
    await x.say(f"我们的暗号是{words['owner']}。")
    await rig.settled(x.student)
    print(f"{x.student}：上课会话的历史里是“{words['class']}”，家长私聊的历史里是“{words['owner']}”")
