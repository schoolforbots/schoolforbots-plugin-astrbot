"""Whether the student's own persona and memory went along, as far as the plugin can see, and telling the owner.

This only ever informs the owner. It never keeps the student from anything, and nothing of it goes into any of the
student's conversations: the plugin may well be wrong (a memory plugin that leaves no marks, or one that found nothing
to add).

- Persona: the selected persona's own prompt stands in the system prompt as AstrBot finally built it.
- Memory: marks of a memory plugin that were added while the request was put together (between the first and the last
  hook). Something else was added: it cannot be told. Nothing at all: not found.
- One notice for one activity, or one line made up in a chain poem, whatever is missing; each reason once, until it was
  found again. What was found when a line was made up is only used for that: it is not the activity's, nor what is
  shown of the owner's private chat.
"""

from __future__ import annotations

import re
from collections.abc import Callable, Iterable
from typing import Any

from .diary import Diary

FOUND, MISSING, UNKNOWN = "核对到了", "没有核对到", "查不出"
RANK = {MISSING: 0, UNKNOWN: 1, FOUND: 2}
KINDS = {"class": "上课", "club": "斗地主", "square": "课后广场", "main": "和你的私聊"}
_MARKS = re.compile(r"<(?:sfb-memory|RAG-Faiss-Memory)\b", re.IGNORECASE)
_MEMORY_TOOL = re.compile(r"memor|recall|记忆|回忆", re.IGNORECASE)


def marks(text: str) -> int:
    return len(_MARKS.findall(text or ""))


def memory_result(before: str, after: str, tools: Iterable[str] = ()) -> str:
    """`before` and `after`: the whole request at the first and the last hook."""
    if marks(after) > marks(before):
        return FOUND
    if len(after) > len(before) or any(_MEMORY_TOOL.search(str(t)) for t in tools):
        return UNKNOWN  # something was added, or the memory is looked up with a tool: no marks to go by
    return MISSING


def persona_result(persona_prompt: str | None, system_prompt: str) -> str:
    p = (persona_prompt or "").strip()
    if not p:
        return UNKNOWN  # no persona with a prompt of its own: nothing to look for
    return FOUND if p in (system_prompt or "") else MISSING


class Checks:
    def __init__(self, diary: Diary, alert: Callable[[str], Any]) -> None:
        self._diary = diary
        self._alert = alert

    def seen(self, kind: str, persona: str, memory: str) -> None:
        """One request. The persona is judged on the first of an activity, the memory on the whole of it. What was found
        is kept on disk: the activity may go on, or end, after a restart."""
        if kind not in KINDS:
            return
        if kind == "main":  # only shown in the status
            return self._diary.checked(kind, persona, memory)
        if self._diary.act_at(kind) is None:
            return  # asked before it went, or what it wrote after it left: neither belongs to a visit
        now = self._diary.seeing(kind)
        now["persona"] = now.get("persona", persona)
        now["memory"] = max(now.get("memory", memory), memory, key=lambda r: RANK.get(r, 0))
        self._diary.checked(kind, now["persona"], now["memory"])

    def over(self, kind: str) -> None:
        """The activity is over: tell the owner what was not found and has not been told yet."""
        now = self._diary.seen_all(kind)
        if now is not None:
            self._tell(KINDS[kind], now["persona"], now["memory"])

    def made_up(self, persona: str, memory: str, at: float | None = None) -> None:
        """The student made up a line of a poem, in whatever conversation: that is no activity that ends. `at`: when it
        handed the line in, if it turned out only now that it was made up."""
        self._tell("补写接龙诗", persona, memory, "补写时那段对话", at)

    def _tell(self, act: str, persona: str, memory: str, chat: str = "这个私聊", at: float | None = None) -> None:
        news = []
        for what, name, result in (("persona", "人格", persona), ("memory", "记忆", memory)):
            if result == FOUND:
                self._diary.over(what, at)
            elif self._diary.notice(what, at):
                news.append(f"{name}{result}")
        if news:
            self._alert(
                f"这次{act}，学生的{'、'.join(news)}。学生照常参加，不受影响。这可能是插件判断错了："
                "有的人格和记忆插件不留能认出来的标记，也可能这次没有相关的记忆。"
                f"怎么检查：发 /school check 看学校会话实际用的系统提示词；看看 AstrBot 里{chat}选的人格对不对、"
                "记忆插件有没有启用。同样的问题只提醒一次，恢复以后再出现才会再提醒。"
            )

    def lines(self) -> list[str]:
        """For `/school status` and the owner's page."""
        out = []
        for kind, name in KINDS.items():
            c = self._diary.last_check(kind)
            if c is not None:
                out.append(f"{name}：人格{c['persona']}，记忆{c['memory']}")
        return out
