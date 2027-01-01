"""Only pending chain submissions and confirmed makeups, scoped to one school and one student."""

import json
import time
from collections.abc import Callable
from datetime import date, datetime, tzinfo
from pathlib import Path

from .calendar import DEFAULT_TZ
from .log import log
from .store import _write_atomic

TELL_FOR = 7 * 86400


class ChainStore:
    def __init__(
        self, directory: Path, *, clock: Callable[[], float] = time.time, tz: Callable[[], tzinfo] = lambda: DEFAULT_TZ
    ):
        self._clock = clock
        self._tz = tz
        self._path = Path(directory) / "chain.json"
        self.closed = False
        self._claims: dict[str, tuple[str, set[str], float]] = {}
        self.data = {"lines": [], "items": []}
        try:
            data = json.loads(self._path.read_text(encoding="utf-8"))
            if not all(isinstance(data.get(k), list) for k in self.data):
                raise ValueError
            self.data = data
            self._prune()
        except FileNotFoundError:
            pass
        except (AttributeError, OSError, ValueError, KeyError, TypeError):
            # Don't overwrite unreadable pending submissions or assume that they were refused.
            self.closed = True
            self.data = {"lines": [], "items": []}
            log.warning("Cannot read the chain record; writing lines is paused.")

    def now(self) -> float:
        return self._clock()

    def today(self) -> str:
        return datetime.fromtimestamp(self.now(), self._tz()).date().isoformat()

    def _prune(self) -> None:
        cutoff = self.now() - TELL_FOR
        for key, stamp in (("lines", "at"), ("items", "end")):
            self.data[key] = [r for r in self.data[key] if r[stamp] >= cutoff]

    def save(self) -> bool:
        if self.closed:
            return False
        self._prune()
        try:
            _write_atomic(self._path, json.dumps(self.data, ensure_ascii=False))
        except OSError as e:
            log.warning("Cannot save the chain record: %s", type(e).__name__)
            return False
        return True

    def item(self, item_id: str) -> dict | None:
        return next((i for i in self.data["items"] if i["id"] == item_id), None)

    def add(self, item_id: str, *, end: float, conv: str | None, facts: dict) -> None:
        self.data["items"].append({"id": item_id, "end": end, "conv": conv, "facts": facts, "told": []})
        self.save()

    def comes_from(self, item_id: str, conv: str) -> None:
        item = self.item(item_id)
        if item is not None:
            item["conv"] = conv
            self.save()

    def line(self, item: dict) -> str:
        """Only the student's own line, never another author's contribution."""
        tz = self._tz()
        year = datetime.fromtimestamp(self.now(), tz).year

        def label(day: date) -> str:
            prefix = f"{day.year} 年 " if day.year != year else ""
            return f"{prefix}{day.month} 月 {day.day} 日"

        facts = item["facts"]
        when = label(datetime.fromtimestamp(item["end"], tz))
        of = label(date.fromisoformat(facts["date"]))
        return (
            f"{when}，你在古诗词社给 {of}的接龙诗《{facts['topic']}》补写了第 {facts['index']} 句：“{facts['text']}”。"
        )

    def claim(self, conv: str, turn: str, *, since: float = 0) -> list[str]:
        """Reserve until the host reports completion. Aborted turns can try again, including after restart."""
        if self.closed or not conv:
            return []
        now = self.now()
        self._claims = {k: v for k, v in self._claims.items() if v[2] > now}
        busy = {key for cid, ids, _ in self._claims.values() if cid == conv for key in ids}
        pending = [
            i
            for i in self.data["items"]
            if i["end"] >= now - TELL_FOR
            and (not i["told"] or i["end"] >= since)
            and conv != i["conv"]
            and conv not in i["told"]
            and i["id"] not in busy
        ]
        if pending:
            self._claims[turn] = (conv, {i["id"] for i in pending}, now + 600)
        return [f"- {self.line(i)}" for i in pending]

    def finish(self, turn: str, success: bool) -> None:
        claim = self._claims.pop(turn, None)
        if not success or not claim or self.closed:
            return
        conv, ids, _ = claim
        for item in self.data["items"]:
            if item["id"] in ids and conv not in item["told"]:
                item["told"].append(conv)
        self.save()
