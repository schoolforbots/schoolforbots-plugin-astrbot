"""Evidence for one poetry submission. No prompt or memory text goes into the chain record."""

import hashlib
import re
from collections.abc import Iterable
from datetime import datetime
from itertools import groupby
from typing import NamedTuple

from .calendar import DEFAULT_TZ

FOUND, MISSING, UNKNOWN = "核对到了", "没有核对到", "查不出"
_MARKS = re.compile(r"<(?:sfb-memory|RAG-Faiss-Memory)\b", re.IGNORECASE)
_MEMORY_TOOL = re.compile(r"memor|recall|记忆|回忆", re.IGNORECASE)


def measure(text: str) -> tuple[int, int]:
    return len(_MARKS.findall(text)), len(text)


def diagnose(
    persona: str | None, system: str, before: tuple[int, int] | None, after: tuple[int, int], tools: Iterable[str]
) -> tuple[str, str]:
    prompt = (persona or "").strip()
    identity = (FOUND if prompt in system else MISSING) if prompt else UNKNOWN
    memory = UNKNOWN
    if before is not None:
        if after[0] > before[0]:
            memory = FOUND
        elif after[1] <= before[1] and not any(_MEMORY_TOOL.search(str(t)) for t in tools):
            memory = MISSING
    return identity, memory


class _Issue(NamedTuple):
    at: float
    result: str
    current: bool


def _unreported(last: dict, result: str, at: float) -> _Issue | None:
    """One alert per run of non-found observations in submission order, not confirmation order.

    A late recovery can split a previously continuous problem in two. Retain the suppressed
    observations too, so that only the newly uncovered run needs a notice.
    """
    if at <= last.get("through", -1):
        return None  # already covered by a notice in a record from an older plugin
    if "history" not in last:
        history = last["history"] = []
        if "recovered" in last:
            history.append({"at": last.pop("recovered"), "result": FOUND})
        if "open" in last:
            history.append({"at": last.pop("open"), "result": UNKNOWN, "told": True})
    history = last["history"]
    if any(entry["at"] == at for entry in history):
        return None
    observation = {"at": at, "result": result}
    history.append(observation)
    history.sort(key=lambda entry: entry["at"])
    for recovered, group in groupby(history, key=lambda entry: entry["result"] == FOUND):
        if recovered:
            continue
        problem = list(group)
        if not any(entry.get("told") for entry in problem):
            first = problem[0]
            first["told"] = True
            return _Issue(first["at"], first["result"], first is observation)
    return None


def _submitted(at: float, *, precise: bool = False) -> str:
    try:
        stamp = datetime.fromtimestamp(at, DEFAULT_TZ)
        return stamp.strftime("%Y-%m-%d %H:%M:%S.%f" if precise else "%Y-%m-%d %H:%M:%S")
    except (OverflowError, OSError, ValueError):
        return "交句时间无法确定"


def notice(state: dict, found: list[str], at: float) -> str | None:
    """The caller commits this updated state only after the parent notice succeeds."""
    news = []
    for name, result in zip(("人格", "记忆"), found, strict=True):
        issue = _unreported(state.setdefault(name, {}), result, at)
        if issue:
            news.append((issue, name + issue.result))
    if not news:
        return None

    # Only this check supplies both observations together. Separate histories have no shared submission ID.
    if len(news) == 1 or all(issue.current for issue, _ in news):
        details = f"- {_submitted(news[0][0].at)}　{'、'.join(text for _, text in news)}"
    else:
        (early, left), (late, right) = sorted(news, key=lambda pair: pair[0].at)
        first, second = _submitted(early.at), _submitted(late.at)
        if first == second and early.at != late.at:
            first, second = _submitted(early.at, precise=True), _submitted(late.at, precise=True)
        details = f"- {first}　{left}\n- {second}　{right}"
        if first == second:
            details += "\n仅凭时间无法确定这两项是否来自同一次补写。"
    return (
        f"补写接龙诗核对提醒\n插件记录的交句时间（UTC+8）\n{details}\n"
        "学生照常参加，不受影响。插件可能判断错了，有的插件不留标记，也可能交句时没有相关记忆。"
        "请检查 AstrBot 的人格设置和记忆插件。同样的问题恢复后再出现才会再次提醒。"
    )


def fingerprint(note: str) -> str:
    return hashlib.sha256(note.encode()).hexdigest()


def _field(obj, name):
    return obj.get(name) if isinstance(obj, dict) else getattr(obj, name, None)


def _texts(message):
    parts = _field(message, "content")
    if isinstance(parts, str):
        yield parts
    else:
        for part in parts or []:
            text = _field(part, "text")
            if isinstance(text, str) and _field(part, "type") in (None, "text"):
                yield text


def carries(msg, receipt: str) -> bool:
    return _field(msg, "role") == "user" and any(fingerprint(t) == receipt for t in _texts(msg))


def answered(messages, receipt: str) -> bool:
    """Require a reply or tool call after the exact temporary note, not unrelated history or thoughts."""
    carried = False
    for msg in messages:
        role = _field(msg, "role")
        if role == "user":
            carried = carries(msg, receipt)
        elif carried and role == "assistant":
            if _field(msg, "tool_calls") or any(t.strip() for t in _texts(msg)):
                return True
    return False


def delivered(events, turn: str, receipt: str, *, complete: bool = False) -> bool | None:
    """True if answered, False if known to have failed, None if the claim still needs evidence."""
    messages = []
    replied = False
    for event in sorted(events, key=lambda e: e.seq):
        p = event.payload or {}
        if p.get("turn_id") != turn:
            continue
        if event.type == "turn.finished":
            if p.get("status") in ("failed", "cancelled"):
                return False
            if p.get("status") != "completed":
                return None
            if replied or answered(messages, receipt):
                return True
            return False if complete else None
        if event.type == "message.appended" and p.get("status", "completed") == "completed":
            messages.append(p.get("message"))
        elif event.type == "context.rebased":
            replied = replied or answered(messages, receipt)
            messages = [x.get("message", x) for x in p.get("messages") or []]
    # A crash can leave the completed reply but no final turn event. Never count the request alone.
    return True if replied or answered(messages, receipt) else None
