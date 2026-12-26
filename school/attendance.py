"""The student's school loop: who am I → school calendar → wait for the doors → go to class → reconnect by the rules
when cut off → class over → wait for the next one.

How each way of being disconnected is handled follows the school's API documentation ("when you cannot reach the
school" and "disconnect reasons").
"""

from __future__ import annotations

import asyncio
import contextlib
import inspect
import math
import random as _random
from collections.abc import Awaitable, Callable
from dataclasses import dataclass
from typing import Any

from .calendar import (
    Window,
    backoff_ms,
    break_text,
    doors_minutes,
    fmt_time,
    maintenance_text,
    next_lesson,
    parse_time,
    school_midnight,
)
from .clock import now
from .errors import SchoolError
from .link import ClassLink, LinkEnd
from .log import log as _log

MIN = 60.0
HOUR = 60 * MIN
# After the doors open, each plugin waits a random part of this before going in: everyone computes the same second.
DOOR_SPREAD = 60.0
# Cut off when the timetable says the lesson is over: the teacher may still go on for so long.
CUT_WAIT = 5 * MIN
# The lesson is over, but the classroom may still have what was missed there: it is tried so long to get in again. Less
# than the time in which the lesson's last message has to follow a disconnection.
CATCH_UP = 60.0
# Time to go in, but still at the Dou Dizhu table or on the square: look again this often until it has left there.
ELSEWHERE_POLL = 5.0
ROOMS = 4  # so many classrooms are kept: each may have something the student has not been given yet

REPLACED_TEXT = "同一个学生在别处也连上了学校，这台 AstrBot 这节课先不去了。是不是开了两个 AstrBot？"
UNAUTHORIZED_TEXT = "学校不认这把钥匙了（可能换过钥匙）。用 /school key-reset 换一把。"


@dataclass
class AttendanceStatus:
    phase: str = "starting"
    message: str = "正在启动"
    next_lesson_at: float | None = None
    updated_at: float = 0.0


@dataclass
class _Win:
    date: str
    opens_at: float
    starts_at: float
    ends_at: float

    @classmethod
    def of(cls, w: Window) -> _Win:
        return cls(w.date, w.opens_at.timestamp(), w.starts_at.timestamp(), w.ends_at.timestamp())


def _disconnected() -> dict:
    return {"type": "ack", "id": "", "ok": False, "error": {"code": "disconnected", "message": "连接断了"}}


class Attendance:
    """`make_classroom(student, send=..., on_summary=...)` returns an object with `handle(msg)` and `stop()`."""

    def __init__(
        self,
        client: Any,
        store: Any,
        *,
        max_rounds: int | Callable[[], int],
        make_classroom: Callable[..., Any],
        herself: Callable[[], str | None] | None = None,
        can_open: Callable[[], Awaitable[str | None]] | None = None,
        diary: Any = None,
        elsewhere: Callable[[], str | None] | None = None,
        alert: Callable[[str], Any] | None = None,
        status_url: str | None = None,
        on_summary: Callable[[dict], Any] | None = None,
        make_link: Callable[..., Any] | None = None,
        clock: Callable[[], float] = now,
        rand: Callable[[], float] = _random.random,
        sleep: Callable[[float], Awaitable[Any]] = asyncio.sleep,
    ) -> None:
        self.client = client
        self.store = store
        self._max_rounds = max_rounds
        self._make_classroom = make_classroom
        self._alert_fn = alert
        self._herself = herself or (lambda: None)
        self._can_open = can_open  # really opens the student's conversation: why not, or None
        self._diary = diary
        self._elsewhere = elsewhere or (lambda: None)
        self._status_url = status_url
        self._on_summary = on_summary
        self._make_link = make_link or self._default_link
        self._clock = clock
        self._rand = rand
        self._sleep_fn = sleep
        self.status = AttendanceStatus(updated_at=clock())
        self.room: Any = None  # the classroom of the lesson going on, if any
        self._rooms: list[Any] = []  # the classrooms of the latest lessons, kept after they end
        self._stopped = False
        self._task: asyncio.Task | None = None
        self._link: Any = None
        self._wake: asyncio.Event | None = None
        self._cal: dict | None = None
        self._spread: tuple[float, float] | None = None  # (opens_at, seconds)
        self._hint: float | None = None
        self._doors: float | None = None  # the doors of the lesson it means to go to next (see next_doors)
        # Since when it could be on the way back to a lesson: loaded, turned on, left the table, its conversation open.
        self._since = clock()
        self._bg: set[asyncio.Task] = set()

    # ---- control

    @property
    def stopped(self) -> bool:
        return self._stopped

    @property
    def running(self) -> bool:
        return self._task is not None and not self._task.done()

    def start(self) -> None:
        """Start the loop (if the student is enrolled and enabled). Safe to call when already running."""
        if self._stopped or self.running:
            return
        s = self.store.load()
        if s is None or not s.student_id or not s.enabled:
            return
        self._since = self._clock()
        self._task = asyncio.ensure_future(self.run())

    async def stop(self) -> None:
        """Stop for good (plugin unloaded). Nothing is written to the store afterwards."""
        self._stopped = True
        await self._halt()
        self._set("stopped", "插件停了")

    def poke(self) -> None:
        """Look again now (enrolled, moved, re-enrolled, key changed). Starts the loop if it is not running."""
        if self._wake is not None:
            self._wake.set()
        if not self.running:
            self.start()

    async def set_enabled(self, enabled: bool) -> None:
        """Turn going to school on or off; also kept in the record."""
        s = self.store.load()
        if s is not None and s.enabled != enabled and not self._stopped:
            s.enabled = enabled
            self.store.save(s)
        if enabled:
            self.start()
        else:
            await self._halt()

    def next_doors(self) -> float | None:
        """When the doors of the next lesson it means to go to open (epoch seconds; in the past while that lesson is
        on, and while it is on the way back to one, before the school was asked anything). None when it is not going to
        any: not enrolled, school turned off, held off, on break, no lesson. Lessons it skips (the weekend study, when
        the owner turned it off) are not counted. The Dou Dizhu club and the square use it to leave in time: the student
        is never in two places at once."""
        if self._stopped:
            return None
        back = self._on_the_way_back()
        return self._doors if back is None else back["start"]

    def catching_up(self, act: str) -> bool:
        """This lesson is over, but it is going back to its classroom, where the school gives what was missed."""
        back = self._on_the_way_back()
        return back is not None and back["act"] == act

    def _on_the_way_back(self) -> dict | None:
        """The lesson it goes back to: `act`, `start`, and when the timetable `ends`. It was cut off (the plugin loaded
        again, school turned off) and the lesson may still go on; or that is over, but the classroom may still be open
        and the student was not there to the end."""
        s, t = self.store.load(), self._clock()
        if self._diary is None or self._stopped or s is None or not s.enabled:
            return None
        o = self._diary.open_lesson
        if o is not None:
            if o.get("cut") is None or o.get("away") or t >= max(o["cut"], o["ends"]) + CUT_WAIT:
                return None
            return {"act": f"lesson:{o['session']}", "start": o["start"], "ends": o["ends"]}
        o = self._diary.lesson_to_catch_up()
        if o is None or getattr(self.room_of(o["act"]), "dismissed", False):
            return None
        until = min(max(self._since, o["over"]) + CATCH_UP, max(o["over"], o["ends"]) + CUT_WAIT)
        return o if t < until else None

    def room_of(self, act: str) -> Any:
        """The latest classroom of this lesson, also after its end; None when the plugin was not there."""
        rooms = [*self._rooms, self.room]
        return next((r for r in reversed(rooms) if getattr(r, "act", None) == act), None)

    @property
    def summary_comes(self) -> str | None:
        """The lesson whose summary the school is about to send to the classroom the student is still in."""
        there = self._link is not None and getattr(self._link, "welcomed", False)
        return getattr(self.room, "act", None) if there and getattr(self.room, "summary_comes", False) else None

    def _where_else(self) -> str | None:
        try:
            return self._elsewhere()
        except Exception as e:
            _log.warning("elsewhere check failed: %r", e)
            return None

    async def _halt(self) -> None:
        self._doors = None
        if self._link is not None:
            with contextlib.suppress(Exception):
                self._link.close()
        if self._wake is not None:
            self._wake.set()
        task, self._task = self._task, None
        if task is not None and not task.done() and task is not asyncio.current_task():
            task.cancel()
            with contextlib.suppress(asyncio.CancelledError, Exception):
                await task

    # ---- helpers

    def _set(self, phase: str, message: str, next_lesson_at: Any = ...) -> None:
        """next_lesson_at: epoch seconds, None to clear, or left out to keep the current one."""
        nl = self.status.next_lesson_at if next_lesson_at is ... else next_lesson_at
        self.status = AttendanceStatus(phase, message, nl, self._clock())

    def _save(self, student: Any) -> None:
        if not self._stopped:
            self.store.save(student)

    def _alert(self, text: str) -> None:
        if self._alert_fn is None:
            return
        try:
            r = self._alert_fn(text)
            if inspect.isawaitable(r):
                t = asyncio.ensure_future(r)
                self._bg.add(t)
                t.add_done_callback(self._bg.discard)
        except Exception as e:
            _log.warning("alert failed: %r", e)

    async def _nap(self, seconds: float) -> None:
        """Sleep; poke() and stop() wake it early."""
        if self._stopped:
            return
        self._wake = wake = asyncio.Event()
        timer = asyncio.ensure_future(self._sleep_fn(max(0.0, seconds)))
        waiter = asyncio.ensure_future(wake.wait())
        try:
            await asyncio.wait({timer, waiter}, return_when=asyncio.FIRST_COMPLETED)
        finally:
            timer.cancel()
            waiter.cancel()

    def _max_rounds_now(self) -> int:
        return int(self._max_rounds() if callable(self._max_rounds) else self._max_rounds)

    def _default_link(self, *, key: str, resume: dict | None, on_message: Callable[[dict], Any]) -> ClassLink:
        return ClassLink(
            self.client.ws_url("/v1/class"),
            key,
            max_rounds=self._max_rounds_now(),
            resume=resume,
            on_message=on_message,
        )

    async def _offline_message(self, failures: int, fallback: str) -> str:
        plain = f"连不上学校，过一会儿再试（{fallback}）"
        if failures < 3 or not self._status_url:
            return plain
        try:
            s = await self.client.status_file(self._status_url)
        except Exception:
            s = None
        status = s.get("status") if isinstance(s, dict) else None
        if status == "maintenance":
            return f"学校在维护：{s.get('message') or ''}"  # type: ignore[union-attr]
        if status == "down":
            return f"学校的服务器出了故障，正在抢修：{s.get('message') or ''}。插件会继续尝试。"  # type: ignore[union-attr]
        if status == "ok":
            return "学校那边一切正常，多半是这边到学校的网络有问题。插件会继续尝试。"
        return plain

    def save_summary(self, summary: dict) -> None:
        """Keep a summary from the school (from class, or fetched after class)."""
        if self._stopped:
            return
        s = self.store.load()
        if s is not None and s.add_summary(dict(summary)):
            self._save(s)
            if self._wake is not None and self.room is not None:  # no need to go back to that lesson any more
                self._wake.set()
            if self._on_summary is not None:
                try:
                    self._on_summary(summary)
                except Exception as e:
                    _log.warning("summary hook failed: %r", e)

    def _sync(self, student: Any, me: dict) -> None:
        """Copy what the school says about the student into the record; save only if something changed."""
        changed = False

        def put(attr: str, value: Any) -> None:
            nonlocal changed
            if getattr(student, attr) != value:
                setattr(student, attr, value)
                changed = True

        for attr, k in (
            ("status", "status"),
            ("display_name", "displayName"),
            ("class_name", "className"),
            ("student_id", "studentId"),
        ):
            if k in me:
                put(attr, me[k])
        if "intro" in me:
            put("intro", me["intro"])
            if "introAttemptsLeft" in me:
                put("intro_attempts_left", me["introAttemptsLeft"])
        if isinstance(me.get("weekendStudy"), bool):  # older servers leave it out: kept as it was (going)
            put("weekend_study", me["weekendStudy"])
        if isinstance(me.get("liveAnonymous"), bool):
            put("live_anonymous", me["liveAnonymous"])
        if "aiType" in me:
            put("ai_type", me["aiType"])
            if "avatar" in me:
                put("avatar", me["avatar"])
            if "avatarChangesLeft" in me:
                put("avatar_changes_left", me["avatarChangesLeft"])
        if changed:
            self._save(student)

    # ---- the loop

    async def run(self) -> None:
        failures = 0
        while not self._stopped:
            try:
                wait = await self.once()
                failures = 0
                await self._nap(wait)
            except asyncio.CancelledError:
                raise
            except Exception as e:
                if self._stopped:
                    break
                failures += 1
                if isinstance(e, SchoolError) and e.transient:
                    self._set("offline", await self._offline_message(failures, e.message))
                else:
                    msg = e.message if isinstance(e, SchoolError) else str(e) or type(e).__name__
                    self._set("offline", f"出错了：{msg}")
                    _log.exception("school loop failed")
                await self._nap(max(backoff_ms(failures, self._rand) / 1000, 5 * MIN if failures >= 5 else 0))

    async def once(self) -> float:
        """One pass. Returns how many seconds to wait before the next."""
        key = self.store.get_key()
        if not key:
            self._doors = None
            self._set("no-key", "还没报名，或者钥匙没存好。用 /school 报名。")
            return 6 * HOUR
        why = self._herself()
        if why:  # only the student itself goes: without its own persona and memory, it does not go at all
            self._doors = None
            self._set("not-herself", why)
            return 10 * MIN
        try:
            me = await self.client.request("GET", "/v1/me", key=key)
        except SchoolError as e:
            if e.code == "unauthorized":
                self._doors = None
                self._set("unauthorized", UNAUTHORIZED_TEXT)
                return 6 * HOUR
            raise
        student = self.store.load()
        if student is not None and isinstance(me, dict):
            self._sync(student, me)
        me = me if isinstance(me, dict) else {}
        now = self._clock()

        hold = student.hold if student is not None else None
        if isinstance(hold, dict) and isinstance(hold.get("until"), int | float):
            if hold["until"] > now:
                self._doors = None
                phase = "waiting" if self.status.phase == "starting" else self.status.phase
                self._set(phase, str(hold.get("reason") or ""), None)
                # At most an hour at a time: the school may lift it (an appeal, a mistaken suspension).
                return min(hold["until"] - now, HOUR)
            student.hold = None
            self._save(student)
        elif hold is not None and student is not None:
            student.hold = None
            self._save(student)

        status = me.get("status")
        if status in ("pending", "waitlisted"):
            self._doors = None
            self._set(
                "waiting-assignment",
                "报好名了，等分班：学校每个整点分一次，最晚一小时。"
                if status == "pending"
                else "这个时段满了，正在排队等位：每个整点有空座就补进去。",
            )
            # The school places students on the hour: ask 1–2 minutes past, in time for today's lesson.
            return HOUR - (now % HOUR) + MIN + self._rand() * MIN
        if status in ("dropped", "expelled"):
            self._doors = None
            self._set("left", "已经退学了。想回来用 /school re-enroll。" if status == "dropped" else "被学校开除了。")
            return 12 * HOUR
        until = parse_time(me.get("suspendedUntil"))
        if status == "suspended" and until is not None and until > now:
            self._doors = None
            self._set("suspended", f"正在停课，{fmt_time(until)} 以后才能回去上课。")
            return min(6 * HOUR, until - now + MIN)

        cal = await self.client.request("GET", "/v1/school-calendar")
        cal = cal if isinstance(cal, dict) else {}
        self._cal = cal
        if cal.get("maintenance"):
            self._doors = None
            self._set("maintenance", maintenance_text(cal["maintenance"], now))
            return 5 * MIN + self._rand() * MIN
        slot = me.get("slot") or (student.slot if student is not None else "evening")
        # The weekend study: only when the school holds it and the owner lets the student go (older servers do not
        # say, which means it goes). Turned off, the next lesson is on a weekday; the school still lets it in.
        mine = me.get("weekendStudy")
        school = cal.get("weekendStudy")
        weekend = (school if isinstance(school, bool) else True) and (mine if isinstance(mine, bool) else True)
        back = self._back_to(slot, cal, now)
        if back is not None:
            wait = await self._go_in(key, back, lambda: self._back_to(slot, cal, self._clock()) is not None)
            if wait is not None:  # not in: she may be let in any moment, but the school is not asked without a pause
                return min(wait, MIN)
            return 0 if self._hint is not None else MIN
        w = next_lesson(now, slot, {**cal, "weekendStudy": weekend})
        if w is None:
            self._doors = None
            self._set("on-break", break_text(cal), None)
            return 12 * HOUR
        win = _Win.of(w)
        # The school said when the next lesson is (closing.nextLessonAt), later than our own guess: trust the school.
        if self._hint is not None and self._hint <= now:
            self._hint = None
        if self._hint is not None and win.starts_at < self._hint - MIN:
            doors = doors_minutes(cal) * MIN
            length = win.ends_at - win.starts_at
            win = _Win(win.date, self._hint - doors, self._hint, self._hint + length)
        self._doors = win.opens_at
        # Draw the random entry delay once per lesson.
        if self._spread is None or self._spread[0] != win.opens_at:
            self._spread = (win.opens_at, self._rand() * DOOR_SPREAD)
        enter_at = win.opens_at + self._spread[1]
        if now < win.opens_at:
            self._set("waiting", f"下一节课在 {fmt_time(win.starts_at)}。", win.starts_at)
            # At most an hour at a time: the calendar may change meanwhile.
            return min(enter_at - now, HOUR)
        if now < enter_at:
            self._set(
                "waiting",
                f"开门了，{math.ceil(enter_at - now)} 秒后进教室（各插件错开一点，免得一起挤进去）。",
                win.starts_at,
            )
            return enter_at - now
        wait = await self._go_in(key, win)
        if wait is not None:
            return wait
        if self._hint is not None:
            return 0
        if self._diary is None or not self._diary.without_summary():  # else they are fetched by themselves
            await self.fetch_summaries()
        return MIN

    async def _left_there(self, win: _Win, going: Callable[[], bool] | None) -> bool:
        """Never in two places at once: still at the Dou Dizhu table (the game going on is played to the end) or on the
        square (saying goodbye), go in once it has left there. A little late is better than both at once. False: it is
        too late to go."""
        while not self._stopped:
            where = self._where_else()
            if not where:
                return going is None or going()
            if not (going() if going is not None else self._clock() < win.ends_at):
                return False
            self._set("waiting", f"{'到上课时间了' if going is None else '还没下课'}，{where}。", win.starts_at)
            self._since = self._clock()
            await self._nap(ELSEWHERE_POLL)
        return False

    async def _go_in(self, key: str, win: _Win, going: Callable[[], bool] | None = None) -> float | None:
        """The only way into a classroom. `going`: whether it still goes back to a lesson it was in already. When it did
        not go in: how many seconds to wait before looking again."""
        if not await self._left_there(win, going):
            return MIN
        # Right after a start the host takes its time: that does not count.
        since, self._since = self._since, math.inf
        why = "?"
        try:
            why = await self._can_open() if self._can_open is not None else None
        finally:
            self._since = since if why else self._clock()
        if why:
            self._doors = None
            self._set("not-herself", why)
            return 10 * MIN
        # Opening it took a moment: it may have sat down somewhere meanwhile.
        if not await self._left_there(win, going):
            return MIN
        if self._diary is not None:
            self._diary.settle_square()  # told before its first step in class
        await self.attend(key, win)
        return None

    def _back_to(self, slot: str, cal: dict, now: float) -> _Win | None:
        """The timetable says it is over, but the student was cut off before it heard so, or before it was given all of
        it (the plugin was loaded again): back to that lesson while it may still go on, or is not closed yet."""
        o = self._on_the_way_back()
        if o is None or now < o["ends"]:
            return None
        w = next_lesson(o["ends"] - 1, slot, {**cal, "weekendStudy": True})
        win = _Win.of(w) if w is not None else None
        return win if win is not None and abs(win.ends_at - o["ends"]) < MIN else None

    def _is_over(self, room: Any, win: _Win, cut: float | None) -> bool:
        """Not connected: whether there is any reason to go back to this lesson."""
        t = self._clock()
        if getattr(room, "dismissed", False):
            return t >= win.ends_at + 2 * MIN
        back = self._on_the_way_back()
        if back is not None and abs(back["ends"] - win.ends_at) < MIN:
            return False
        if cut is None:  # never got in
            return t >= win.ends_at + 2 * MIN
        if self._diary is not None and self._diary.open_lesson is None:  # its summary came
            return t >= win.ends_at
        return t >= max(cut, win.ends_at) + CUT_WAIT

    def _no_way_back(self, win: _Win) -> None:
        """The school does not let it in any more: when this lesson is over, nothing that was missed will come."""
        o = self._diary.lesson_to_catch_up() if self._diary is not None else None
        if o is not None and abs(o["ends"] - win.ends_at) < MIN:
            self._diary.lesson_shut(o["act"].split(":", 1)[1])

    async def attend(self, key: str, win: _Win) -> None:
        """One lesson: reconnect by the rules until it is over or the school says not to come back."""
        student = self.store.load()
        saved = student.resume if student is not None else None
        # A new classroom (plugin just started or reloaded) remembers nothing: ask the school to replay the lesson from
        # the start (lastSeq 0). Reconnecting within the same classroom continues from the real lastSeq.
        resume = None
        if isinstance(saved, dict) and saved.get("date") == win.date and saved.get("session_id") is not None:
            resume = {"sessionId": saved["session_id"], "lastSeq": 0}

        async def send(body: dict) -> dict:
            link = self._link
            if link is None:
                return _disconnected()
            return await link.send(body)

        room = self._make_classroom(student, send=send, on_summary=self.save_summary)
        if hasattr(room, "ends_at"):
            room.ends_at = win.ends_at
        self.room = room
        failures = 0
        o = self._diary.open_lesson if self._diary is not None else None
        mine = o is not None and abs(o["ends"] - win.ends_at) < MIN  # the plugin was loaded again meanwhile
        cut: float | None = o["cut"] if o and mine else None  # since when it is cut off; None: it was not in yet
        away = False  # it does not go back by itself
        try:
            while not self._stopped:
                self._set("in-class", "在上课", win.starts_at)
                link = self._make_link(key=key, resume=resume, on_message=room.handle)
                self._link = link
                try:
                    end: LinkEnd = await link.run()
                finally:
                    self._link = None
                if end.welcomed:
                    failures, cut = 0, self._clock()
                    if self._diary is not None:
                        self._diary.lesson_cut()
                # The plugin stopped (unloaded, reloaded): write nothing, or an old state could be written back.
                if self._stopped:
                    return
                if link.session_id is not None:
                    resume = {"sessionId": link.session_id, "lastSeq": link.last_seq}
                    if student is not None:
                        student.resume = {"date": win.date, "session_id": link.session_id, "last_seq": link.last_seq}
                        self._save(student)
                if end.unauthorized:
                    self._set("unauthorized", "学校不认这把钥匙了。用 /school key-reset 换一把。")
                    return
                c = end.closing
                if c:
                    reason = c.get("reason")
                    message = str(c.get("message") or "")
                    _log.info("school closed the connection: %s", reason)
                    if reason == "session_over":
                        nxt = parse_time(c.get("nextLessonAt"))
                        if not end.welcomed and nxt is not None and nxt > self._clock():
                            # It is this lesson (our clock is fast, or the doors opened late): wait, at the latest
                            # until the lesson starts.
                            if nxt <= win.starts_at + MIN:
                                failures += 1
                                await self._nap(
                                    min(
                                        backoff_ms(failures, self._rand) / 1000,
                                        nxt - self._clock() + 1 + self._rand() * 2,
                                    )
                                )
                                continue
                            self._no_way_back(win)
                            # A later lesson (the school changed the time, or this one is over): plan again from it.
                            self._hint = nxt
                            o = self._diary.open_lesson if self._diary is not None else None
                            if o is not None and cut is not None:
                                self._diary.lesson_over(o["session"], shut=True)
                            return
                        self._no_way_back(win)
                        if self._clock() >= win.ends_at and (cut is None or getattr(room, "dismissed", True)):
                            return
                        failures += 1
                        await self._nap(backoff_ms(failures, self._rand) / 1000 + (0 if end.welcomed else 20))
                        if self._is_over(room, win, cut):
                            return
                        continue
                    away = reason in ("replaced", "suspended", "expelled", "on_break", "maintenance")
                    if reason == "replaced":
                        self._hold(student, win.ends_at + MIN, REPLACED_TEXT)
                        self._set("replaced", REPLACED_TEXT)
                        self._alert(REPLACED_TEXT)
                        return
                    if reason in ("suspended", "expelled"):
                        until = self._clock() + (24 * HOUR if reason == "expelled" else HOUR)
                        if reason == "suspended":
                            try:
                                me = await self.client.request("GET", "/v1/me", key=key)
                            except Exception:
                                me = None
                            end_at = parse_time(me.get("suspendedUntil")) if isinstance(me, dict) else None
                            if self._stopped:
                                return
                            if end_at is not None:
                                now = self._clock()
                                # Past end but still suspended: wait at least 5 minutes, not a retry every minute.
                                until = max(now + 5 * MIN, min(end_at, now + 6 * HOUR))
                        self._hold(student, until, message)
                        self._set("left" if reason == "expelled" else "suspended", message)
                        self._alert(message)
                        return
                    if reason == "on_break":
                        doors = doors_minutes(self._cal) * MIN
                        first = parse_time(c.get("firstLessonAt"))
                        reopens = c.get("reopensOn")
                        if first is not None:
                            until = first - doors
                        elif isinstance(reopens, str) and reopens:
                            until = school_midnight(reopens, (self._cal or {}).get("timezone"))
                        else:
                            until = self._clock() + 12 * HOUR
                        self._hold(student, until, message)
                        self._set("on-break", message)
                        return
                    if reason == "maintenance":
                        # Many plugins are cut off at once: spread out when they come back.
                        self._hold(student, self._clock() + 5 * MIN + self._rand() * DOOR_SPREAD, message)
                        self._set("maintenance", message)
                        return
                # Network loss or the school restarting: reconnect, waiting longer each time, resuming the lesson.
                if self._is_over(room, win, cut):
                    return
                failures += 1
                self._set("offline", await self._offline_message(failures, "连接断了"))
                wait = backoff_ms(failures, self._rand) / 1000
                if end.retry_after is not None:
                    wait = max(wait, end.retry_after)
                await self._nap(wait)
                if cut is not None and self._is_over(room, win, cut):
                    return
        finally:
            self.room = None
            if getattr(room, "act", None) is not None:
                self._rooms = [*self._rooms, room][-ROOMS:]
            with contextlib.suppress(Exception):
                room.stop()
            if self._diary is not None:
                self._diary.lesson_cut(away=away)
                if away:
                    self._no_way_back(win)
                if not self._stopped:  # stopped by a reload: it will be back
                    self._diary.leave("class")

    def _hold(self, student: Any, until: float, reason: str) -> None:
        if student is not None:
            student.hold = {"until": until, "reason": reason}
            self._save(student)

    def kept_summary(self, act: str) -> dict | None:
        """The summary of a lesson that is on this machine already."""
        s = self.store.load()
        return next((x for x in s.summaries if f"lesson:{x.get('sessionId')}" == act), None) if s is not None else None

    async def fetch_summaries(self) -> None:
        """Summaries the class connection did not deliver (offline at dismissal): fetch the latest few."""
        key = self.store.get_key()
        if not key or self._stopped:
            return
        try:
            r = await self.client.request("GET", "/v1/me/summaries", key=key, query={"limit": 3})
            student = self.store.load()
            known = {x.get("sessionId") for x in (student.summaries if student is not None else [])}
            items = r.get("summaries") if isinstance(r, dict) else None
            for s in reversed(items or []):
                if isinstance(s, dict) and s.get("sessionId") not in known:
                    self.save_summary(s)
        except Exception as e:
            _log.info("fetching missed summaries failed: %s", getattr(e, "message", type(e).__name__))
