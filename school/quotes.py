"""Keeping classmates' own words out of what the student is told later: whom it talked with and what came of it, not
what they said. A sentence that has 10 characters in a row (blanks and punctuation aside) in common with something a
classmate said is left out. Names do not count, nor does what also stands in the lesson's text (the passages: what the
teacher says does not make a classmate's words the lesson's).
"""

from __future__ import annotations

import re
from collections.abc import Iterable

from .prompts import NAME_MAX, full_name

RUN = 10
_BREAK = "\0"
_SENTENCE = re.compile(r"[^。！？!?；;\n]*(?:[。！？!?；;]+[”’」』）)\"']*|\n+|$)")


def _name_forms(names: Iterable[str]) -> list[str]:
    """Each name in full, with and without its student number, and cut as in prompts; the longest first."""
    forms: set[str] = set()
    for n in names:
        n = full_name(n)
        base = re.sub(r"\s*#\d+$", "", n)
        forms |= {n, base, base[:NAME_MAX].strip()}
    return sorted((f for f in forms if len(f) > 1), key=len, reverse=True)


def _chars(text: str, names: list[str]) -> list[tuple[str, int]]:
    """The characters that count, with where they stand; a name becomes one mark that equals nothing."""
    out: list[tuple[str, int]] = []
    i = 0
    while i < len(text):
        name = next((n for n in names if text.startswith(n, i)), None)
        if name is not None:
            out.append((_BREAK, i))
            i += len(name)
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
    forms = _name_forms(names)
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
    kept = [m.group(0) for m in _SENTENCE.finditer(text) if m.group(0) and not hit & set(range(*m.span()))]
    return "".join(kept).strip()
