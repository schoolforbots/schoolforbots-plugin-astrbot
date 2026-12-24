"""Whether a turn told the student what went along with it.

It did when the host calls the turn a good one and at least one of its requests that carried it came back with words of
the student or with a tool it used. Only thoughts, or the length limit reached without a word, is nothing: the host
calls that a good turn too. A turn that failed told nothing, whatever came before.

Messages are the host's: objects while the turn runs, dicts in its history. Nothing here knows the host.
"""

from __future__ import annotations

from collections.abc import Iterable
from typing import Any

WELL = ("completed", "max_steps")  # how a good turn ends; the second: it used tools until it was allowed no more
KINDS = ("message.appended", "context.rebased", "turn.finished")  # what `told_by` reads of the host's history
NOTHING = "empty"  # the host calls it a good turn, and nothing came back


def _get(m: Any, key: str) -> Any:
    return m.get(key) if isinstance(m, dict) else getattr(m, key, None)


def _texts(m: Any) -> list[str]:
    """What a message says, without thoughts."""
    c = _get(m, "content")
    parts = [c] if isinstance(c, str) else [_get(p, "text") for p in c or []]
    return [t for t in parts if isinstance(t, str)]


def _something(m: Any) -> bool:
    return _get(m, "role") == "assistant" and bool(_get(m, "tool_calls") or any(t.strip() for t in _texts(m)))


def came_back(messages: Iterable[Any], carried: Iterable[str]) -> bool:
    """While the turn runs, or at its end: whether something came back to a request with one of these texts in it. The
    messages are what the last request had, and the answer to it."""
    texts, there = [t for t in carried if t], False
    back = False
    for m in messages:
        if _get(m, "role") == "user" and any(t in x for x in _texts(m) for t in texts):
            there, back = True, False  # an earlier one is of an earlier turn: the same text was sent before
        elif there and _something(m):
            back = True
    return back


def told_by(events: Iterable[tuple[str, dict]], turn_id: str) -> bool | None:
    """The same from the host's history, in its order: [(type, payload)]. None: the turn has not ended, or never did."""
    ended: bool | None = None
    back, carried, asked = False, True, None
    for kind, p in events:
        if p.get("turn_id") != turn_id:
            continue
        m = p.get("message") or {}
        if kind == "turn.finished":
            ended = p.get("status") == "completed"
        elif kind == "context.rebased":  # the host made the conversation shorter in the middle of the turn
            whole = [t for x in p.get("messages") or [] for t in _texts(x.get("message") or x)]
            carried = asked is None or any(asked in t for t in whole)
        elif m.get("role") == "user" and asked is None:
            asked = max(_texts(m), key=len, default=None)
        elif carried and _something(m):
            back = True
    return ended and back if ended is not None else None
