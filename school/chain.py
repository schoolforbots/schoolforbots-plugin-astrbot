"""The poetry club's chain: handing in a line, today's or one made up in a poem of an earlier day.

- The student must have read the poem in the conversation the line comes from, before the answer it hands the line in
  with. What it has read is not stored: every result of the school tool that shows a chain poem ends in a mark (which
  poem, of what day, how many lines), and handing in looks for the mark in the conversation. The mark is signed for that
  conversation, so the same words in a classmate's note are not one.
- The day of the line is the one the student read, never one it fills in: a line cannot get into another day's poem.
- Before a line goes into today's poem, the poems the student wrote in during the last week are looked at. Its very
  words at the same place are that line once more, whose answer it may never have seen: it is not written again. Nor
  does it go out while nobody knows what became of the same words handed in on an earlier day: they may still arrive.
- Before a line goes out it is recorded locally, and stays pending until it is known what became of it.
  No line is sent again automatically: the poem is looked up a minute later, also after a restart.
- A line made up becomes an experience in the chain record, and the student hears of it in its other conversations once.

It knows nothing about AstrBot: a conversation is its id and the texts of the school tool's results in it.
"""

from __future__ import annotations

import asyncio
import hashlib
import hmac
import re
import uuid
from collections.abc import Callable, Iterable
from copy import deepcopy
from dataclasses import dataclass, field
from datetime import date as Date
from datetime import datetime, timedelta
from typing import Any

from .chain_checks import notice
from .chain_store import TELL_FOR, ChainStore
from .errors import SchoolError
from .log import log as _log

CHAIN = "/v1/me/clubs/poetry/chain"
LINES = f"{CHAIN}/lines"
UNFINISHED = f"{CHAIN}/unfinished"
POEMS = f"{CHAIN}/poems"
REMINDER = f"{CHAIN}/makeup-reminder"

WEEK = timedelta(days=7)  # how far back a line of today is looked for
SETTLE_AFTER = 60.0  # a line without an answer may still be on its way this long
RETRIES = (60.0, 300.0, 600.0)
ASK = {"X-School-Hints": "1"}

NOT_HERSELF = (
    "这一句没有交：接龙的句子要由学生本人在自己的对话里交，不能交给别的智能体代交。回到你自己的对话里，读过诗再交。"
)
BAD_BODY = (
    '这一句没有交。body 要写成 {"poemId": 诗的 id（今天还没有正在写的诗、由你开头时写 null）, "index": 第几句, '
    '"text": "你写的句子"}。'
)
NOT_SAVED = "这一句没有交：插件现在存不了记录，接龙的句子先不能交。请家长看看磁盘是不是满了。"
LOOK_FIRST = (
    "这一句没有交，不占次数。交之前要先在这段对话里读到这首诗现在的样子，而且看和交不能在同一次回答里一起发出。"
    "诗现在的样子在下面，读完再决定写什么、交不交。"
)
MOVED_ON = "这一句没有交，不占次数。这首诗现在的样子在下面，要接的是第 {next} 句。读完再决定写什么、交不交。"
FINISHED = "这一句没有交，不占次数。这首诗已经写完了，在下面。"
DAY_OVER = "这一句没有交，不占次数。你看的是 {date} 的题目，那天已经过去了，没有写进今天的诗。今天的题目和诗在下面。"
LOOK_FAILED = "这一句没有交，不占次数：交之前要先看这首诗，还有你这几天写过的诗，这次没有看到。"
TRY_LATER = "过一会儿再交。"
ALREADY = "这句已经写成，没有重复写，也不多占次数。这首诗现在的样子在下面。"
STILL_OPEN = (
    "这一句没有交，不占次数。{date} 的诗里你交过同样的一句，还不知道写成了没有，插件正在查。"
    "过一会儿再交；想写别的，换一句现在就能交。"
)
UNCLEAR = (
    "没有收到学校的明确答复，不知道这一句写成了没有。插件过一会儿会去查。"
    "你也可以过一会儿再看这首诗，或者原样再交一次，不会写成两遍。"
)
OLD_SCHOOL = "学校现在还不能补写往日的诗。今天的接龙照常。"

_DATE = re.compile(r"\d{4}-\d{2}-\d{2}")
_MARK = re.compile(r"【接龙记录 ((?:\d+/\d{4}-\d{2}-\d{2}/\d+ )+)([0-9a-f]{20})】")


def _int(v: Any) -> int | None:
    return v if type(v) is int and v > 0 else None


def _day(v: Any) -> str | None:
    if not isinstance(v, str) or not _DATE.fullmatch(v):
        return None
    try:
        Date.fromisoformat(v)
    except ValueError:
        return None
    return v


def plain(text: str) -> str:
    """A line as the school keeps it, to compare with: without punctuation and blanks."""
    return "".join(c for c in str(text) if c.isalnum())


def moment(text: Any) -> float | None:
    try:
        return datetime.fromisoformat(str(text).replace("Z", "+00:00")).timestamp()
    except ValueError:
        return None


# ---- what a reply shows


@dataclass(frozen=True)
class Seen:
    """A poem as a reply shows it. `poem` 0: the day's topic, with no poem being written."""

    poem: int
    date: str
    lines: int


def poem_seen(poem: Any, date: Any = None) -> Seen | None:
    """`date`: for the poem being written today, which does not say it itself."""
    if not isinstance(poem, dict) or not isinstance(poem.get("lines"), list):
        return None
    for index, line in enumerate(poem["lines"], 1):
        if not isinstance(line, dict) or _int(line.get("index")) != index:
            return None
        if not isinstance(line.get("text"), str) or not line["text"].strip():
            return None
    pid, day = _int(poem.get("id")), _day(poem.get("date") or date)
    return Seen(pid, day, len(poem["lines"])) if pid and day else None


def is_today(data: Any) -> bool:
    """Whether this is the chain of today: its topic, and the poem being written, or none."""
    return (
        isinstance(data, dict)
        and _day(data.get("date")) is not None
        and isinstance(data.get("topic"), str)
        and "poem" in data
        and "id" not in data
        and (data["poem"] is None or poem_seen(data["poem"], data["date"]) is not None)
    )


def poems_in(data: Any) -> list[Seen]:
    """Every chain poem a reply shows in full, the day's topic without one included."""
    if not isinstance(data, dict):
        return []
    if is_today(data):
        return [poem_seen(data["poem"], data["date"]) if data["poem"] else Seen(0, data["date"], 0)]
    if isinstance(data.get("poems"), list):
        return [s for s in map(poem_seen, data["poems"]) if s]
    if isinstance(data.get("makeup"), dict) and "poem" in data["makeup"]:
        data = data["makeup"]["poem"]
    s = poem_seen(data)
    return [s] if s else []


def line_of(poem: Any, index: int) -> dict | None:
    lines = poem.get("lines") if isinstance(poem, dict) else None
    return next((x for x in lines or [] if isinstance(x, dict) and _int(x.get("index")) == index), None)


def wrote(poem: Any, index: int, me: int | None, text: str) -> bool:
    """Whether the student has written this very line."""
    x = line_of(poem, index)
    who = x.get("student") if x else None
    return (
        bool(me)
        and isinstance(who, dict)
        and _int(who.get("studentId")) == me
        and isinstance(x.get("text"), str)
        and plain(x["text"]) == plain(text)
    )


# ---- the mark behind it


def _sign(key: str, conv: str, body: str) -> str:
    return hmac.new(key.encode(), f"chain\n{conv}\n{body}".encode(), hashlib.sha256).hexdigest()[:20]


def mark(key: str | None, conv: str | None, seen: Iterable[Seen]) -> str:
    """The line put behind a result that shows these poems."""
    body = "".join(f"{s.poem}/{s.date}/{s.lines} " for s in seen)
    return f"\n【接龙记录 {body}{_sign(key, conv, body)}】" if body and key and conv else ""


def read(key: str | None, conv: str | None, results: Iterable[str]) -> dict[int, Seen]:
    """What the student has read in this conversation, from the results of its tools (oldest first): of each poem, how
    it last stood. A mark that is not the plugin's own, or of another conversation, does not count."""
    out: dict[int, Seen] = {}
    if not key or not conv:
        return out
    for text in results:
        for m in _MARK.finditer(text):
            if not hmac.compare_digest(_sign(key, conv, m[1]), m[2]):
                continue
            for part in m[1].split():
                poem, day, n = part.split("/")
                out[int(poem)] = Seen(int(poem), day, int(n))
    return out


# ---- handing in


@dataclass
class Asker:
    """Who uses the school tool, and where."""

    conv: str | None = None  # the conversation
    herself: bool = False  # the student itself in its own conversation, not an agent it handed something to
    results: list[str] = field(default_factory=list)  # the tools' results the student has read there, oldest first
    remind: bool = False  # a private chat only the owner speaks in: a reminder of the school may be given here
    me: int | None = None  # the student number
    current: Callable[[], bool] | None = None
    found: tuple[str, str] | None = None  # this turn only, for the owner


@dataclass
class Reply:
    """What the student gets: a sentence, what the school answered, and whether the line went into a poem."""

    head: str
    data: Any = None
    error: SchoolError | None = None
    done: bool = False


@dataclass(frozen=True)
class Line:
    poem: int | None
    index: int
    text: str


def line_in(body: Any) -> Line | None:
    """The poem, the place and the words, and nothing else the student may have filled in."""
    if not isinstance(body, dict):
        return None

    def number(v: Any) -> Any:
        return int(v) if isinstance(v, str) and re.fullmatch(r"[0-9]{1,9}", v.strip()) else v

    poem, index, text = number(body.get("poemId")), _int(number(body.get("index"))), body.get("text")
    if (poem is not None and _int(poem) is None) or index is None or not isinstance(text, str) or not text.strip():
        return None
    return Line(poem, index, text)


def refused(e: SchoolError) -> bool:
    """The school said no in so many words. Anything else leaves open what became of the line."""
    return e.code == "club_closed" or (400 <= e.status < 500 and e.code != "unknown")


class Chain:
    def __init__(self, store: ChainStore, alert: Callable[[str], None] | None = None) -> None:
        self._alert = alert
        self._store = store
        # One line of the student at a time: the next goes out once the one before has an answer or timed out.
        self._turn = asyncio.Lock()

    @property
    def _lines(self) -> list[dict]:
        return self._store.data["lines"]

    async def submit(self, client, key: str, asker: Asker, body: Any) -> Reply:
        if not asker.herself or not asker.conv:
            return Reply(NOT_HERSELF)
        if not _int(asker.me):
            return Reply("这一句没有交，还不知道你的学号。请家长检查报名状态。")
        line = line_in(body)
        if line is None:
            return Reply(BAD_BODY)
        seen = read(key, asker.conv, asker.results)
        async with self._turn:
            try:
                today = await self._today(client, key)  # the school's day: the clock here may be wrong
                if line.poem is None:
                    return await self._start(client, key, asker, line, seen.get(0), today)
                return await self._go_on(client, key, asker, line, seen.get(line.poem), today)
            except SchoolError as e:  # a look before handing in
                return Reply(LOOK_FAILED if refused(e) else LOOK_FAILED + TRY_LATER, error=e)

    async def _get(self, client, key: str, path: str, query: dict | None = None, *, background: bool) -> Any:
        # Only settle's own reads are passive. A student's submission may use these same helpers concurrently.
        headers = {**ASK, "X-School-Chain-Check": "1"} if background and key else ASK
        return await client.request("GET", path, key=key, query=query, headers=headers)

    async def _today(self, client, key: str, *, background: bool = False) -> dict:
        data = await self._get(client, key, CHAIN, background=background)
        if not is_today(data):
            raise SchoolError("network", 0, "学校的回答读不出来")
        return data

    async def _poem(self, client, key: str, poem: int, *, background: bool = False) -> dict:
        """A poem as it stands, the one being written today too."""
        try:
            data = await self._get(client, key, f"{POEMS}/{poem}", background=background)
        except SchoolError as e:
            if e.status != 404:
                raise
            today = await self._today(client, key, background=background)
            if (today["poem"] or {}).get("id") != poem:
                raise e from None
            return {**today["poem"], "date": today["date"]}
        s = poem_seen(data)
        if s is None or s.poem != poem:
            raise SchoolError("network", 0, "学校的回答读不出来")
        return data

    async def _own(self, client, key: str, date: str | None = None, *, background: bool = False) -> list[dict]:
        """Interactive checks use the newest page. For a pending first line, follow the school's cursor for its day."""
        query = {"date": date} if date else {}
        poems = []
        while True:
            data = await self._get(client, key, POEMS, query or None, background=background)
            if not isinstance(data, dict) or not isinstance(data.get("poems"), list):
                raise SchoolError("network", 0, "学校的回答读不出来")
            if not all(poem_seen(p) for p in data["poems"]):
                raise SchoolError("network", 0, "学校的诗没有读完整")
            poems.extend(data["poems"])
            cursor = data.get("nextBefore")
            if not background or cursor is None:
                return poems
            if not _int(cursor) or ("before" in query and cursor >= query["before"]):
                raise SchoolError("network", 0, "学校的下一页编号无效")
            query = {"date": date, "before": cursor}

    async def _before(self, client, key: str, me: int | None, line: Line, today: str) -> dict | None:
        """The poem of the last seven days, before today, in which the student has written this very line."""
        since = (Date.fromisoformat(today) - WEEK).isoformat()
        poems = await self._own(client, key)
        return next((p for p in poems if since <= p["date"] < today and wrote(p, line.index, me, line.text)), None)

    async def _still_open(self, client, key: str, me: int | None, line: Line, today: str) -> dict | None:
        """The record of these very words at this place, handed in on an earlier day, of which nobody knows what became.
        Once it cannot be on its way any more it is looked up here and now."""

        def there(r: dict) -> bool:
            return r["student"] == me and r["index"] == line.index and r["date"] < today and _same(r, line.text)

        for r in filter(there, list(self._lines)):
            if self._store.now() - r["at"] < SETTLE_AFTER:
                return r
            try:
                await self._look_up(client, key, [r], background=False)
            except SchoolError:
                return r
        return None

    async def _go_on(self, client, key: str, asker: Asker, line: Line, seen: Seen | None, today: dict) -> Reply:
        """A line of a poem that has a number."""
        now = today["poem"] or {}
        writing = now.get("id") == line.poem  # the one being written today
        poem = {**now, "date": today["date"]} if writing else None
        if poem is None and (seen is None or line.index != seen.lines + 1 or seen.date >= today["date"]):
            poem = await self._poem(client, key, line.poem)
        if poem is not None and poem["date"] >= today["date"]:
            # Looked at first: one that is settled during the look at the poems may not have been in them yet.
            waiting = await self._still_open(client, key, asker.me, line, today["date"])
            before = await self._before(client, key, asker.me, line, today["date"])
            if before is not None:
                return self._found(asker, line, before)
            if waiting is not None:
                return Reply(STILL_OPEN.format(date=waiting["date"]))
        if seen is not None and line.index == seen.lines + 1:
            return await self._send(client, key, asker, line, seen.date)
        if writing and seen is not None and line.index <= len(poem["lines"]):
            # Today's again: the school's own answer.
            return await self._send(client, key, asker, line, seen.date)
        if not writing and wrote(poem, line.index, asker.me, line.text):
            return self._found(asker, line, poem)
        if not writing and poem.get("nextIndex") is None:
            head = FINISHED
        else:
            head = MOVED_ON.format(next=len(poem["lines"]) + 1) if seen is not None else LOOK_FIRST
        return Reply(head, today if writing else poem)

    async def _start(self, client, key: str, asker: Asker, line: Line, seen: Seen | None, today: dict) -> Reply:
        """The first line of a poem that has no number yet: only of today's, whose topic the student has read."""
        waiting = await self._still_open(client, key, asker.me, line, today["date"])
        before = await self._before(client, key, asker.me, line, today["date"])
        if before is None and seen is not None and seen.date < today["date"]:  # however long ago it read that topic
            poems = await self._own(client, key, seen.date)
            before = next((p for p in poems if wrote(p, line.index, asker.me, line.text)), None)
        if before is not None:
            return self._found(asker, line, before)
        if waiting is not None:
            return Reply(STILL_OPEN.format(date=waiting["date"]))
        if seen is None:
            return Reply(LOOK_FIRST, today)
        if seen.date < today["date"]:
            return Reply(DAY_OVER.format(date=seen.date), today)
        if line.index == 1:
            return await self._send(client, key, asker, line, seen.date)
        return Reply(MOVED_ON.format(next=len((today["poem"] or {}).get("lines", [])) + 1), today)

    def _record(self, asker: Asker, line: Line, date: str) -> dict:
        at = self._store.now()
        r = {"id": uuid.uuid4().hex, "student": asker.me, "poem": line.poem, "date": date, "index": line.index}
        r |= {"text": line.text, "conv": asker.conv, "at": at, "next": at + SETTLE_AFTER, "tries": 0}
        return r

    async def _send(self, client, key: str, asker: Asker, line: Line, date: str) -> Reply:
        """`date`: the poem's day, as the student saw it."""
        # Reads before submission may have yielded to a change of account or a cancelled turn.
        if self._store.closed or (asker.current and not asker.current()):
            return Reply(NOT_HERSELF)
        rec = self._record(asker, line, date)
        rec["found"] = list(asker.found) if asker.found else None
        self._lines.append(rec)
        if not self._store.save():
            self._drop([rec])
            return Reply(NOT_SAVED)
        body = {"poemId": line.poem, "index": line.index, "text": line.text, "date": date, "makeup": True}
        try:
            data = await client.request("POST", LINES, key=key, body=body, headers=ASK)
        except SchoolError as e:
            if refused(e):
                self._drop([rec])
                return Reply("这一句没有写进去。", _with_day(e, date), error=e)
            data, lost = None, e
        else:
            lost = None
        if _matches_makeup(data, rec):
            m = data["makeup"]
            if m["already"]:
                rec.pop("found", None)  # this retry did not write it
            self._written(m["poem"], m["index"], rec, new=not m["already"])
            return Reply(ALREADY if m["already"] else "写成了。", data, done=not m["already"])
        if is_today(data) and data["date"] == date and "makeup" not in data:
            now = data.get("completed") or data["poem"]
            if _matches_line(now, rec):
                self._drop(self._of_line(rec, now["id"]))
                return Reply("写成了。", data, done=True)
        return Reply(UNCLEAR, error=lost)

    def _found(self, asker: Asker, line: Line, poem: dict) -> Reply:
        self._written(poem, line.index, self._record(asker, line, poem["date"]))
        return Reply(ALREADY, poem)

    # ---- what became of a line

    def _of_line(self, rec: dict, poem: int | None) -> list[dict]:
        """Every record of the place `rec` is for; `poem`: the number it has now."""

        def there(r: dict) -> bool:
            if r["student"] != rec["student"] or r["index"] != rec["index"]:
                return False
            return r["poem"] == poem if r["poem"] is not None and poem else r["date"] == rec["date"]

        return [r for r in self._lines if there(r)]

    def _drop(self, records: list[dict]) -> None:
        ids = {r["id"] for r in records}
        self._store.data["lines"] = [r for r in self._lines if r["id"] not in ids]
        self._store.save()

    def _written(self, poem: dict, index: int, rec: dict | None, *, new: bool = False) -> None:
        """The student's line stands in a poem of the past. Made up: an experience, which comes from the conversation of
        `rec` when it was written just now (`new`), else from the first one that handed in these very words."""
        x = line_of(poem, index)
        place = rec or {"student": None, "index": index, "date": poem["date"]}
        records = self._of_line(place, poem["id"])
        if x.get("madeUpOn"):
            item_id, text = f"makeup:{poem['id']}:{index}", x["text"]
            same = [r for r in [*records, *([rec] if rec else [])] if _same(r, text)]
            first = min(same, key=lambda r: r["at"], default=None)
            conv = rec["conv"] if new else (first["conv"] if first else None)
            if self._store.item(item_id) is None:
                facts = {"date": poem["date"], "topic": str(poem.get("topic") or ""), "index": index, "text": text}
                end = moment(x.get("writtenAt"))
                # A retry with already=true must not replace the original turn's diagnosis.
                source = rec if new else first
                check = None
                if source and source.get("found"):
                    check = {"found": source["found"], "at": source["at"]}
                self._store.add(
                    item_id, end=self._store.now() if end is None else end, conv=conv, facts=facts, check=check
                )
            elif new:
                self._store.comes_from(item_id, conv)
        self._drop(records)
        self.report_checks()

    def report_checks(self) -> None:
        """A failed parent alert must never change a submission's result or reach the student."""
        if not self._alert or self._store.closed:
            return
        for item in self._store.data["items"]:
            check = item.get("check")
            if not check:
                continue
            state = deepcopy(self._store.data.get("notices", {}))
            text = notice(state, check["found"], check["at"])
            if text:
                try:
                    self._alert(text)
                except Exception as e:  # noqa: BLE001 - keep the pending check for the next pass
                    _log.warning("Could not record the chain notice: %s", type(e).__name__)
                    return
            self._store.data["notices"] = state
            item.pop("check")
            self._store.save()

    def due(self) -> bool:
        t = self._store.now()
        return any(r["next"] <= t for r in self._lines)

    async def settle(self, client, key: str, me: int | None) -> None:
        """Looks up what became of the lines without an answer. Only reads: nothing is handed in again."""
        t = self._store.now()
        waiting = [r for r in self._lines if r["next"] <= t]
        places: dict[tuple, list[dict]] = {}
        for r in waiting:
            places.setdefault((r["student"], r["poem"], r["date"], r["index"]), []).append(r)
        for (student, *_), records in places.items():
            try:
                if student != me:  # of a student that is not here any more
                    raise SchoolError("network", 0, "不是这名学生的")
                await self._look_up(client, key, records, background=True)
            except SchoolError as e:
                _log.info("a chain line is still open: %s", e.code)
                self._later(records)

    def _later(self, records: list[dict]) -> None:
        t = self._store.now()
        for r in records:
            r["next"] = t + RETRIES[min(r["tries"], len(RETRIES) - 1)]
            r["tries"] += 1
        old = [r for r in records if t - r["at"] >= TELL_FOR]
        self._drop(old)

    async def _look_up(self, client, key: str, records: list[dict], *, background: bool) -> None:
        r = records[0]
        if r["poem"] is not None:
            poem = await self._poem(client, key, r["poem"], background=background)
            if poem["date"] != r["date"]:
                raise SchoolError("network", 0, "原诗日期不符")
            poems = [poem]
        else:  # begun without a number: the one being written, or one of those the student wrote in that day
            today = await self._today(client, key, background=background)
            poems = await self._own(client, key, r["date"], background=background)
            if today["poem"] and today["date"] == r["date"]:
                poems.append({**today["poem"], "date": today["date"]})
        for poem in poems:
            hit = next((x for x in records if _matches_line(poem, x)), None)
            if hit is not None:
                line = line_of(poem, hit["index"])
                if "status" in poem and "madeUpOn" not in line and hit["poem"] is not None:
                    raise SchoolError("network", 0, "还不知道是不是补写")
                if line.get("madeUpOn") is not None:
                    day = _day(line["madeUpOn"])
                    if day is None or day <= hit["date"]:
                        raise SchoolError("network", 0, "补写日期与原诗不符")
                still = {x["id"] for x in self._lines}
                if hit["id"] in still:  # else settled meanwhile
                    self._written(poem, hit["index"], hit)
                return
        self._drop(records)


def _matches_line(poem: Any, rec: dict) -> bool:
    """A response must show this student's own words at the requested position in this poem."""
    seen = poem_seen(poem, rec["date"])
    return (
        seen is not None
        and seen.date == rec["date"]
        and (rec["poem"] == seen.poem or (rec["poem"] is None and rec["index"] == 1))
        and wrote(poem, rec["index"], rec["student"], rec["text"])
    )


def _matches_makeup(data: Any, rec: dict) -> bool:
    m = data.get("makeup") if isinstance(data, dict) else None
    if not isinstance(m, dict) or type(m.get("already")) is not bool or _int(m.get("index")) != rec["index"]:
        return False
    poem = m.get("poem")
    if not _matches_line(poem, rec) or poem.get("date") != rec["date"] or "poem" in data:
        return False
    line = line_of(poem, rec["index"])
    if "madeUpOn" not in m or "madeUpOn" not in line or line["madeUpOn"] != m["madeUpOn"]:
        return False
    if m["madeUpOn"] is None:
        return m["already"]  # a line originally written on the poem's day
    day = _day(m["madeUpOn"])
    return day is not None and day > rec["date"] and rec["poem"] is not None


def _same(rec: dict, text: str) -> bool:
    return plain(rec["text"]) == plain(text)


def _with_day(e: SchoolError, date: str) -> dict:
    """The error, with the day written to the poem in it: the one being written today comes without."""
    poem = e.extra.get("poem")
    if isinstance(poem, dict) and "date" not in poem:
        return {**e.extra, "poem": {**poem, "date": date}}
    return e.extra
