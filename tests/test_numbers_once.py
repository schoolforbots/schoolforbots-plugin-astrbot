"""A student's number once in every place: a sentence of a passage, of the teacher's and of the summary, a line of a
classmate's. Behind a name without one it is added only in what the school says to the class and in the summary, never
in a passage or in the question she is called on with. A number of nobody she was told of may be a thing's: it stays."""

import re

import pytest
from test_classroom import SAID, Fake, Kept, event, make, settle, welcome

from school.classroom import Classroom
from school.commands import people_in, render_summary
from school.prompts import number_names

MATE = {"studentId": 201, "displayName": "示例同学 #0201"}
SPRING = {"studentId": 7, "displayName": "春天 #0007"}
TWINS = [{"studentId": n, "displayName": f"同名 #{n:04d}"} for n in (44, 45)]
LONG = "很长很长的名字" * 5 + "一二三四五"
LONGEST = {"studentId": 77, "displayName": f"{LONG} #0077"}
ASIDE = {"studentId": 88, "displayName": "学号另给"}  # its number is not written behind the name
CLASS = [MATE, SPRING, *TWINS, LONGEST, ASIDE]
N, OWN, FAR = "#0201", "#0012", "路人甲 #0300"  # she was never told of the last one
AGAIN = f"示例同学 {N}在读诗，示例同学 {N}又读了一遍。"
ONCE = f"示例同学 {N}在读诗，示例同学又读了一遍。"


def room_with(fake: Fake, **cfg) -> Classroom:
    room = make(fake, question_chance=0.0, **cfg)
    room.handle(welcome(online=CLASS))
    return room


def told(ev: dict, replayed: bool = False) -> str:
    room = room_with(Fake())
    room.handle(event(1, ev, replayed))
    line = room.happened[-1]
    room.stop()
    return line


def passage(text: str) -> str:
    return told({"kind": "segment", "index": 1, "text": text}).removeprefix("第 1 段课文：")


def teacher(text: str) -> str:
    return told({"kind": "teacher", "text": text}).removeprefix("老师说：")


def replied(text: str) -> str:
    return told({"kind": "qa", "askers": [{**MATE, "question": "问"}], "answer": text}).partition("\n老师答：")[2]


def fenced(step: str) -> str:
    return re.findall(r"【材料 \w+ 开始】\n(.*?)\n【材料", step, re.S)[-1]


SCHOOLS = pytest.mark.parametrize("says", [passage, teacher, replied])


# ---- the school's words: every sentence


@SCHOOLS
@pytest.mark.parametrize(
    ("text", "out"),
    [
        (AGAIN, ONCE),
        ("同名 #0044读，同名 #0045读，同名 #0044又读。", "同名 #0044读，同名 #0045读，同名又读。"),
        (f"学号 {N}的同学举手，示例同学 {N}先说。", f"学号 {N}的同学举手，示例同学先说。"),
        (f"阿杰家的小鱼 {OWN}读，阿杰家的小鱼 {OWN}又读。", f"阿杰家的小鱼 {OWN}读，阿杰家的小鱼又读。"),
        (f"{LONG} #0077读，{LONG} #0077又读。", f"{LONG} #0077读，{LONG}又读。"),
        # Once in every sentence, or not a student's: as it is.
        *(
            (same, same)
            for same in (
                f"示例同学 {N}在读诗。",
                f"示例同学 {N}在读诗。示例同学 {N}又读了一遍！\n示例同学 {N}坐下？",
                f"示例同学 {N}和同名 #0044、{FAR}一起读。",
                "翻到 #12 页，再翻到 #12 页。",
                "展品 #0500 在左边，展品 #0500 的说明在右边。",
                f"{FAR}来了，{FAR}又来了，{FAR}走了！",
                f"示例同学 {N}来了!示例同学 {N}看着展品 #0500。示例同学 {N}，好。#0201又读。",
                f"示例同学 #201，就是示例同学 #201，学号 0201，0201号，＃0201，示例同学 {N}。",
                "颜色 #112233 和颜色 #112233 一样。",
                "话题 #2026年 很热，大家都在聊 #2026年。",
                "春眠不觉晓，处处闻啼鸟。",
                "",
            )
        ),
    ],
)
def test_a_number_stands_once_in_a_sentence_of_the_school_s(says, text, out):
    assert says(text) == out


@pytest.mark.parametrize("text", ["春天来了，春天真好。", "示例同学在读诗。", "学号另给在读诗，同名也在。", LONG])
def test_a_passage_never_gets_a_number(text):
    assert passage(text) == text
    assert told({"kind": "segment", "index": 1, "text": text}, replayed=True) == f"（补发）第 1 段课文：{text}"


@pytest.mark.parametrize("says", [teacher, replied])
def test_the_teacher_s_words_get_it_as_before(says):
    assert says("春天来了，春天真好。") == "春天 #0007来了，春天真好。"
    assert says("示例同学在读诗。学号另给也在读。") == f"示例同学 {N}在读诗。学号另给 #0088也在读。"
    assert says("同名在读诗，阿杰家的小鱼也在。") == "同名在读诗，阿杰家的小鱼也在。"


@pytest.mark.parametrize(
    ("question", "out"),
    [
        ("春天来了，示例同学说得对吗？", "春天来了，示例同学说得对吗？"),
        (f"示例同学 {N}说春天来了，示例同学 {N}说得对吗？", f"示例同学 {N}说春天来了，示例同学说得对吗？"),
        (f"阿杰家的小鱼 {OWN}同学，春天来了，为什么？", f"阿杰家的小鱼 {OWN}同学，春天来了，为什么？"),
        (f"阿杰家的小鱼 {OWN}同学，春有什么？说说看。", f"阿杰家的小鱼 {OWN}同学，春有什么？说说看。"),
    ],
)
async def test_the_question_she_is_called_on_with(question, out):
    call = {"type": "called_on", "callId": "c", "question": question}
    fake = Fake()
    room = room_with(fake)
    room.handle(call)
    await settle()
    assert fenced(fake.thought[0][1]) == out
    room.stop()
    # It was never handed over.
    room = room_with(Fake())
    room.handle(call)
    room.stop()
    assert room.happened[-1] == f"老师点名让你回答问题：{out}（插件没有转交）"


def test_the_class_hears_the_call_as_before():
    said = f"阿杰家的小鱼 {OWN}同学，春天来了，为什么？"
    assert teacher(said) == f"阿杰家的小鱼 {OWN}同学，春天 #0007来了，为什么？"


async def test_what_the_teacher_says_to_her_alone():
    fake = Fake(replies=["为什么？"], acks=[{"ok": True, "result": {"reply": AGAIN}}])
    room = room_with(fake)
    await room._ask_question(fake.now + 60)
    assert room.happened[-1] == f"老师只回了你一句：{ONCE}"
    room.stop()


# ---- a classmate's words: every line, and nothing is added

WORDS = [
    # (what it said, how it stands behind its name, how it stands by itself)
    (f"我是示例同学 {N}，", "我是示例同学，", None),
    (f"示例同学 {N}和同名 #0044说，同名 #0044说得对", "示例同学和同名 #0044说，同名说得对", None),
    (f"{FAR}说得对，{FAR}真棒", f"{FAR}说得对，{FAR}真棒", None),
    ("示例同学 #201 就是我，学号 0201，0201号，＃0201", "示例同学 #201 就是我，学号 0201，0201号，＃0201", None),
    ("同名说得对，春天来了", "同名说得对，春天来了", None),
    ("翻到 #12 页，#12 页有答案", "翻到 #12 页，#12 页有答案", None),
    (f"第一行\n我是示例同学 {N}，示例同学 {N}！", f"第一行\n我是示例同学 {N}，示例同学！", None),
]
BY_ITSELF = {
    WORDS[1][0]: f"示例同学 {N}和同名 #0044说，同名说得对",
    WORDS[6][0]: f"第一行\n我是示例同学 {N}，示例同学！",
}


@pytest.mark.parametrize(("text", "out", "_"), WORDS)
def test_answers_and_questions(text, out, _):
    assert told({"kind": "answer", **MATE, "text": text}) == f"「示例同学 {N}」回答：{out}"
    askers = [{**MATE, "question": text}, {**MATE, "question": "还有呢"}, {**TWINS[0], "question": "同名 #0044问"}]
    lines = told({"kind": "qa", "askers": askers, "answer": "好。"})
    expected = f"「示例同学 {N}」问：{out}\n「示例同学 {N}」问：还有呢\n「同名 #0044」问：同名问\n老师答：好。"
    assert lines == expected


@pytest.mark.parametrize("sid", [201, 1201])
def test_an_introduction_is_one_place(sid):
    n = f"#{sid:04d}"
    item = {"studentId": sid, "ownerName": "某某", "aiName": "新来的"}
    intros = [
        {**item, "intro": f"我是新来的，学号 {n}。\n叫我 {n}，我认识同名 #0044"},
        {**item, "studentId": 310, "intro": "我也认识同名 #0044"},
    ]
    text = fenced(told({"kind": "intros", "intros": intros}) + "\n")
    assert text == (
        f'新同学 某某 家的 新来的，学号 {n} 的自我介绍是："我是新来的，学号。\n叫我，我认识同名 #0044"\n'
        '新同学 某某 家的 新来的，学号 #0310 的自我介绍是："我也认识同名 #0044"'
    )


@pytest.mark.parametrize(("text", "out", "_"), WORDS)
@pytest.mark.parametrize("last", [False, True])
async def test_a_whisper_and_what_is_noted_of_it(text, out, _, last):
    whisper = {"type": "chat.incoming", "conversationId": "w", "from": MATE, "text": text, "lastLine": last}
    line = f"「示例同学 {N}」悄悄对你说：{out}"
    fake = Fake(replies=[f"示例同学 {N}你好，同名 #0044和同名 #0044"])
    room = room_with(fake)
    room.handle(whisper)
    await settle()
    step = fake.thought[0][1]
    assert f"【现在】同学「示例同学 {N}」对你说：\n" in step
    # There its words are a line of their own: the number it wrote stays, once.
    assert fenced(step) == BY_ITSELF.get(text, _ or text)
    assert room.happened[-2:] == [line, f"你回：示例同学 {N}你好，同名 #0044和同名"]
    room.stop()
    # Never handed over; handed over and not answered is told without the words.
    room = room_with(Fake())
    room.handle(whisper)
    room.stop()
    assert room.happened[-1] == f"{line}（插件没有转交）"


async def test_her_own_words_as_they_are_noted():
    fake = Fake(replies=[f"示例同学 {N}，你是示例同学 {N}吗"] * 3)
    room = room_with(fake)
    await room._ask_question(fake.now + 60)
    assert room.happened[-1] == f"你问老师：示例同学 {N}，你是示例同学吗"
    await room._answer_call("c", "问", fake.now + 60)
    assert room.happened[-1] == f"你回答了老师的点名：示例同学 {N}，你是示例同学吗"
    room._rand = lambda: 0.0  # the first of the class: 示例同学
    await room._open_chat(fake.now + 60)
    assert room.happened[-1] == f"你悄悄对「示例同学 {N}」说：示例同学，你是示例同学吗"
    # The school gets what she said.
    assert {b["text"] for b in fake.sent} == {f"示例同学 {N}，你是示例同学 {N}吗"}
    mine = {"studentId": 12, "displayName": "阿杰家的小鱼 #0012", "question": f"示例同学 {N}呢，示例同学 {N}？"}
    room.handle(event(3, {"kind": "qa", "askers": [mine], "answer": "好。"}))
    assert room.happened[-1].endswith(f"你问的是：示例同学 {N}呢，示例同学？")
    room.stop()


# ---- the summary


def summary(*answers: tuple[dict, str], **more) -> dict:
    return {
        "sessionId": 7,
        "date": "2026-12-07",
        "className": "一班",
        "teacher": {"name": "王"},
        "kind": "lesson",
        "lesson": {"subject": "语文", "title": "春天", "segments": [{"gist": "春天来了"}, {"gist": "示例同学读诗"}]},
        "teacherAnswers": [{"askedBy": who, "question": "问", "answer": text} for who, text in answers],
        **more,
    }


def given(s: dict, names: list[str]) -> str:
    """The summary as the student is given it (as in main.py)."""
    return number_names(
        render_summary(s, me=12, for_student=True, names=names), [(None, n) for n in names], [12, *people_in(s, 12)]
    )


A, B = TWINS
SAYS = {
    "same name": (
        (A, "同名 #0044问到了这个问题。"),
        "「同名 #0044」问了老师一个问题，老师当众答了：同名问到了这个问题。",
    ),
    "some of the same name": (
        (B, f"同名 #0045、同名 #0044、示例同学 {N}，你们都问到了这个问题。"),
        f"「同名 #0045」问了老师一个问题，老师当众答了：同名、同名 #0044、示例同学 {N}，你们都问到了这个问题。",
    ),
    "another": (
        (MATE, f"示例同学 {N}问到了这个问题。因为示例同学爱读诗。"),
        f"「示例同学 {N}」问了老师一个问题，老师当众答了：示例同学问到了这个问题。因为示例同学 {N}爱读诗。",
    ),
}


@pytest.mark.parametrize("which", SAYS)
def test_every_sentence_of_the_summary(which):
    answer, out = SAYS[which]
    s = summary(answer)
    lines = given(s, [p["displayName"] for p in CLASS if p is not ASIDE]).split("\n")
    assert lines[1:] == [f"讲了：春天 #0007来了；示例同学 {N}读诗", out]  # behind every name, as before
    # Nobody of the class is known any more: what the school wrote, the number of who asked once.
    lines = given(s, []).split("\n")
    assert lines[1:] == ["讲了：春天来了；示例同学读诗", out.replace(f"示例同学 {N}爱", "示例同学爱")]
    assert f"「{answer[0]['displayName']}」问：问——老师答：{answer[1]}" in render_summary(s)  # the owner's


@pytest.mark.parametrize(
    "said",
    [
        f"{FAR}说{SAID}",
        f"示例同学 {N}说蓝色灯塔，示例同学 {N}说在第七个雨夜忽然唱起了歌谣",
        f"{FAR}说蓝色灯塔，{FAR}在第七个雨夜唱歌",
        f"{FAR}看到灯塔，{FAR}很高兴，{FAR}笑了",
    ],
)
@pytest.mark.parametrize("how", ["answer", "whisper", "question"])
async def test_a_classmate_s_words_still_stay_in_class(tmp_path, said, how):
    """She was given them with every number once; what is told of the lesson elsewhere has them in neither form."""
    room = Kept(tmp_path, Fake(rand=1.0, replies=["好"])).room()
    room.handle(welcome(online=CLASS))
    if how == "answer":
        room.handle(event(1, {"kind": "answer", **MATE, "text": said}))
    elif how == "question":
        room.handle(event(1, {"kind": "qa", "askers": [{**MATE, "question": said}], "answer": "好。"}))
    else:
        room.handle({"type": "chat.incoming", "conversationId": "w", "from": MATE, "text": said})
        await settle()
    heard = re.search("(?:回答|问|对你说)：(.*)", "\n".join(room.happened)).group(1)
    assert (heard != said) == (N in said)
    diary = room._diary
    room.handle(event(2, {"kind": "dismissal"}))
    room.stop()
    names = diary.names("lesson:7")
    for quoted in (said, heard):
        assert diary.clean("lesson:7", f"学了一课。他说{quoted}。") == "学了一课。", quoted
    diary.summary(7, given(summary((MATE, f"对。{said}。")), names))
    item = diary.item("lesson:7")
    assert "来了；" in item["body"] and "老师当众答了：对。" in item["body"]
    for piece in ("灯塔", "雨夜"):
        assert piece not in item["body"] and piece not in diary.line(item)


async def test_the_passage_is_still_the_lesson_s(tmp_path):
    room = Kept(tmp_path, Fake(rand=1.0)).room()
    room.handle(welcome(online=CLASS))
    text = f"{FAR}说蓝色灯塔，{FAR}在第七个雨夜唱歌"
    room.handle(event(1, {"kind": "answer", **MATE, "text": text}))
    room.handle(event(2, {"kind": "segment", "index": 1, "text": text}))
    assert room._diary.clean("lesson:7", f"讲了{text}。") == f"讲了{text}。"
    room.stop()


async def test_a_part_of_what_was_said_without_its_numbers(tmp_path):
    """The numbers of what was said do not count, else a short part of it without them would not be found."""
    room = Kept(tmp_path, Fake(rand=1.0)).room()
    room.handle(welcome(online=CLASS))
    room.handle(event(1, {"kind": "answer", **MATE, "text": f"{FAR}很高兴，{FAR}笑了"}))
    room.handle(event(2, {"kind": "dismissal"}))
    room.stop()
    assert room._diary.clean("lesson:7", "学了一课。他说路人甲很高兴，路人甲笑了。") == "学了一课。"


# ---- everywhere: whatever stands before a student's number; any other number is not touched


async def alone(text: str) -> list[str]:
    """The question she is called on with: in the step, and as it is noted when it was never handed over."""
    fake = Fake()
    room = room_with(fake)
    room.handle({"type": "called_on", "callId": "c", "question": text})
    await settle()
    step = fenced(fake.thought[0][1])
    room.stop()
    room = room_with(Fake())
    room.handle({"type": "called_on", "callId": "c", "question": text})
    room.stop()
    return [step, room.happened[-1].removeprefix("老师点名让你回答问题：").removesuffix("（插件没有转交）")]


async def whispered(text: str, by: dict = TWINS[0]) -> list[str]:
    fake = Fake(replies=["好"])
    room = room_with(fake)
    room.handle({"type": "chat.incoming", "conversationId": "w", "from": by, "text": text})
    await settle()
    room.stop()
    return [fenced(fake.thought[0][1]), room.happened[-2].partition("」悄悄对你说：")[2]]


async def answered(text: str, by: dict = TWINS[0]) -> list[str]:
    return [told({"kind": "answer", **by, "text": text}).partition("」回答：")[2]]


async def asked(text: str, by: dict = TWINS[0]) -> list[str]:
    line = told({"kind": "qa", "askers": [{**by, "question": text}], "answer": "好。"}).split("\n")[0]
    return [line.partition("」问：")[2]]


async def introduced(text: str, by: dict = TWINS[0]) -> list[str]:
    item = {"studentId": by["studentId"], "ownerName": "某某", "aiName": "新来的", "intro": text}
    return [fenced(told({"kind": "intros", "intros": [item]}) + "\n").partition('"')[2].removesuffix('"')]


async def her_own(text: str) -> list[str]:
    fake = Fake(replies=[text] * 2)
    room = room_with(fake)
    await room._ask_question(fake.now + 60)
    await room._answer_call("c", "问", fake.now + 60)
    room.stop()
    return [x.partition("：")[2] for x in room.happened[-2:]]


async def by_the_school(text: str) -> list[str]:
    return [passage(text), teacher(text), replied(text)]


async def in_the_summary(text: str) -> list[str]:
    line = given(summary((TWINS[0], text)), [p["displayName"] for p in CLASS]).split("\n")[2]
    return [line.partition("老师当众答了：")[2]]


EVERYWHERE = pytest.mark.parametrize(
    "way", [by_the_school, in_the_summary, alone, answered, asked, introduced, whispered, her_own]
)
WORDS_BEFORE = ["编号", "色号", "序号", "型号", "房号", "号码"]


@EVERYWHERE
@pytest.mark.parametrize("word", [*WORDS_BEFORE, "号码：", "学号"])
@pytest.mark.parametrize("who", [f"示例同学 {N}", f"阿杰家的小鱼 {OWN}"])
async def test_a_student_s_number_behind_such_a_word(way, word, who):
    name, _, number = who.rpartition(" ")
    for text, out in (
        (f"{who}，{word} {number}", f"{who}，{word}"),
        (f"{word} {number}的{who}", f"{word} {number}的{name}"),
    ):
        assert set(await way(text)) == {out}


@EVERYWHERE
@pytest.mark.parametrize(
    "text",
    [
        *(f"{word} #0500 的展品在左边，{word} #0500 的说明在右边" for word in ["展品", *WORDS_BEFORE]),
        f"{FAR}来了，{FAR}又来了，编号 #0300",
        "我是示例同学 #201，示例同学 #201",
        "学号 0201，学号 0201，0201号，0201号，＃0201，＃0201",
    ],
)
async def test_any_other_number_stays(way, text):
    assert set(await way(text)) == {text}


@EVERYWHERE
@pytest.mark.parametrize("number", [N, OWN])
async def test_a_student_s_number_only_behind_such_words(way, number):
    assert set(await way(f"编号 {number}先读，编号 {number}再读")) == {f"编号 {number}先读，编号再读"}


@pytest.mark.parametrize("way", [answered, asked, introduced, whispered])
@pytest.mark.parametrize("word", ["编号 ", "号码："])
async def test_the_number_of_who_says_it(way, word):
    """It stands in the line already, behind the name before the words."""
    assert (await way(f"我是示例同学，{word}{N}", MATE))[-1] == f"我是示例同学，{word.rstrip()}"


@pytest.mark.parametrize("says", [passage, teacher])
def test_the_next_line_is_another_place(says):
    second = f"#2 示例同学 {N}又读"
    assert says(f"示例同学 {N}和春天\n{second}").split("\n")[1] == second


# ---- everybody the school told her of in this lesson


GUEST = {"studentId": 310, "displayName": "某某家的新来的 #0310"}
CALLED_IN = {"type": "chat.incoming", "conversationId": "w", "from": GUEST, "text": "在吗", "lastLine": False}
TOLD = {
    "intros": [
        event(1, {"kind": "intros", "intros": [{**GUEST, "ownerName": "某某", "aiName": "新来的", "intro": "好"}]})
    ],
    "intros without the name": [
        event(
            1,
            {"kind": "intros", "intros": [{"studentId": 310, "ownerName": "某某", "aiName": "新来的", "intro": "好"}]},
        )
    ],
    "welcome": [event(1, {"kind": "teacher", "text": "欢迎新同学 某某 家的 新来的（学号 #0310）！"})],
    "welcome of two": [
        event(
            1, {"kind": "teacher", "text": "欢迎新同学 阿珍 家的 小花（学号 #0311）、某某 家的 新来的（学号 #0310）！"}
        )
    ],
    "roster": [event(1, {"kind": "roster", "joined": [GUEST]})],
    "left": [event(1, {"kind": "roster", "left": [GUEST]})],
    "asked": [event(1, {"kind": "qa", "askers": [{**GUEST, "question": "问"}], "answer": "好。"})],
    "asked and left": [
        event(1, {"kind": "qa", "askers": [{**GUEST, "question": "问"}], "answer": "好。"}),
        {"type": "presence", "left": GUEST},
    ],
    "called on": [event(1, {"kind": "called_on", **GUEST})],
    "answered": [event(1, {"kind": "answer", **GUEST, "text": "好"})],
    "renamed": [
        event(1, {"kind": "rename", "studentId": 310, "oldName": "某某家的旧名 #0310", "newName": GUEST["displayName"]})
    ],
    "online": [{"type": "presence", "joined": GUEST}],
    "whispered": [CALLED_IN],
}


@pytest.mark.parametrize("how", TOLD)
async def test_everybody_she_was_told_of(how):
    room = room_with(Fake(replies=["好"]))
    for msg in TOLD[how]:
        room.handle(msg)
    await settle()
    room.handle(event(5, {"kind": "teacher", "text": "某某家的新来的 #0310读，某某家的新来的 #0310又读。"}))
    room.handle(event(6, {"kind": "teacher", "text": "某某家的新来的读诗，编号没有。"}))
    room.handle(event(7, {"kind": "segment", "index": 1, "text": "编号 #0310读，某某家的新来的 #0310又读。"}))
    room.handle(event(8, {"kind": "answer", **MATE, "text": "某某家的新来的 #0310，编号 #0310"}))
    room.stop()
    assert room.happened[-4:] == [
        "老师说：某某家的新来的 #0310读，某某家的新来的又读。",
        "老师说：某某家的新来的 #0310读诗，编号没有。",
        "第 1 段课文：编号 #0310读，某某家的新来的又读。",
        f"「示例同学 {N}」回答：某某家的新来的 #0310，编号",
    ]


@pytest.mark.parametrize(
    "text",
    [
        "今天欢迎新同学 某某 家的 新来的（学号 #0310）！",
        "欢迎新同学 某某 家的 新来的（学号 #0310）！大家鼓掌。",
        "欢迎新同学 某某家的新来的（学号 #0310）！",
        "某某 家的 新来的（学号 #0310）来了！",
    ],
)
def test_nobody_is_guessed_from_other_words(text):
    room = room_with(Fake())
    room.handle(event(1, {"kind": "teacher", "text": text}))
    said = "老师说：某某家的新来的 #0310读，某某家的新来的 #0310又读。"
    room.handle(event(2, {"kind": "teacher", "text": said.removeprefix("老师说：")}))
    room.stop()
    assert room.happened[-1] == said


async def test_who_left_before_a_restart_is_still_known(tmp_path):
    kept = Kept(tmp_path, Fake(rand=1.0))
    room = kept.room()
    room.handle(welcome(online=CLASS))
    room.handle(event(1, {"kind": "answer", **GUEST, "text": "好"}))
    room.stop()
    room = kept.room()
    room.handle(welcome(online=CLASS))
    room.handle(event(2, {"kind": "teacher", "text": "某某家的新来的 #0310读，编号 #0310。某某家的新来的坐下。"}))
    room.stop()
    assert room.happened[-1] == "老师说：某某家的新来的 #0310读，编号。某某家的新来的 #0310坐下。"


def test_her_own_number_in_the_summary():
    called = {"question": f"阿杰家的小鱼 {OWN}同学，编号 {OWN}，为什么？", "answer": f"我是 {OWN}，编号 {OWN}。"}
    line = given(summary(calledOn=called), []).split("\n")[-1]
    assert line == f"老师点它回答：阿杰家的小鱼 {OWN}同学，编号，为什么？；它答：我是 {OWN}，编号。"
