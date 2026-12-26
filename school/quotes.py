"""Keeping classmates' own words out of what the student is told later: whom it talked with and what came of it, not
what they said. A sentence that has 10 characters in a row (blanks and punctuation aside) in common with something a
classmate said is left out. Names do not count, nor does what also stands in the lesson's text (the passages: what the
teacher says does not make a classmate's words the lesson's).
"""

from __future__ import annotations

import re
from collections.abc import Iterable

from .prompts import WRITTEN, name_forms, without_names

RUN = 10
_BREAK = "\0"
_SENTENCE = re.compile(r"[^。！？!?；;\n]*(?:[。！？!?；;]+[”’」』）)\"']*|\n+|$)")


def _chars(text: str, names: list[str]) -> list[tuple[str, int]]:
    """The characters that count, with where they stand; a name becomes one mark that equals nothing. A student's
    number never counts: the student may have been given the words without it (`numbers_once`)."""
    out: list[tuple[str, int]] = []
    i = 0
    while i < len(text):
        name = next((n for n in names if text.startswith(n, i)), None)
        if name is not None:
            out.append((_BREAK, i))
            i += len(name)
            continue
        number = WRITTEN.match(text, i)
        if number is not None:
            i = number.end()
            continue
        if text[i].isalnum():
            out.append((text[i].lower(), i))
        i += 1
    return out


def _runs(text: str, names: list[str]) -> set[str]:
    s = "".join(c for c, _ in _chars(text, names))
    return {s[i : i + RUN] for i in range(len(s) - RUN + 1) if _BREAK not in s[i : i + RUN]}


def without_quotes(text: str, said: Iterable[str], *, names: Iterable[str] = (), lesson: Iterable[str] = ()) -> str:
    """`text` without the sentences that repeat what classmates `said`; empty when nothing is left."""
    names = list(names)
    forms = name_forms(names)
    theirs: set[str] = set()
    for line in said:
        theirs |= _runs(str(line), forms)
    for line in lesson:
        theirs -= _runs(str(line), forms)
    if not theirs or not text:
        return text
    chars = _chars(text, forms)
    s = "".join(c for c, _ in chars)
    hit: set[int] = set()
    for i in range(len(s) - RUN + 1):
        if s[i : i + RUN] in theirs:
            hit |= {at for _, at in chars[i : i + RUN]}
    if not hit:
        return text
    # A name and its number are one: a mark in it does not end the sentence.
    parts = [m.span() for m in _SENTENCE.finditer(without_names(text, names))]
    return "".join(text[i:j] for i, j in parts if not hit & set(range(i, j))).strip()
