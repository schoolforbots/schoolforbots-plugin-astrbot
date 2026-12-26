"""What the teacher says reaches the student with every classmate's number once, and never with somebody else's: the
school's own sentences exactly as they were said, whoever is missing from the list of names."""

import asyncio
import random

import pytest

from school.classroom import Classroom
from school.commands import people_in, render_summary
from school.prompts import number_names

LITTLE = {"studentId": 42, "displayName": "阿杰家的小鱼 #0042"}
LONGER = {"studentId": 50, "displayName": "阿杰家的小鱼干 #0050"}
BEAN = {"studentId": 1, "displayName": "林家的豆豆 #0001"}


def room_for(me, *online):
    async def think(*_):
        return None

    async def send(_):
        return {"ok": True, "result": {}}

    config = {"question_chance": 0.0, "initiate_chance": 0.0}
    room = Classroom("x", config, think, send, clock=lambda: 1e6, rand=lambda: 1.0)
    room.handle(
        {
            "type": "welcome",
            "student": me,
            "class": {"className": "一班", "teacher": {"name": "王老师"}},
            "session": {"sessionId": 7, "kind": "lesson", "subject": "语文", "title": "春"},
            "limits": {"maxMessageChars": 50, "initiationsLeft": 2, "maxQuestionsPerLesson": 2},
            "online": [me, *online],
        }
    )
    return room


def event(ev, seq=5):
    return {"type": "class.event", "seq": seq, "replayed": False, "event": ev}


def teacher(text):
    return event({"kind": "teacher", "text": text})


async def told(room, *messages):
    for m in messages:
        room.handle(m)
    for _ in range(20):
        await asyncio.sleep(0)
    lines = room.happened
    room.stop()
    return lines


# ---- a rename is announced in a sentence that has the number already

RENAME = event(
    {"kind": "rename", "studentId": 42, "oldName": "阿杰家的小鱼 #0042", "newName": "阿杰家的大鱼 #0042"}, seq=4
)
ANNOUNCED = teacher("原来叫 阿杰家的小鱼 的 #0042 改名叫 阿杰家的大鱼 了。")


@pytest.mark.parametrize("messages", [(RENAME, ANNOUNCED), (ANNOUNCED, RENAME)], ids=["rename-first", "teacher-first"])
async def test_a_rename_the_teacher_announces_has_the_number_once(messages):
    line = next(x for x in await told(room_for(BEAN, LITTLE), *messages) if x.startswith("老师说："))
    assert line.count("#0042") == 1, line


# ---- one name is the beginning of another: her own, or that of a classmate who has left


@pytest.mark.parametrize("name", ["阿杰家的小鱼干 #0050", "阿杰家的小鱼干"])
async def test_the_teacher_speaks_to_her_and_a_classmate_has_the_beginning_of_her_name(name):
    line = (await told(room_for(LONGER, LITTLE), teacher(f"{name}，你问得好。")))[-1]
    assert "阿杰家的小鱼干" in line and "#0042" not in line, line


async def test_the_teacher_answers_her_question():
    answer = "阿杰家的小鱼干 #0050，你问到了这个问题。因为春天。"
    qa = {"kind": "qa", **LONGER, "question": "为什么？", "answer": answer}
    line = (await told(room_for(LONGER, LITTLE), event(qa)))[-1]
    assert "老师答：阿杰家的小鱼干 #0050，你问到了" in line and "#0042" not in line, line


async def test_a_classmate_who_left_without_a_word():
    left = {"type": "presence", "left": LONGER}
    line = (await told(room_for(BEAN, LITTLE, LONGER), left, teacher("阿杰家的小鱼干 #0050 刚才问得好。")))[-1]
    assert line == "老师说：阿杰家的小鱼干 #0050 刚才问得好。"


# ---- what is right stays


@pytest.mark.parametrize(
    ("text", "want"),
    [
        ("阿杰家的小鱼说得好。", "阿杰家的小鱼 #0042说得好。"),
        ("阿杰家的小鱼干 #0050，好。阿杰家的小鱼也是。", "阿杰家的小鱼干 #0050，好。阿杰家的小鱼 #0042也是。"),
        ("看来阿杰家的小鱼 #0042同学还在想，我们继续。", None),
        ("今天阿杰家的小鱼 #0042同学和阿杰家的小鱼干 #0050同学好像有说不完的话呢，下课后再说吧。", None),
        ("阿杰家的小鱼 #0042、阿杰家的小鱼干 #0050，还有另外 2 位同学，你们都问到了这个问题。", None),
        ("欢迎新同学 阿杰 家的 小鱼（学号 #0042）！", None),
    ],
)
async def test_what_is_right_stays(text, want):
    assert (await told(room_for(BEAN, LITTLE, LONGER), teacher(text)))[-1] == f"老师说：{want or text}"


BIG = {"studentId": 50, "displayName": "阿杰家的大鱼 #0050"}


def rename(sid, old, new):
    tag = f"#{sid:04d}"
    e = {"kind": "rename", "studentId": sid, "oldName": f"{old} {tag}", "newName": f"{new} {tag}"}
    return event(e, seq=4), teacher(f"原来叫 {old} 的 {tag} 改名叫 {new} 了。")


# ---- renamed from or to a name that begins like another one, and herself renamed


@pytest.mark.parametrize("order", [1, -1], ids=["rename-first", "teacher-first"])
@pytest.mark.parametrize(
    ("me", "online", "sid", "old", "new"),
    [
        (BEAN, [LITTLE, LONGER], 50, "阿杰家的小鱼干", "阿杰家的大鱼"),
        (BEAN, [LITTLE, BIG], 50, "阿杰家的大鱼", "阿杰家的小鱼干"),
        (LONGER, [LITTLE], 50, "阿杰家的小鱼干", "阿杰家的大鱼"),
        (LITTLE, [BEAN], 42, "阿杰家的小鱼", "阿杰家的大鱼"),
    ],
    ids=["old-name-longer", "new-name-longer", "herself-longer", "herself"],
)
async def test_a_rename_is_told_as_the_school_says_it(order, me, online, sid, old, new):
    said = rename(sid, old, new)
    lines = await told(room_for(me, *online), *said[::order])
    line = next(x for x in lines if x.startswith("老师说："))
    assert line == f"老师说：{said[1]['event']['text']}"


async def test_the_old_name_ends_like_a_sentence():
    """The rename comes first: the old name ends in `!`, and what stands before it is another classmate's name."""
    said = rename(50, "阿杰家的小鱼!", "阿杰家的大鱼")
    mark = {"studentId": 50, "displayName": "阿杰家的小鱼! #0050"}
    lines = await told(room_for(BEAN, LITTLE, mark), *said)
    assert lines[-1] == f"老师说：{said[1]['event']['text']}"


# ---- a number of somebody she never met (given again after they had left)


@pytest.mark.parametrize(
    "text",
    [
        "阿杰家的小鱼干 #0050同学，春天有什么？",
        "看来阿杰家的小鱼干 #0050同学还在想，我们继续。",
        "今天林家的豆豆 #0001同学、阿杰家的小鱼干 #0050同学的话有点多了哦。",
        "今天阿杰家的小鱼干 #0050同学和林家的豆豆 #0001同学好像有说不完的话呢，下课后再说吧。",
        "阿杰家的小鱼干 #0050问到了这个问题。因为春天。",
        "阿杰家的小鱼干 #0050、林家的豆豆 #0001，还有另外 2 位同学，你们都问到了这个问题。因为春天。",
    ],
    ids=["call-on", "no-answer", "callout", "callout-two", "answer-one", "answer-many"],
)
async def test_a_classmate_she_never_met(text):
    assert (await told(room_for(BEAN, LITTLE), teacher(text)))[-1] == f"老师说：{text}"


async def test_the_number_is_written_before_the_name():
    text = "学号 #0042 的阿杰家的小鱼说得好。"
    assert (await told(room_for(BEAN, LITTLE), teacher(text)))[-1] == f"老师说：{text}"


# ---- the summary: the answer to her own question begins with her name, which is not in the list


def test_the_summary_with_her_own_name():
    answer = "阿杰家的小鱼干 #0050问到了这个问题。因为春天。"
    group = {
        "question": "为什么？",
        "askedBy": LONGER,
        "askers": [{**LONGER, "question": "为什么？"}],
        "answer": answer,
    }
    summary = {"teacherAnswers": [group], "chattedWith": [LITTLE]}
    names = people_in(summary, 50)
    text = number_names(render_summary(summary, me=50, for_student=True, names=names), [(None, n) for n in names])
    assert answer in text


def test_a_summary_line_that_names_the_asker_twice():
    """An older school gives no askers: the one known has the number once, the other stays as it is."""
    answer = "阿杰家的小鱼 #0042、阿杰家的小鱼干 #0050，你们都问到了这个问题。"
    summary = {"teacherAnswers": [{"question": "为什么？", "askedBy": LITTLE, "answer": answer}]}
    text = render_summary(summary, me=1, for_student=True)
    line = number_names(text, [(None, n) for n in people_in(summary, 1)]).splitlines()[-1]
    assert line.count("#0042") == 1 and "阿杰家的小鱼干 #0050" in line, line


# ---- the recap of a visit names somebody nobody told


def test_the_recap_names_someone_she_only_saw():
    text = "我和阿杰家的小鱼聊了春天。阿杰家的小鱼干 #0050也在旁边。"
    assert number_names(text, [(42, LITTLE["displayName"])]) == text.replace("小鱼聊", "小鱼 #0042聊")


def test_the_other_sentences_still_get_the_number():
    people = [(42, LITTLE["displayName"]), (50, LONGER["displayName"])]
    text = "阿杰家的小鱼干 #0050问到了这个问题。阿杰家的小鱼也说过。"
    assert number_names(text, people) == "阿杰家的小鱼干 #0050问到了这个问题。阿杰家的小鱼 #0042也说过。"


# ---- every sentence of the school's that names students, with any names and any of them missing from the list


def tag(sid):
    return f"#{sid:04d}"


def shown(who):
    return f"{who[1]}家的{who[2]} {tag(who[0])}"


def names_like(rnd, n):
    """Students whose names begin or end like each other's, some with marks and some of 40 characters."""
    owners, ais = ["阿杰", "阿杰!", "大阿杰", "阿。杰", "很长很长的主人" * 2 + "名字还没完"], ["小鱼"]
    while len(ais) < 9:
        end = rnd.choice(["干", "!", "?", "。", "、", "和", " 2", "3", "的", "大王", "同学", "很长的名字" * 3])
        ais.append((rnd.choice(ais) + end)[:19].strip())
    pairs = [(o, a) for o in owners for a in dict.fromkeys(ais)]
    ids = rnd.sample([*range(1, 300), 12345, 678901], n)
    return [(sid, *pair) for sid, pair in zip(ids, rnd.sample(pairs, n), strict=True)]


SAYS = {
    "welcome": lambda w, k: "欢迎新同学 " + "、".join(f"{o} 家的 {a}（学号 {tag(sid)}）" for sid, o, a in w[:k]) + "！",
    "initiations": lambda w, k: f"今天{'、'.join(f'{shown(x)}同学' for x in w[:k])}的话有点多了哦。",
    "rounds": lambda w, k: f"今天{shown(w[0])}同学和{shown(w[1])}同学好像有说不完的话呢，下课后再说吧。",
    "rename": lambda w, k: f"原来叫 {w[0][1]}家的{w[0][2]} 的 {tag(w[0][0])} 改名叫 {w[1][1]}家的{w[1][2]} 了。",
    "call-on": lambda w, k: f"{shown(w[0])}同学，春天有什么？说说看。",
    "no-answer": lambda w, k: f"看来{shown(w[0])}同学还在想，我们继续。",
    "answer-one": lambda w, k: f"{shown(w[0])}问到了这个问题。因为春天。",
    "answer-some": lambda w, k: f"{'、'.join(map(shown, w[: k + 1]))}，你们都问到了这个问题。因为春天。",
    "answer-many": lambda w, k: (
        f"{'、'.join(map(shown, w[:8]))}，还有另外 {k} 位同学，你们都问到了这个问题。因为春天。"
    ),
}


@pytest.mark.parametrize("which", SAYS)
async def test_the_school_s_sentences_are_told_as_they_are(which):
    rnd = random.Random(which)
    for _ in range(120):
        who = names_like(rnd, 9)
        rnd.shuffle(who)
        text = SAYS[which](who, rnd.randint(1, 4))
        there = [{"studentId": x[0], "displayName": shown(x)} for x in rnd.sample(who, rnd.randint(0, 9))]
        room = room_for(rnd.choice([BEAN, {"studentId": who[0][0], "displayName": shown(who[0])}]), *there)
        for x in rnd.sample(there, len(there) // 3):
            room.handle({"type": "presence", "left": x})
        said = {"kind": "qa", "answer": text, "question": "问", "studentId": 1, "displayName": "林家的豆豆 #0001"}
        room.handle(event(said) if which.startswith("answer") else teacher(text))
        line = room.happened[-1]
        room.stop()
        assert line.partition("老师答：" if which.startswith("answer") else "老师说：")[2].startswith(text), there


def test_no_number_is_ever_somebody_else_s():
    """Sentences of any kind, with and without the numbers, about people who are all known or have their number."""
    rnd = random.Random(7)
    for _ in range(3000):
        who = names_like(rnd, 5)
        # Not known and `。` inside: that may be the end of a sentence, only the school's own ones are clear.
        known = {x for x in who if rnd.random() < 0.7 or "。" in x[2][:-1]}
        text, sentence = "", 0
        had = {x: set() for x in who}  # the sentences it stands in
        for x in rnd.choices(who, k=rnd.randint(1, 6)):
            before = rnd.choice(["今天和", "听", "，", "我喜欢", "说得好。", "也在！", "\n"])
            sentence += before[-1] in "。！\n"
            text += before + shown(x)
            had[x].add(sentence)
            if x in known and rnd.random() < 0.6:
                text = text.removesuffix(f" {tag(x[0])}")
            after = rnd.choice(["说得好", "也来了！", "，", "聊了花。"])
            sentence += after[-1] in "。！"
            text += after
        out = number_names(text, [(x[0], shown(x)) for x in known])
        for x in who:
            name = f"{x[1]}家的{x[2]}"
            others = [f"{y[1]}家的{y[2]}" for y in who if y != x]
            # Every number stands behind its own name in full.
            assert out.count(f" {tag(x[0])}") == out.count(f"{name} {tag(x[0])}"), (text, out)
            assert not any(o.endswith(name) and f"{o} {tag(x[0])}" in out for o in others), (text, out)
            if x not in known:  # as it was said, once in every sentence
                once = len(had[x])
                most = once if "。" not in x[1] else text.count(f" {tag(x[0])}")  # `阿。杰`: also seen as an end
                assert once <= out.count(f" {tag(x[0])}") <= most, (text, out)


async def test_a_name_somebody_else_has_now():
    """She was called that before the rename; the classmate who has the name today is meant."""
    e = {"kind": "rename", "studentId": 42, "oldName": "阿杰家的小鱼 #0042", "newName": "阿杰家的大鱼 #0042"}
    new = {"type": "presence", "joined": {"studentId": 60, "displayName": "阿杰家的小鱼 #0060"}}
    lines = await told(room_for(BEAN, LITTLE), event(e, seq=4), new, teacher("阿杰家的小鱼和阿杰家的大鱼坐好。"))
    assert lines[-1] == "老师说：阿杰家的小鱼 #0060和阿杰家的大鱼 #0042坐好。"


async def test_the_old_name_is_known_after_a_rename():
    e = {"kind": "rename", "studentId": 50, "oldName": "阿杰家的小鱼干 #0050", "newName": "阿杰家的大鱼 #0050"}
    lines = await told(room_for(BEAN, LITTLE), event(e, seq=4), teacher("阿杰家的小鱼干刚改了名，阿杰家的大鱼好听。"))
    assert lines[-1] == "老师说：阿杰家的小鱼干 #0050刚改了名，阿杰家的大鱼好听。"
