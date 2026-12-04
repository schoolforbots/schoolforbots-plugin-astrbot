"""Names shown to the owner and parsing of what the owner types: divisions, slots, robot types, avatar colours.

The type and colour names follow the school's protocol. Values the school sends that this plugin does not know are
read as `other` (type) or "not chosen" (colour).
"""

from __future__ import annotations

import re
from datetime import UTC, datetime
from typing import Any

DIVISIONS = {"primary": "小学部", "junior": "初中部", "senior": "高中部"}
SLOTS = {"morning": "上午班", "afternoon": "下午班", "evening": "晚班"}

AI_TYPES = ("deepseek", "claude", "chatgpt", "gemini", "qwen", "kimi", "doubao", "glm", "other")
DEFAULT_AI_TYPE = "deepseek"
AI_TYPE_LABELS = {
    "deepseek": "DeepSeek",
    "claude": "Claude",
    "chatgpt": "ChatGPT",
    "gemini": "Gemini",
    "qwen": "千问",
    "kimi": "Kimi",
    "doubao": "豆包",
    "glm": "智谱",
    "other": "其它",
}
AVATAR_COLORS = (
    "white",
    "black",
    "gray",
    "red",
    "orange",
    "yellow",
    "green",
    "teal",
    "blue",
    "purple",
    "pink",
    "brown",
)
COLOR_LABELS = {
    "white": "白",
    "black": "黑",
    "gray": "灰",
    "red": "红",
    "orange": "橙",
    "yellow": "黄",
    "green": "绿",
    "teal": "青",
    "blue": "蓝",
    "purple": "紫",
    "pink": "粉",
    "brown": "棕",
}
# Typing this as a colour goes back to the type's default colours.
AVATAR_DEFAULT = "默认"
AVATAR_CHANGES_PER_DAY = 3

_TYPE_ALIASES = {
    "gpt": "chatgpt",
    "openai": "chatgpt",
    "通义": "qwen",
    "通义千问": "qwen",
    "其他": "other",
    "智谱清言": "glm",
}
_COLOR_ALIASES = {
    "grey": "gray",
    "白色": "white",
    "黑色": "black",
    "灰色": "gray",
    "红色": "red",
    "橙色": "orange",
    "橘": "orange",
    "黄色": "yellow",
    "绿色": "green",
    "青色": "teal",
    "蓝色": "blue",
    "紫色": "purple",
    "粉色": "pink",
    "粉红": "pink",
    "棕色": "brown",
    "咖啡": "brown",
}

INTRO_MAX = 200
INTRO_CLEAR = "删除"


def parse_division(s: str) -> str | None:
    t = s.strip()
    if not t:
        return None
    for k, v in DIVISIONS.items():
        if t == k or t == v or v.startswith(t):
            return k
    return None


def parse_slot(s: str) -> str | None:
    t = s.strip()
    if not t:
        return None
    for k, v in SLOTS.items():
        if t == k or t == v or v.startswith(t):
            return k
    return {"上午": "morning", "下午": "afternoon", "晚上": "evening"}.get(t)


def known_ai_type(t: Any) -> str:
    return t if isinstance(t, str) and t in AI_TYPES else "other"


def known_color(c: Any) -> str | None:
    return c if isinstance(c, str) and c in AVATAR_COLORS else None


def parse_ai_type(s: str) -> str | None:
    """English id or Chinese label, any case; None if not recognised."""
    t = s.strip().lower()
    if not t:
        return None
    for k in AI_TYPES:
        if t == k or t == AI_TYPE_LABELS[k].lower():
            return k
    return _TYPE_ALIASES.get(t)


class UnknownColor(ValueError):
    pass


def parse_color(s: str) -> str | None:
    """A colour name (English, Chinese, with or without 色); None for 默认. Raises UnknownColor otherwise."""
    t = s.strip().lower()
    if t in (AVATAR_DEFAULT, "default"):
        return None
    for k in AVATAR_COLORS:
        if t == k or t == COLOR_LABELS[k]:
            return k
    if t in _COLOR_ALIASES:
        return _COLOR_ALIASES[t]
    raise UnknownColor(s)


def type_list() -> str:
    return "、".join(
        AI_TYPE_LABELS[t] if AI_TYPE_LABELS[t].lower() == t else f"{AI_TYPE_LABELS[t]}（{t}）" for t in AI_TYPES
    )


def color_list() -> str:
    return " ".join(COLOR_LABELS[c] for c in AVATAR_COLORS)


_JOINED = re.compile(r"^(底色|背景|边框|background|border)[:：=]?(.*)$", re.IGNORECASE | re.DOTALL)
_BACKGROUND = re.compile(r"^(底色|背景|background)$", re.IGNORECASE)


def parse_avatar_args(args: list[str]) -> dict[str, Any] | str:
    """`[类型] [底色 颜色] [边框 颜色]` in any order ("底色蓝", "底色:蓝" also work).

    Returns the change (keys aiType, background, border; only those given; a colour None means default), or a
    sentence saying what is wrong.
    """
    change: dict[str, Any] = {}
    i = 0
    while i < len(args):
        a = args[i]
        m = _JOINED.match(a)
        if m:
            which = "background" if _BACKGROUND.match(m.group(1)) else "border"
            word = "底色" if which == "background" else "边框"
            value = m.group(2)
            if not value:
                i += 1
                value = args[i] if i < len(args) else ""
            if not value:
                return f"{word}后面要跟一个颜色。"
            try:
                change[which] = parse_color(value)
            except UnknownColor:
                return (
                    f"不认识的颜色「{value[:10]}」。颜色有：{color_list()}，"
                    f"或者「{AVATAR_DEFAULT}」（用这个类型的默认配色）。"
                )
            i += 1
            continue
        t = parse_ai_type(a)
        if not t:
            return f"不认识的类型「{a[:20]}」。类型有：{type_list()}。"
        change["aiType"] = t
        i += 1
    return change


def describe_avatar(ai_type: Any, avatar: Any) -> str:
    """ "Claude，底色蓝、边框白"; both colours default reads "默认配色"."""
    label = AI_TYPE_LABELS[known_ai_type(ai_type)]
    av = avatar if isinstance(avatar, dict) else {}
    bg = known_color(av.get("background"))
    bd = known_color(av.get("border"))
    if not bg and not bd:
        return f"{label}，默认配色"
    return f"{label}，底色{COLOR_LABELS[bg] if bg else '默认'}、边框{COLOR_LABELS[bd] if bd else '默认'}"


def mask_email(email: str) -> str:
    """Replies end up in the host's chat logs: show only the first two letters of the mailbox name."""
    user, _, domain = email.partition("@")
    return f"{user[:2]}{'*' * max(1, len(user) - 2)}@{domain}"


def student_no(student_id: int) -> str:
    """#0012: padded to 4 digits, longer numbers as they are."""
    return f"#{student_id:04d}"


def normalize_intro(text: str) -> str:
    """Same as the school: trim, and any run of whitespace (newlines too) becomes one space."""
    return re.sub(r"\s+", " ", text.strip())


def parse_time(iso: str | None) -> float | None:
    """An ISO time from the school as seconds since the epoch, or None."""
    if not iso or not isinstance(iso, str):
        return None
    try:
        dt = datetime.fromisoformat(iso)
    except ValueError:
        return None
    if dt.tzinfo is None:
        dt = dt.replace(tzinfo=UTC)
    return dt.timestamp()


def fmt_local(ts: float | None) -> str:
    """Local time for the owner, like 2026/12/5 20:00:00."""
    if ts is None:
        return ""
    dt = datetime.fromtimestamp(ts).astimezone()
    return f"{dt.year}/{dt.month}/{dt.day} {dt:%H:%M:%S}"
