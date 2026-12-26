"""The student's Dou Dizhu club loop: a member? → school calendar (are the clubs open, when do they close) → no lesson
going on, within the club hours, not played enough today → connect and play → when cut off, wait or reconnect by the
reason ("club disconnect reasons" in the school's API documentation).

Whether the student is a member is the owner's decision (`/school club`); the plugin never joins by itself. On school
days the clubs close during lessons (from the doors opening to the end of each slot), but not for the weekend study: so
the plugin itself keeps club and class apart. `lesson_at()` says when the doors of the student's next lesson open
(`Attendance.next_doors`); from LESSON_LEAD before then no new game is started, and the game going on is played to the
end before the student leaves for the classroom. A lesson going on is checked too.

How many games a day and the club hours are the owner's settings (read at use time; defaults: one game a day,
between 15:00 and 18:00 school time; no hours = whenever the club is open; 0 games = do not go).
"""

from __future__ import annotations

import asyncio
import contextlib
import inspect
import random as _random
from collections.abc import Awaitable, Callable
from dataclasses import dataclass
from datetime import UTC, date, datetime, timedelta
from typing import Any

from .calendar import backoff_ms, fmt_time, maintenance_text, parse_time, school_midnight, school_tz
from .clock import now
from .clubtable import ClubTable
from .doudizhu import GAME, record_from_school
from .errors import SchoolError
from .link import ClubLink, LinkEnd
from .log import log as _log
from .settings import Hours, hours_end, hours_text, next_start

CLUB = GAME
CLUB_NAME = "斗地主社"
MIN = 60.0
HOUR = 60 * MIN
SPREAD = 30.0  # when the club opens again, plugins spread out over this many seconds
GAMES_PER_DAY = 1  # default of the setting
CLUB_HOURS = ("15:00", "18:00")  # school time, default of the setting
MAX_GAMES_KEPT = 20  # and all of the last KEEP_GAMES seconds
KEEP_GAMES = 14 * 24 * HOUR
NO_RESULT = 30 * MIN  # a game nobody heard the end of, and the school has no record of it

# From this long before the doors of the student's next lesson open, no new game: a game takes a while (bidding, then
# a few minutes of play, longer with slow thinkers), and the one going on is played to the end before going to class.
LESSON_LEAD = 20 * MIN
LESSON_SOON_TEXT = "快上课了，这局打完就去教室。"

REPLACED_TEXT = "同一个学生在别处也连上了斗地主社，这台 AstrBot 一小时内先不去。是不是开了两个 AstrBot？"


@dataclass
class ClubStatus:
    phase: str = "starting"  # off / not-eligible / closed / waiting / playing / done-today / maintenance / offline
    message: str = "正在启动"
    updated_at: float = 0.0


class ClubGoing:
    """`think(purpose, text, deadline)` is the student's own turn, as in class. `busy()` says a lesson is going on."""

    def __init__(
        self,
        client: Any,
        store: Any,
        *,
        think: Callable[[str, str, float], Awaitable[str | None]],
        herself: Callable[[], str | None] | None = None,
        can_open: Callable[[], Awaitable[str | None]] | None = None,
        diary: Any = None,
        tell_over: Callable[[dict, str], Awaitable[Any]] | None = None,
        settle_plays: Callable[[], Awaitable[Any]] | None = None,
        busy: Callable[[], bool] | None = None,
        lesson_at: Callable[[], float | None] | None = None,
        alert: Callable[[str], Any] | None = None,
        games_per_day: Callable[[], int] | None = None,
        hours: Callable[[], Hours] | None = None,
        make_link: Callable[..., Any] | None = None,
        clock: Callable[[], float] = now,
        rand: Callable[[], float] = _random.random,
        sleep: Callable[[float], Awaitable[Any]] = asyncio.sleep,
    ) -> None:
        self.client = client
        self.store = store
        self._think = think
        self._busy = busy or (lambda: False)
        self._lesson_at = lesson_at or (lambda: None)
        self._games_per_day = games_per_day or (lambda: GAMES_PER_DAY)
        self._hours = hours or (lambda: CLUB_HOURS)
        self._alert_fn = alert
        self._herself = herself or (lambda: None)
        self._can_open = can_open
        self._diary = diary
        self._tell_over = tell_over
        self._settle_plays = settle_plays
        self._make_link = make_link or self._default_link
        self._clock = clock
        self._rand = rand
        self._sleep_fn = sleep
        self.status = ClubStatus(updated_at=clock())
        self.table: ClubTable | None = None  # the table of the visit going on
        self.last_table: ClubTable | None = None  # kept after the visit, for the note after a game
        self.member: bool | None = None  # None = not asked yet
        self._cal: dict | None = None
        self._link: Any = None
        self._task: asyncio.Task | None = None
        self._wake: asyncio.Event | None = None
        self._stopped = False
        self._seat_asked_on: str | None = None
        self._bg: set[asyncio.Task] = set()

    # ---- control

    @property
    def running(self) -> bool:
        return self._task is not None and not self._task.done()

    def start(self) -> None:
        if self._stopped or self.running:
            return
        s = self.store.load()
        if s is None or not s.student_id:
            return
        self._task = asyncio.ensure_future(self.run())

    def poke(self) -> None:
        """Look again now (joined or left the club, school turned on or off, key changed). At the table and no longer
        wanted there (left the club, school turned off): leave once no game is going on."""
        if self.table is not None and not self.want_more():
            self.table.wind_down()
        if self._wake is not None:
            self._wake.set()
        if not self.running:
            self.start()

    def set_member(self, member: bool) -> None:
        """The owner joined or left the club (`/school club`). Leaving: the game going on is played to the end."""
        self.member = member
        self.poke()

    async def stop(self) -> None:
        self._stopped = True
        await self._halt()
        self._set("stopped", "插件停了")

    async def _halt(self) -> None:
        if self.table is not None:
            self.table.stop()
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

    # ---- for /school and the owner's chat

    def where(self) -> str | None:
        """Where at the club the student is right now (for `/school`); None when not at the club."""
        return self.table.where() if self.table is not None else None

    # ---- helpers

    def _set(self, phase: str, message: str) -> None:
        self.status = ClubStatus(phase, message, self._clock())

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

    def _default_link(self, *, key: str, resume: dict | None, on_message: Callable[[dict], Any]) -> ClubLink:
        return ClubLink(self.client.ws_url("/v1/club"), key, club=CLUB, resume=resume, on_message=on_message)

    def _club_state(self) -> dict:
        s = self.store.load()
        if s is None:
            return {}
        if not isinstance(s.club, dict):
            s.club = {}
        return s.club

    def _save(self) -> None:
        s = self.store.load()
        if s is not None and not self._stopped:
            self.store.save(s)

    def _put(self, name: str, value: Any) -> None:
        state = self._club_state()
        if state.get(name) != value:
            state[name] = value
            self._save()

    def today(self) -> str:
        """The school's date, from the latest calendar (Beijing time until one was read)."""
        tz = school_tz((self._cal or {}).get("timezone"))
        return datetime.fromtimestamp(self._clock(), UTC).astimezone(tz).date().isoformat()

    def games_on(self, day: str) -> int:
        return sum(1 for g in self._club_state().get("games") or [] if g.get("date") == day)

    def games_per_day(self) -> int:
        try:
            return max(0, int(self._games_per_day()))
        except Exception:
            return GAMES_PER_DAY

    def hours(self) -> Hours:
        try:
            return self._hours()
        except Exception:
            return CLUB_HOURS

    def schedule_text(self) -> str:
        """For the owner: when the student goes (by the settings)."""
        h = self.hours()
        when = f"每天学校时间 {hours_text(h)} 之间" if h else "每天社团开着的时候"
        return f"{when}（社团开着、没在上课）它会去打 {self.games_per_day()} 局"

    def _tz(self) -> Any:
        return school_tz((self._cal or {}).get("timezone"))

    def _in_hours(self) -> bool:
        return hours_end(self._clock(), self.hours(), self._tz()) is not None

    def _next_hours(self) -> float:
        return next_start(self._clock(), self.hours(), self._tz())

    def _tomorrow(self) -> float:
        tomorrow = (date.fromisoformat(self.today()) + timedelta(days=1)).isoformat()
        return school_midnight(tomorrow, (self._cal or {}).get("timezone"))

    def _skipped_today(self) -> bool:
        return self._club_state().get("skipped_on") == self.today()

    def _lesson_doors(self) -> float | None:
        try:
            at = self._lesson_at()
        except Exception:
            return None
        return float(at) if isinstance(at, int | float) else None

    def _lesson_soon(self) -> bool:
        """The doors of the student's next lesson open within LESSON_LEAD (or the lesson is on)."""
        at = self._lesson_doors()
        return at is not None and at - self._clock() < LESSON_LEAD

    def want_more(self) -> bool:
        """Play on: still a member, not skipping today, not played enough today, within the club hours, no lesson
        soon."""
        s = self.store.load()
        if self._stopped or s is None or not s.enabled or self.member is False or self._skipped_today():
            return False
        if self._lesson_soon():
            return False
        return self.games_on(self.today()) < self.games_per_day() and self._in_hours()

    def _on_game(self, record: dict) -> None:
        state = self._club_state()
        games = [g for g in state.get("games") or [] if g.get("game_id") != record.get("game_id")]
        games.insert(0, record)
        old = self._clock() - KEEP_GAMES
        state["games"] = [g for i, g in enumerate(games) if i < MAX_GAMES_KEPT or (g.get("at") or 0) >= old]
        self._save()

    def _on_seat(self, go: bool | None) -> None:
        """Yes or no holds for the day; no answer does not."""
        if go is None:
            return
        self._seat_asked_on = self.today()
        if not go:
            self._put("skipped_on", self.today())

    def _on_pause(self, seconds: float, why: str) -> None:
        self._put("hold", {"until": self._clock() + seconds, "reason": why})
        self._set("waiting", why)

    async def unfinished(self) -> None:
        """A game whose end was not heard (cut off, restarted): the school's own record has it. Not found for a while:
        it is kept without a result."""
        o = self._diary.open_game if self._diary is not None else None
        key = self.store.get_key()
        if not o or not key or self.table is not None:
            return
        r = await self.client.request("GET", f"/v1/me/clubs/{CLUB}/games", key=key, query={"limit": 20})
        games = (r.get("games") if isinstance(r, dict) else None) or []
        g = next((g for g in games if isinstance(g, dict) and g.get("gameId") == o["game"]), None)
        if self.table is not None or self._diary.open_game is not o:
            return
        if g is not None:
            end = parse_time(g.get("endedAt")) or self._clock()
            day = datetime.fromtimestamp(end, UTC).astimezone(self._tz()).date().isoformat()
            record, facts = record_from_school(g, day, end)
            self._on_game({**record, "mates": o["mates"]})
            self._diary.game_over(o["game"], end=end, facts={**facts, "mates": o["mates"]})
        elif self._clock() - o["at"] > NO_RESULT:
            facts = {"result": "unknown", "line": "没收到结果。", "mates": o["mates"]}
            self._diary.game_over(o["game"], end=self._clock(), facts=facts)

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
                if isinstance(e, SchoolError):
                    self._set("offline", f"连不上学校，过一会儿再试（{e.message}）")
                else:
                    self._set("offline", f"出错了：{e or type(e).__name__}")
                    _log.exception("club loop failed")
                await self._nap(max(backoff_ms(failures, self._rand) / 1000, 5 * MIN if failures >= 5 else 0))

    async def once(self) -> float:
        """One pass. Returns how many seconds to wait before the next."""
        s = self.store.load()
        key = self.store.get_key()
        if s is None or not s.student_id or not key:
            self._set("off", "还没报名。")
            return 6 * HOUR
        if not s.enabled:
            self._set("off", "暂停上学了，社团也不去。")
            return 6 * HOUR
        why = self._herself()
        if why:  # only the student itself goes: without its own persona and memory, it does not go at all
            self._set("not-herself", why)
            return 10 * MIN
        now = self._clock()
        hold = self._club_state().get("hold")
        if isinstance(hold, dict) and isinstance(hold.get("until"), int | float):
            if hold["until"] > now:
                self._set("waiting" if self.status.phase == "starting" else self.status.phase, str(hold.get("reason")))
                return min(hold["until"] - now, HOUR)
            self._put("hold", None)
        if self._busy():
            self._set("closed", "正在上课，下课以后再去社团。")
            return 5 * MIN
        if self._lesson_soon():
            self._set("waiting", "快上课了，下课以后再去斗地主社。")
            return 5 * MIN
        try:
            m = await self.client.request("GET", f"/v1/me/clubs/{CLUB}", key=key)
        except SchoolError as e:
            if e.code == "unauthorized":
                self._set("not-eligible", "学校不认这把钥匙了。")
                return 6 * HOUR
            raise
        self.member = bool(isinstance(m, dict) and m.get("member"))
        if not self.member:
            self._set("off", "没有入社。")
            return 6 * HOUR
        cal = await self.client.request("GET", "/v1/school-calendar")
        cal = cal if isinstance(cal, dict) else {}
        self._cal = cal
        clubs = cal.get("clubs")
        if not isinstance(clubs, dict):
            self._set("closed", "学校还没有开社团。")
            return 6 * HOUR
        if not clubs.get("enabled", True):
            self._set("closed", "学校暂时关掉了社团。")
            return HOUR
        if cal.get("maintenance"):
            self._set("maintenance", maintenance_text(cal["maintenance"], now))
            return 20 + self._rand() * 20
        for c in clubs.get("closures") or []:
            start, end = parse_time(c.get("startsAt")), parse_time(c.get("endsAt"))
            if start is not None and end is not None and start <= now < end:
                self._set("closed", f"社团现在关门（上课时间），{fmt_time(end)} 再开。")
                return min(end - now + self._rand() * SPREAD, HOUR)
        today = self.today()
        if self._skipped_today():
            self._set("done-today", "今天它不想去打牌，明天再说。")
            return min(max(self._tomorrow() - now, MIN), HOUR)
        per_day = self.games_per_day()
        if per_day <= 0:
            self._set("off", "设置里一天最多几局是 0，不去斗地主社。")
            return HOUR
        if self.games_on(today) >= per_day:
            self._set("done-today", f"今天的 {per_day} 局打完了，明天再去。")
            return min(max(self._tomorrow() - now, MIN), HOUR)
        if not self._in_hours():
            nxt = self._next_hours()
            self._set("waiting", f"社团活动时间是每天 {hours_text(self.hours())}，{fmt_time(nxt)} 再去。")
            return min(max(nxt - now, 1.0), HOUR)
        if self._busy() or self._lesson_soon():  # meanwhile: asking the school took a moment
            return MIN
        return await self.play(key)

    async def play(self, key: str) -> float:
        """Connect and play; reconnect by the rules until it has played enough, the club closed, or the school said not
        to come back. One table for the whole visit, so a game survives a reconnect."""
        failures = 0
        done = False

        def finished() -> None:
            nonlocal done
            done = True
            if self._link is not None:
                self._link.close()

        def on_room(room_id: str, last_seq: int) -> None:
            if self._link is not None and hasattr(self._link, "enter_room"):
                self._link.enter_room(room_id, last_seq)
                last_seq = self._link.last_seq
            self._put("resume", {"roomId": room_id, "lastSeq": last_seq})

        def on_game(record: dict) -> None:
            self._on_game(record)
            link = self._link
            if link is not None and getattr(link, "room_id", None):  # after a restart this game is not shown again
                self._put("resume", {"roomId": link.room_id, "lastSeq": link.last_seq})

        async def send(body: dict) -> dict:
            link = self._link
            if link is None:
                return {"type": "ack", "id": "", "ok": False, "error": {"code": "disconnected", "message": "连接断了"}}
            return await link.send(body)

        def reconnect() -> None:
            if self._link is not None:
                self._link.drop()

        table = ClubTable(
            self._think,
            send,
            want_more=self.want_more,
            today=self.today,
            on_room=on_room,
            on_game=on_game,
            on_done=finished,
            seat_asked=lambda: self._seat_asked_on == self.today(),
            on_seat=self._on_seat,
            can_open=self._can_open,
            on_sit=self._diary.settle_square if self._diary is not None else None,
            on_pause=self._on_pause,
            diary=self._diary,
            tell_over=self._tell_over,
            settle_plays=self._settle_plays,
            reconnect=reconnect,
            clock=self._clock,
            rand=self._rand,
        )
        self.table = self.last_table = table

        async def lesson_soon() -> None:
            # Read the time again every so often: the next lesson may change (the owner's weekend switch, the school
            # moving it) while at the table.
            while True:
                at = self._lesson_doors()
                now = self._clock()
                if at is not None and at - LESSON_LEAD <= now:
                    break
                target = now + 10 * MIN if at is None else min(at - LESSON_LEAD, now + 10 * MIN)
                await self._sleep_fn(max(0.0, target - now))
            _log.info("club: a lesson soon, leaving after the game")
            self._set("playing", f"在斗地主社，{LESSON_SOON_TEXT}")
            table.wind_down()

        watch = asyncio.ensure_future(lesson_soon())
        try:
            while not self._stopped and not done:
                self._set("playing", f"在斗地主社，{LESSON_SOON_TEXT}" if self._lesson_soon() else "在斗地主社")
                resume = self._club_state().get("resume")
                link = self._make_link(
                    key=key, resume=resume if isinstance(resume, dict) else None, on_message=table.handle
                )
                self._link = link
                try:
                    end: LinkEnd = await link.run()
                finally:
                    self._link = None
                if self._stopped:
                    return MIN
                if end.welcomed:
                    failures = 0
                room_id = getattr(link, "room_id", None)
                self._put("resume", {"roomId": room_id, "lastSeq": link.last_seq} if room_id else None)
                if done:
                    self._put("resume", None)
                    return 1.0
                if end.unauthorized:
                    self._set("not-eligible", "学校不认这把钥匙了。")
                    return MIN
                c = end.closing
                if c:
                    reason = c.get("reason")
                    message = str(c.get("message") or "")
                    _log.info("club closed the connection: %s", reason)
                    if reason == "club_closed":
                        reopen = parse_time(c.get("reopensAt"))
                        until = (reopen if reopen is not None else self._clock() + 10 * MIN) + self._rand() * SPREAD
                        self._put("hold", {"until": until, "reason": f"社团关门了，{fmt_time(until)} 再开。"})
                        self._put("resume", None)
                        self._set("closed", message)
                        return MIN
                    if reason == "maintenance":
                        self._set("maintenance", message)
                        return 5 + self._rand() * 10
                    if reason == "replaced":
                        self._put("hold", {"until": self._clock() + HOUR, "reason": REPLACED_TEXT})
                        self._alert(REPLACED_TEXT)
                        self._set("waiting", REPLACED_TEXT)
                        return MIN
                    if reason in ("suspended", "expelled"):
                        hours = 24 if reason == "expelled" else 1
                        self._put("hold", {"until": self._clock() + hours * HOUR, "reason": message})
                        self._set("not-eligible", message)
                        return MIN
                    if reason == "not_member":
                        self.member = False
                        self._put("resume", None)
                        self._alert(f"{CLUB_NAME}：{message}")
                        self._set("off", message)
                        return MIN
                # Network loss or the club service restarting: reconnect, waiting longer each time, with roomId and
                # lastSeq (a seat in a game is kept). A restart cuts everyone at once: spread out more.
                failures += 1
                self._set("offline", "和斗地主社的连接断了，马上重连")
                extra = 5 + self._rand() * SPREAD if c and c.get("reason") == "service_stopping" else 0
                wait = backoff_ms(failures, self._rand) / 1000 + extra
                if end.retry_after is not None:
                    wait = max(wait, end.retry_after)
                await self._nap(wait)
            return 1.0 if done else MIN
        finally:
            watch.cancel()
            table.stop()
            self.table = None
            if self._diary is not None and not self._stopped:  # stopped by a reload: it will be back
                self._diary.leave("club")
