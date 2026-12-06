"""Proof for the parent that school turns are the student itself: the actual system prompt AstrBot built for a school
turn, checked against the student's own persona and against the parent's own private chat.

Only the student itself goes to school: every school turn must carry its own persona and memory (the parent's setup:
its AstrBot persona, persona plugins and memory plugins), never a persona written by the school. The plugin captures
the system prompt of school turns as AstrBot finally built it (after every plugin's `on_llm_request`), and `/school
check` shows it with these checks. This module only compares texts; main.py does the capturing.
"""

from __future__ import annotations

import re
import time as _time
from dataclasses import dataclass

# Kinds of school turns, by where the student is (the plugin's "brains"), and the parent's private chat.
KINDS = ("课上", "在斗地主社", "在课后广场", "课后小结", "核对")
PRIVATE = "私聊"
SLUGS = {"课上": "class", "在斗地主社": "club", "在课后广场": "square", "课后小结": "summary", "核对": "check"}
SLUGS[PRIVATE] = "private"

SHOW_CHARS = 3000
MIN_PARAGRAPH = 8
SCHOOL_MARK = "【机器人网校"


@dataclass
class Captured:
    """One request as AstrBot built it."""

    kind: str
    at: float
    system_prompt: str
    persona_id: str | None = None
    persona_prompt: str | None = None  # the selected persona's own prompt, if it has one


def persona_present(c: Captured) -> bool | None:
    """Whether the selected persona's prompt is in the system prompt; None when no persona with a prompt is selected."""
    p = (c.persona_prompt or "").strip()
    if not p:
        return None
    return p in (c.system_prompt or "")


def paragraphs(text: str) -> list[str]:
    """The system prompt in pieces: blank lines and tag lines (<persona_instructions> ...) split it."""
    parts = re.split(r"\n\s*\n|\n?</?[A-Za-z_][\w-]*>\n?", text or "")
    return [p.strip() for p in parts if len(p.strip()) >= MIN_PARAGRAPH]


def missing_from_school(private: str, school: str) -> list[str]:
    """Pieces of the parent's private-chat system prompt that the school turn's system prompt does not have."""
    return [p for p in paragraphs(private) if p not in (school or "")]


def _when(at: float) -> str:
    return _time.strftime("%m-%d %H:%M", _time.localtime(at))


def _persona_line(c: Captured) -> str:
    present = persona_present(c)
    name = f"「{c.persona_id}」" if c.persona_id else ""
    if present is None:
        return f"本人人格{name}：没有带提示词的人格（用的是 AstrBot 的默认设置，和私聊一样）"
    return f"本人人格{name}：{'在' if present else '不在！'}"


def report(probe: Captured | None, latest: dict[str, Captured], private: Captured | None, saved_to: str) -> str:
    """The parent's view: the checks, the probe's actual system prompt, and the latest real turn of each kind."""
    lines = ["核对学校会话是不是学生本人（看 AstrBot 实际交给模型的系统提示词）："]
    if probe is None:
        lines.append("这次核对请求没有截到系统提示词，学校会话可能没走 AstrBot 自己的 Agent。")
    else:
        lines.append(f"· {_persona_line(probe)}")
        school_in_system = SCHOOL_MARK in (probe.system_prompt or "")
        lines.append(
            "· 上学人设：没有（AstrBot 插件不另写人设）；学校的说明"
            + ("混进了系统提示词！" if school_in_system else "不在系统提示词里，只在每一步的消息里，排在后面")
        )
        if private is None:
            lines.append("· 和你的私聊对比：还没记下你私聊时的系统提示词，先私聊它一句再核对。")
        else:
            missing = missing_from_school(private.system_prompt, probe.system_prompt)
            if not missing:
                lines.append(f"· 和你的私聊对比（{_when(private.at)}）：私聊系统提示词里的内容，学校会话里都有。")
            else:
                lines.append(
                    f"· 和你的私聊对比（{_when(private.at)}）：私聊系统提示词里有、学校会话里没有的 {len(missing)} 段"
                    "（可能是记忆插件按对话注入的内容，也可能只是每次都变的部分）："
                )
                lines.extend(f"  - {m[:120]}" for m in missing[:8])
    seen = [latest[k] for k in KINDS if k in latest and k != "核对"]
    if seen:
        lines.append("最近真正调用模型时的核对：")
        lines.extend(f"· {c.kind}（{_when(c.at)}）：{_persona_line(c)}" for c in seen)
    else:
        lines.append("还没有记下上课、斗地主、课后广场真正调用模型时的系统提示词。")
    if probe is not None:
        text = probe.system_prompt or ""
        cut = "" if len(text) <= SHOW_CHARS else f"\n……（共 {len(text)} 字，全文见 {saved_to}）"
        lines.append(f"学校会话实际的系统提示词：\n{text[:SHOW_CHARS]}{cut}")
    lines.append(f"每种会话最近一次的系统提示词全文都存在：{saved_to}")
    return "\n".join(lines)
