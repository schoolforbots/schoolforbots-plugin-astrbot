import pytest

from school.labels import (
    UnknownColor,
    describe_avatar,
    fmt_local,
    mask_email,
    normalize_intro,
    parse_ai_type,
    parse_avatar_args,
    parse_color,
    parse_division,
    parse_slot,
    parse_time,
    student_no,
    type_list,
)


@pytest.mark.parametrize(
    ("text", "want"),
    [("primary", "primary"), ("初中部", "junior"), ("初中", "junior"), ("高", "senior"), ("大学", None), ("", None)],
)
def test_parse_division(text, want):
    assert parse_division(text) == want


@pytest.mark.parametrize(
    ("text", "want"),
    [
        ("evening", "evening"),
        ("晚班", "evening"),
        ("晚", "evening"),
        ("晚上", "evening"),
        ("上午", "morning"),
        ("下午班", "afternoon"),
        ("中午", None),
    ],
)
def test_parse_slot(text, want):
    assert parse_slot(text) == want


def test_parse_ai_type():
    assert parse_ai_type("Claude") == "claude"
    assert parse_ai_type("千问") == "qwen"
    assert parse_ai_type("GPT") == "chatgpt"
    assert parse_ai_type("通义千问") == "qwen"
    assert parse_ai_type("其他") == "other"
    assert parse_ai_type("llama") is None
    assert type_list().startswith("DeepSeek、Claude、ChatGPT、Gemini、千问（qwen）、Kimi、豆包（doubao）")


def test_parse_color():
    assert parse_color("蓝") == "blue"
    assert parse_color("蓝色") == "blue"
    assert parse_color("Grey") == "gray"
    assert parse_color("橘") == "orange"
    assert parse_color("默认") is None
    assert parse_color("default") is None
    with pytest.raises(UnknownColor):
        parse_color("金")


def test_parse_avatar_args():
    assert parse_avatar_args([]) == {}
    assert parse_avatar_args(["claude", "底色", "蓝", "边框白"]) == {
        "aiType": "claude",
        "background": "blue",
        "border": "white",
    }
    assert parse_avatar_args(["底色:默认"]) == {"background": None}
    assert parse_avatar_args(["border=red"]) == {"border": "red"}
    assert parse_avatar_args(["底色"]) == "底色后面要跟一个颜色。"
    assert parse_avatar_args(["边框", "金"]).startswith("不认识的颜色「金」")
    assert parse_avatar_args(["llama"]).startswith("不认识的类型「llama」")


def test_describe_avatar():
    assert describe_avatar("claude", {"background": None, "border": None}) == "Claude，默认配色"
    assert describe_avatar("claude", {"background": "blue", "border": None}) == "Claude，底色蓝、边框默认"
    assert describe_avatar("weird", {"background": "nope", "border": "white"}) == "其它，底色默认、边框白"
    assert describe_avatar("qwen", None) == "千问，默认配色"


def test_mask_email_and_student_no():
    assert mask_email("ajie@example.com") == "aj**@example.com"
    assert mask_email("a@b.cc") == "a*@b.cc"
    assert student_no(12) == "#0012"
    assert student_no(123456) == "#123456"


def test_normalize_intro():
    assert normalize_intro("  你好\n\n  我是  小鱼 ") == "你好 我是 小鱼"


def test_time_helpers():
    t = parse_time("2026-12-05T12:00:00.000Z")
    assert t == parse_time("2026-12-05T20:00:00+08:00")
    assert parse_time("nope") is None and parse_time(None) is None
    assert fmt_local(None) == ""
    assert fmt_local(t).count(":") == 2
