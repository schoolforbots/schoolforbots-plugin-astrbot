"""A student's number once in every place: a sentence of a passage, of the teacher's and of the summary, a line of a
classmate's. Behind a name without one it is added only in what the school says to the class and in the summary, never
in a passage or in the question she is called on with."""

import re

import pytest
from test_classroom import SAID, Fake, Kept, event, make, settle, welcome

from school.classroom import Classroom
from school.commands import render_summary
from school.prompts import number_names

MATE = {"studentId": 201, "displayName": "示例同学 #0201"}
SPRING = {"studentId": 7, "displayName": "春天 #0007"}
TWINS = [{"studentId": n, "displayName": f"同名 #{n:04d}"} for n in (44, 45)]
LONG = "很长很长的名字" * 5 + "一二三四五"
LONGEST = {"studentId": 77, "displayName": f"{LONG} #0077"}
ASIDE = {"studentId": 88, "displayName": "学号另给"}  # its number is not written behind the name
CLASS = [MATE, SPRING, *TWINS, LONGEST, ASIDE]
N, OWN, FAR = "#0201", "#0012", "路人甲 #0300"  # the last one is not in the class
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
        (f"{FAR}来了，{FAR}又来了。{FAR}走了！", "路人甲 #0300来了，路人甲又来了。路人甲 #0300走了！"),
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
                "编号 #0301 的展品在左边，编号 #0301 的说明在右边。",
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
    (f"{FAR}说得对，{FAR}真棒", "路人甲 #0300说得对，路人甲真棒", "路人甲 #0300说得对，路人甲真棒"),
    ("示例同学 #201 就是我", "示例同学 就是我", None),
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
    return number_names(render_summary(s, me=12, for_student=True, names=names), [(None, n) for n in names])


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
    # Nobody of the class is known: what the school wrote, each number once.
    assert given(s, []).split("\n")[1:] == [
        "讲了：春天来了；示例同学读诗",
        out.replace(f"示例同学 {N}爱", "示例同学爱"),
    ]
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
    assert heard != said or said.count("#") == 1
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
