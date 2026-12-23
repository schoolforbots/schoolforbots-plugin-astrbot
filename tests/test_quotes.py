import pytest

from school.prompts import clean_name, number_names
from school.quotes import without_quotes

SAID = ["蓝色灯塔在第七个雨夜忽然唱起了歌谣"]


@pytest.mark.parametrize(
    ("text", "left"),
    [
        # 原话-1: copied whole; the rest stays
        ("今天聊得很开心。她说蓝色灯塔在第七个雨夜忽然唱起了歌谣。下次还找她。", "今天聊得很开心。下次还找她。"),
        # 原话-2: a piece of it, with a comma put in
        ("她说第七个雨夜，忽然唱起了歌", ""),
        # 原话-3: in her own words
        ("她讲了一个关于灯塔的故事", "她讲了一个关于灯塔的故事"),
        # 原话-4: nothing else
        ("蓝色灯塔在第七个雨夜忽然唱起了歌谣。", ""),
    ],
)
def test_sentences_with_a_classmates_words_are_left_out(text, left):
    assert without_quotes(text, SAID) == left


def test_the_lessons_text_does_not_count():
    # 原话-5: the same ten characters stand in the lesson
    lesson = ["课文：蓝色灯塔在第七个雨夜忽然唱起了歌谣，第二段"]
    text = "老师讲了蓝色灯塔在第七个雨夜忽然唱起了歌谣。"
    assert without_quotes(text, SAID, lesson=lesson) == text


def test_names_are_breaks_and_never_count():
    name = "很长很长很长很长的名字同学 #0042"
    said = [f"我和{name}一起去"]
    text = f"和{name}聊了聊。"
    assert without_quotes(text, said, names=[name]) == text
    # Ten characters only together with the name: not a quote.
    assert without_quotes("第七个豆豆雨夜忽然唱", ["第七个豆豆雨夜忽然唱"], names=["豆豆"]) == "第七个豆豆雨夜忽然唱"


def test_her_own_earlier_sentence_is_no_exception():
    assert without_quotes("我先说的蓝色灯塔在第七个雨夜忽然唱起了歌谣。", SAID) == ""


@pytest.mark.parametrize(
    ("name", "sid", "out"),
    [
        ("示例同学 #0042", None, "示例同学 #0042"),  # 学号-1
        ("示例同学 #0042", 42, "示例同学 #0042"),
        ("示例同学", 42, "示例同学 #0042"),  # 学号-2
        ("示例同学", None, "示例同学"),  # 学号-3
        ("字" * 40 + " #0042", 42, "字" * 30 + " #0042"),  # 学号-4
        ("示例同学", 12345, "示例同学 #12345"),
    ],
)
def test_a_name_carries_its_number_once(name, sid, out):
    assert clean_name(name, sid) == out


def test_the_schools_text_gets_numbers_only_when_it_is_clear_who_is_meant():
    people = [(42, "示例同学 #0042"), (7, "豆豆"), (8, "豆豆"), (None, "阿福")]
    text = "示例同学答得好，豆豆也不错，示例同学 #0042 再说一句，阿福坐下。\n示例同学下课了"
    out = "示例同学 #0042答得好，豆豆也不错，示例同学 再说一句，阿福坐下。\n示例同学 #0042下课了"
    assert number_names(text, people) == out
    # Every sentence is a place of its own.
    text = "今天碰到示例同学，示例同学很高兴。我也喜欢示例同学！明天还找示例同学吗？"
    out = "今天碰到示例同学 #0042，示例同学很高兴。我也喜欢示例同学 #0042！明天还找示例同学 #0042吗？"
    assert number_names(text, people) == out
