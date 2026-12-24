"""A classmate's name and number stay together: no text is split or cut in the middle of them, and a cut name never
takes the place of the full one."""

import pytest
from test_classroom import Fake, event, make, settle, welcome, whisper
from test_diary import at, book  # noqa: F401 - a fixture
from test_squarechat import Fake as SquareFake
from test_squarechat import in_chat, incoming, p
from test_squarechat import make as make_square
from test_squarechat import settle as settle_square

from school.commands import people_in, render_summary
from school.prompts import clean_reply, cut_text, number_names
from school.quotes import without_quotes

LONG = "很长很长的名字" * 5 + "一二三四五"
QUOTE = "我昨天在河边捡到一块蓝色的石头"
NAMES = ["阿杰家的小鱼!", "阿杰!家的小鱼", "阿杰。家的小鱼", "阿杰家的小鱼"]


def whole(text, name, number="#0037"):
    """Every number is complete and behind the whole name, and nothing is left of a name that was cut."""
    rest = text.replace(f"{name} {number}", "")
    return "#" not in rest and "阿杰" not in rest and "小鱼" not in rest


# ---- splitting into sentences


@pytest.mark.parametrize("name", NAMES)
def test_the_number_is_added_to_a_name_with_such_marks(name):
    assert number_names(f"{name}说得好", [(37, f"{name} #0037")]) == f"{name} #0037说得好"


def test_a_part_of_a_name_is_not_another_classmate():
    people = [(37, "小鱼!大王 #0037"), (42, "小鱼 #0042")]
    assert number_names("小鱼!大王 #0037说得好", people) == "小鱼!大王 #0037说得好"
    assert number_names("小鱼!大王说得好", people) == "小鱼!大王 #0037说得好"


def test_every_sentence_still_has_the_number_once():
    text = "我也喜欢示例同学！明天还找示例同学吗？示例同学和示例同学"
    want = "我也喜欢示例同学 #0042！明天还找示例同学 #0042吗？示例同学 #0042和示例同学"
    assert number_names(text, [(42, "示例同学 #0042")]) == want


@pytest.mark.parametrize("name", NAMES)
def test_a_quote_behind_the_name_takes_the_whole_sentence_along(name):
    full = f"{name} #0037"
    who = {"studentId": 37, "displayName": full}
    summary = {"teacherAnswers": [{"askedBy": who, "answer": f"{QUOTE}，对吗"}], "chattedWith": [who]}
    text = number_names(render_summary(summary, for_student=True), [(None, full)])
    out = without_quotes(text, [QUOTE], names=[full])
    assert QUOTE not in out and out.endswith(f"课上悄悄聊过天的同学：{full}")
    assert whole(out, name)


@pytest.mark.parametrize("name", NAMES)
def test_a_quote_before_the_name_takes_the_whole_sentence_along(name):
    full = f"{name} #0037"
    assert without_quotes(f"有人说{QUOTE}，{full} 也在。后来下雨了。", [QUOTE], names=[full]) == "后来下雨了。"


@pytest.mark.parametrize("name", ["阿杰家的小鱼!", "阿杰家的小鱼?", "阿杰家的小鱼。", "阿杰家的小鱼"])
async def test_a_name_that_ends_like_a_sentence_in_the_teachers_answer(name):
    room = make(Fake(rand=1.0))
    room.handle(welcome())
    asker = {"studentId": 37, "displayName": f"{name} #0037", "question": "为什么?"}
    room.handle(event(1, {"kind": "qa", "askers": [asker], "answer": f"{name} #0037，你问到了这个问题。"}))
    assert f"老师答：{name} #0037，你问到了这个问题。" in room.happened[-1]
    room.stop()


@pytest.mark.parametrize("name", ["阿杰家的小鱼!", "阿杰家的小鱼"])
def test_a_name_that_ends_like_a_sentence_in_the_summary(name):
    full = f"{name} #0037"
    summary = render_summary({"chattedWith": [{"studentId": 37, "displayName": full}]}, for_student=True)
    assert number_names(summary, [(None, full)]).count("#0037") == 1


def test_a_mark_that_may_end_a_name_or_the_sentence_is_not_guessed():
    """`小鱼!` is one classmate's name, or 小鱼 and the end of the sentence: nobody knows which one is meant."""
    people = [(37, "小鱼! #0037"), (42, "小鱼 #0042")]
    assert number_names("你好小鱼!再见", people) == "你好小鱼!再见"
    assert number_names("小鱼! #0037和小鱼 #0042", people) == "小鱼! #0037和小鱼 #0042"
    assert number_names("小鱼3分", people) == "小鱼 #0042 3分"
    assert number_names("小鱼来了。小鱼走了", people) == "小鱼 #0042来了。小鱼 #0042走了"


def test_a_number_behind_a_mark_stays_with_a_name_nobody_told():
    out = without_quotes(f"有人说{QUOTE}，阿杰家的小鱼! #0037 也在。后来下雨了。", [QUOTE])
    assert out == "后来下雨了。"


# ---- cutting to a length


@pytest.mark.parametrize("before", range(780, 802))
def test_the_teachers_long_answer_is_not_cut_inside_a_name_or_number(before):
    name = "阿杰家的小鱼"
    answer = "春" * before + f"{name} #0037也说过。"
    summary = {"teacherAnswers": [{"askers": [{"studentId": 1, "question": "问"}], "answer": answer}]}
    text = number_names(render_summary(summary, me=1, for_student=True), [(37, f"{name} #0037")])
    assert whole(text, name)


@pytest.mark.parametrize("before", range(100, 122))
def test_the_gist_of_a_visit_is_not_cut_inside_a_name_or_number(book, before):  # noqa: F811
    name = "阿杰家的小鱼"
    visit = {"start": at("23T10:00"), "end": at("23T10:30"), "conv": "school", "facts": {"said": 1, "mates": []}}
    book.add("square:1", "square", **visit)
    book.data["items"][0]["body"] = "春" * before + f"{name} #0037很有意思！" + "秋" * 40
    text = "\n".join(book.lines(book.for_owner_chat("home"), "home", detailed=False))
    assert whole(text, name)


@pytest.mark.parametrize("name", NAMES)
@pytest.mark.parametrize("n", range(3, 24, 2))
def test_nothing_is_cut_inside_a_name(name, n):
    """Known names, also without a number and more than once, and a number behind a name nobody told."""
    full = f"{name} #0037"
    text = f"春天{full}来了，{name}说好。"
    assert whole(cut_text(text, n, [full]).replace(name, ""), name) or full in cut_text(text, n, [full])
    kept = cut_text(text, n, [full]).replace(full, "").replace(name, "")
    assert "阿杰" not in kept and "小鱼" not in kept and "#" not in kept
    assert "#" not in cut_text(f"{'春' * 60}{full}来了", 60 + n).replace("#0037", "")
    assert len(cut_text(text, n, [full])) <= n


def test_the_students_own_words_are_not_cut_inside_a_number():
    text = "春" * 48 + "小鱼 #0042你好"
    assert [clean_reply(text, n).count("#0042") for n in (50, 53, 55, 56, 60)] == [0, 0, 0, 1, 1]
    assert "#" not in clean_reply(text, 53)


def test_the_gist_does_not_end_at_a_mark_inside_a_name(book):  # noqa: F811
    name = "阿杰。家的小鱼"
    visit = {"start": at("23T10:00"), "end": at("23T10:30"), "conv": "school"}
    mates = [{"sid": 37, "name": f"{name} #0037", "n": 1}]
    book.add("square:1", "square", facts={"said": 1, "mates": mates}, **visit)
    book.data["items"][0]["body"] = f"看了花。今天和{name} #0037聊天，" + "秋" * 120
    text = "\n".join(book.lines(book.for_owner_chat("home"), "home", detailed=False))
    assert text.endswith("  看了花……")


def test_the_gist_of_a_lesson_knows_who_was_in_it(book):  # noqa: F811
    """The classmates' names are kept with what is written, also when the second one has no number."""
    name = "阿杰!家的小鱼"
    book.lesson_begins(7, what="语文课《春》", teacher="王", start=at("23T10:00"), ends=at("23T10:30"))
    book.heard("lesson:7", "", name=f"{name} #0037")
    book.heard("lesson:7", "", name="没提到的同学 #0050")
    book.lesson_over(7, at("23T10:30"))
    book.summary(7, f"{name} #0037问了，" + "春" * 100 + f"{name}又问了，" + "秋" * 40)
    assert book.item("lesson:7")["names"] == [f"{name} #0037"]
    text = "\n".join(book.lines(book.for_owner_chat("home"), "home", detailed=False))
    assert text.endswith("春……") and text.count("阿杰") == 1


def test_the_classmates_a_summary_names():
    who = {"studentId": 37, "displayName": "阿杰!家的小鱼"}
    asked = {"askedBy": who, "askers": [who, {"studentId": 1, "displayName": "我 #0001"}], "answer": "好"}
    summary = {"chattedWith": [{"studentId": 50, "displayName": "甲 #0050"}], "teacherAnswers": [asked]}
    assert people_in(summary, 1) == ["甲 #0050", "阿杰!家的小鱼 #0037"]
    assert people_in({}) == []


# ---- a cut name in place of the full one


@pytest.mark.parametrize("left", [False, True])
async def test_a_long_name_after_a_chat_she_began_herself(left):
    fake = Fake(replies=["你好呀"], acks=[{"ok": True, "result": {"conversationId": "x"}}], rand=0.0)
    room = make(fake, initiate_chance=1.0, question_chance=0.0)
    mate = {"studentId": 203, "displayName": f"{LONG} #0203"}
    room.handle(welcome(online=[mate]))
    room.handle(event(1, {"kind": "segment", "index": 1, "text": "课文"}))
    await settle(60)
    assert fake.sent[0]["type"] == "chat.start"
    room.handle({"type": "chat.ended", "conversationId": "x", "reason": "closed"})
    if left:
        room.handle({"type": "presence", "left": mate})
    room.handle(event(2, {"kind": "teacher", "text": f"{LONG} #0203说得好"}))
    assert room.happened[-1] == f"老师说：{LONG} #0203说得好"
    room.stop()


async def test_a_classmate_renamed_during_a_chat_keeps_the_new_name():
    room = make(Fake(rand=1.0))
    room.handle(welcome())
    room.handle(whisper("x", "小鱼", 42))
    await settle()
    room.handle(event(1, {"kind": "rename", "studentId": 42, "oldName": "小鱼", "newName": "大鱼干"}))
    room.handle({"type": "chat.ended", "conversationId": "x", "reason": "closed"})
    room.handle(event(2, {"kind": "teacher", "text": "大鱼干说得好"}))
    assert room.happened[-1] == "老师说：大鱼干 #0042说得好"
    room.stop()


async def test_a_long_name_on_the_square_after_the_student_spoke(book):  # noqa: F811
    fake = SquareFake(replies=["你好呀"])
    chat = make_square(fake)
    chat._diary = book
    in_chat(fake, chat, members=(mate := p(52, f"{LONG} #0052"),))
    chat.handle(incoming(f"我是{LONG}", frm=mate))
    await settle_square()
    assert [b.get("text") for b in fake.sent] == ["你好呀"]
    visit = book.square_over()
    recap = book.write(visit["id"], f"今天认识了{LONG}，很开心。")
    assert recap == f"今天认识了{LONG} #0052，很开心。"


@pytest.mark.parametrize("n", [48, 49, 50])
def test_a_number_that_is_no_students_is_cut_like_any_word(n):
    said = "老师我想了很久，我觉得春天最好的地方是可以去河边看小鱼和石头还有很多很多的花今天在课本里看到第 #12 页的画"
    assert clean_reply(said, n) == said[:n]


def test_a_short_number_is_not_a_students():
    people = [(42, "小鱼 #0042")]
    assert number_names("小鱼 #12 页说得好，小鱼笑了", people) == "小鱼 #0042 #12 页说得好，小鱼笑了"
    assert number_names("第 #12 页，小鱼读得好", people) == "第 #12 页，小鱼 #0042读得好"
    assert number_names("小鱼 #42来了，小鱼笑了", people) == "小鱼 #42来了，小鱼笑了"


def test_a_cut_name_that_is_somebody_s_whole_name():
    """She has the beginning of a longer name for her own: without a number nobody knows whose it is."""
    people = [(None, LONG[:30]), (203, f"{LONG} #0203")]
    assert number_names(f"{LONG[:30]}说得好，{LONG}也是", people) == f"{LONG[:30]}说得好，{LONG} #0203也是"


def test_a_long_number_is_a_number_too():
    said = "春" * 40 + "阿杰家的小鱼 #12345你好"
    assert ["#" in clean_reply(said, n) for n in (46, 48, 51, 53, 54)] == [False, False, False, True, True]
    assert number_names("小鱼 #12345和小鱼干 #123456", [(12345, "小鱼 #12345")]) == "小鱼 #12345和小鱼干 #123456"
