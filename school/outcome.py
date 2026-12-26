"""What came of asking the student for something: it answered, it chose to say nothing, it did not answer, or the plugin
never got the question to it. The three kinds of silence are told apart in what the student is told afterwards.

`think()` returns the student's text (`[沉默]` when it chose to say nothing), or something falsy: None (it was asked and
did not answer) or an `Unsaid`.
"""

from __future__ import annotations

from collections.abc import Callable
from typing import Any

from .prompts import SILENT

CHOSE_NOT = "你选择不说"
NO_ANSWER = "没有回答"
NOT_HANDED = "插件没有转交"
TOO_LATE = "你答得太晚，没有发出去"


class Unsaid:
    """No answer in time. `handed`: the question stands in the student's conversation (it was asked). An answer that
    comes after all is not used; `late` then says so, also in a line written before but not read yet. `queued`: its
    turn never came, the time was up while the conversation was still busy with something else."""

    def __init__(self, handed: bool, queued: bool = False) -> None:
        self.handed = handed
        self.queued = queued
        self.late = False
        self.noted = False  # a line about it has been written for the student
        self.told: str | None = None  # what that line said when the student was given it

    def __bool__(self) -> bool:
        return False

    def __str__(self) -> str:
        self.told = TOO_LATE if self.late else NO_ANSWER if self.handed else NOT_HANDED
        return self.told


def answer(reply: Any) -> str | None:
    """The student's text, or None when it did not answer."""
    return reply if isinstance(reply, str) and reply.strip() else None


def handed(reply: Any) -> bool:
    """Whether what it was given stands in its conversation now (then it is not given again)."""
    return reply.handed if isinstance(reply, Unsaid) else True


def queued(reply: Any) -> bool:
    """Whether its turn never came: nothing was asked, and nothing is wrong either."""
    return isinstance(reply, Unsaid) and reply.queued


class Line:
    """A line for the student about a silence, worded when it is read: an answer may still come late."""

    def __init__(self, reply: Any, words: Callable[[str], str]) -> None:
        self._reply = reply
        self._words = words
        if isinstance(reply, Unsaid):
            reply.noted = True

    def __str__(self) -> str:
        r = self._reply
        if isinstance(r, Unsaid):
            return self._words(str(r))
        return self._words(CHOSE_NOT if r and SILENT in str(r) else NO_ANSWER)
