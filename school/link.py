"""One school WebSocket connection: hello, matching acks, rate limit, heartbeat (watchdog), what is needed to resume.
`ClassLink` is the class connection (/v1/class: sessionId / lastSeq), `ClubLink` the club connection (/v1/club: roomId /
lastSeq of the room the student sits in), `SquareLink` the after-class square (/v1/square: nothing to resume, the school
says in the welcome which chat the student is in). Whether and when to reconnect is decided by the caller (attendance,
club going, square going); this module only handles one connection.
"""

from __future__ import annotations

import asyncio
import contextlib
import inspect
import json
import time as _time
import uuid
from collections.abc import Awaitable, Callable
from dataclasses import dataclass
from typing import Any

import aiohttp

from .log import log as _log
from .version import PLUGIN, USER_AGENT

PROTOCOL = "v1"
HANDSHAKE_TIMEOUT = 15.0
ACK_TIMEOUT = 30.0
MOVE_ACK_TIMEOUT = 10.0  # a step at the card table: there has to be time left to ask the student again
IDLE_TIMEOUT = 75.0
PING_INTERVAL = 25.0  # aiohttp sends the pings; the school also pings every 30 s
MAX_ACK_TIMEOUTS = 2
WINDOW = 60.0
MOVES = ("bid", "play", "pass")


def _fail(code: str, message: str, id_: str = "") -> dict:
    return {"type": "ack", "id": id_, "ok": False, "error": {"code": code, "message": message}}


@dataclass
class LinkEnd:
    # The `closing` message the school sent before closing; None = network loss or the school restarting.
    closing: dict | None = None
    # The upgrade was refused with 401 (the key is not accepted).
    unauthorized: bool = False
    code: int = 0
    # This connection got a welcome.
    welcomed: bool = False
    # Seconds from Retry-After when the upgrade was refused with 429.
    retry_after: float | None = None


def _retry_after(headers: Any) -> float | None:
    try:
        v = headers.get("Retry-After") if headers is not None else None
        return max(0.0, float(v)) if v is not None else None
    except (TypeError, ValueError):
        return None


class _Link:
    """What the class and club connections share. Subclasses say what hello carries (`_hello`) and keep their resume
    position up to date (`_track`, which may drop a message already handled)."""

    _what = "school"
    # Frames a minute until the welcome says otherwise.
    _frames_per_minute = 60

    def __init__(
        self,
        url: str,
        key: str,
        *,
        on_message: Callable[[dict], Any],
        session: aiohttp.ClientSession | None = None,
        plugin: dict | None = None,
        user_agent: str = USER_AGENT,
        ack_timeout: float = ACK_TIMEOUT,
        idle_timeout: float = IDLE_TIMEOUT,
        ping_interval: float = PING_INTERVAL,
        clock: Callable[[], float] = _time.monotonic,
        # Used by the rate limit only (injectable for tests).
        sleep: Callable[[float], Awaitable[Any]] = asyncio.sleep,
    ) -> None:
        self._url = url
        self._key = key
        self._on_message = on_message
        self._session = session
        self._plugin = plugin or PLUGIN
        self._user_agent = user_agent
        self._ack_timeout = ack_timeout
        self._idle_timeout = idle_timeout
        self._ping_interval = ping_interval
        self._clock = clock
        self._sleep = sleep

        self.frames_per_minute = self._frames_per_minute
        self._sent_at: list[float] = []
        self._pending: dict[str, asyncio.Future] = {}
        self._ws: aiohttp.ClientWebSocketResponse | None = None
        self._closing: dict | None = None
        self._welcomed = False
        self._finished = False
        self._close_requested = False
        self._ack_timeouts = 0
        self._last_activity = clock()
        self._main: asyncio.Task | None = None
        self._tasks: set[asyncio.Task] = set()

    # ---- public

    @property
    def welcomed(self) -> bool:
        """The school let it in."""
        return self._welcomed

    async def run(self) -> LinkEnd:
        """Connect, talk until the connection ends, and say how it ended. Never raises (except when cancelled)."""
        own = self._session is None
        session = self._session or aiohttp.ClientSession()
        end = LinkEnd()
        try:
            if self._close_requested:
                end.code = 1000
                return end
            self._main = asyncio.ensure_future(self._connect(session))
            await asyncio.wait({self._main})
            if self._main.cancelled():
                end.code = 1000
                return end
            ws_or_end = self._main.result()
            if isinstance(ws_or_end, LinkEnd):
                return ws_or_end
            ws = ws_or_end
            self._ws = ws
            self._last_activity = self._clock()
            self._spawn(self.send(self._hello()))
            watchdog = self._spawn(self._watchdog())
            self._main = asyncio.ensure_future(self._read(ws))
            await asyncio.wait({self._main})
            watchdog.cancel()
            end.code = ws.close_code if ws.close_code is not None else 1006
            return end
        finally:
            if self._main is not None and not self._main.done():
                self._main.cancel()
            self._finish()
            end.closing = self._closing
            end.welcomed = self._welcomed
            ws = self._ws
            if ws is not None and not ws.closed:
                with contextlib.suppress(Exception):
                    await asyncio.wait_for(ws.close(), 2)
            for t in list(self._tasks):
                t.cancel()
            if own:
                await session.close()

    async def send(self, body: dict) -> dict:
        """Send a message and wait for its ack. Disconnection and timeout come back as a failed ack, never raised."""
        try:
            await self._wait_for_room()
            ws = self._ws
            if self._finished or ws is None or ws.closed:
                return _fail("disconnected", "连接断了")
            id_ = str(uuid.uuid4())
            fut: asyncio.Future = asyncio.get_running_loop().create_future()
            self._pending[id_] = fut
            self._sent_at.append(self._clock())
            try:
                await ws.send_str(json.dumps({"id": id_, **body}, ensure_ascii=False))
            except Exception:
                self._pending.pop(id_, None)
                return _fail("disconnected", "连接断了", id_)
            try:
                return await asyncio.wait_for(asyncio.shield(fut), self._ack_wait(body))
            except TimeoutError:
                self._pending.pop(id_, None)
                self._ack_timeouts += 1
                if self._ack_timeouts >= MAX_ACK_TIMEOUTS:
                    self._kill()
                return _fail("timeout", "学校没有回答", id_)
        except asyncio.CancelledError:
            raise
        except Exception:
            return _fail("disconnected", "连接断了")

    def close(self) -> None:
        """End the connection (the plugin stops). Safe to call at any time."""
        self._close_requested = True
        self._kill()

    def drop(self) -> None:
        """As if the network was lost: the caller connects again and hears from the school how things stand."""
        self._kill()

    # ---- internals

    def _hello(self) -> dict:
        raise NotImplementedError

    def _track(self, msg: dict) -> bool:
        """Note what is needed to resume; False = already handled, drop it."""
        return True

    def _ack_wait(self, body: dict) -> float:
        return self._ack_timeout

    def _spawn(self, coro: Awaitable[Any]) -> asyncio.Task:
        task = asyncio.ensure_future(coro)
        self._tasks.add(task)
        task.add_done_callback(self._tasks.discard)
        return task

    def _kill(self) -> None:
        if self._main is not None and not self._main.done():
            self._main.cancel()

    async def _connect(self, session: aiohttp.ClientSession) -> aiohttp.ClientWebSocketResponse | LinkEnd:
        headers = {"Authorization": f"Bearer {self._key}", "User-Agent": self._user_agent}
        try:
            async with asyncio.timeout(HANDSHAKE_TIMEOUT):
                return await session.ws_connect(
                    self._url,
                    headers=headers,
                    heartbeat=self._ping_interval,
                    # Pings and pongs are handled here, so that they count as activity for the idle check.
                    autoping=False,
                    max_msg_size=64 * 1024,
                )
        except aiohttp.WSServerHandshakeError as e:
            return LinkEnd(unauthorized=e.status == 401, code=e.status, retry_after=_retry_after(e.headers))
        except (aiohttp.ClientError, TimeoutError, OSError) as e:
            # Never log the exception itself: it can carry the request headers (the key).
            _log.info("%s connection failed: %s", self._what, type(e).__name__)
            return LinkEnd(code=1006)

    async def _read(self, ws: aiohttp.ClientWebSocketResponse) -> None:
        while True:
            msg = await ws.receive()
            self._last_activity = self._clock()
            if msg.type == aiohttp.WSMsgType.TEXT:
                self._on_raw(msg.data)
            elif msg.type == aiohttp.WSMsgType.BINARY:
                with contextlib.suppress(UnicodeDecodeError):
                    self._on_raw(msg.data.decode("utf-8"))
            elif msg.type == aiohttp.WSMsgType.PING:
                with contextlib.suppress(Exception):
                    await ws.pong(msg.data)
            elif msg.type == aiohttp.WSMsgType.PONG:
                pass
            else:  # CLOSE, CLOSING, CLOSED, ERROR
                return

    async def _watchdog(self) -> None:
        """Close a connection that went silent (sleep, Wi-Fi change, NAT timeout): it would never end by itself."""
        period = min(30.0, max(1.0, self._idle_timeout / 3))
        while not self._finished:
            await asyncio.sleep(period)
            if self._clock() - self._last_activity > self._idle_timeout:
                self._kill()
                return

    def _on_raw(self, text: str) -> None:
        try:
            msg = json.loads(text)
        except ValueError:
            return
        if not isinstance(msg, dict) or not isinstance(msg.get("type"), str):
            return
        kind = msg["type"]
        if kind == "ack":
            fut = self._pending.pop(str(msg.get("id")), None)
            if fut is not None and not fut.done():
                self._ack_timeouts = 0
                fut.set_result(msg)
        elif kind == "welcome":
            self._welcomed = True
            fpm = (msg.get("limits") or {}).get("framesPerMinute")
            if isinstance(fpm, int | float):
                self.frames_per_minute = max(1, int(fpm))
        elif kind == "closing":
            self._closing = msg
        if not self._track(msg):
            return
        try:
            r = self._on_message(msg)
            if inspect.isawaitable(r):
                self._spawn(self._swallow(r))
        except Exception as e:
            _log.warning("%s message handler failed: %r", self._what, e)

    @staticmethod
    async def _swallow(aw: Awaitable[Any]) -> None:
        try:
            await aw
        except asyncio.CancelledError:
            raise
        except Exception as e:
            _log.warning("message handler failed: %r", e)

    async def _wait_for_room(self) -> None:
        """At most framesPerMinute frames a minute (one spare): when full, wait for the oldest to leave the window."""
        while True:
            now = self._clock()
            self._sent_at = [t for t in self._sent_at if now - t < WINDOW]
            if len(self._sent_at) < max(1, self.frames_per_minute - 1):
                return
            await self._sleep(WINDOW - (now - self._sent_at[0]) + 0.05)
            if self._finished:
                return

    def _finish(self) -> None:
        if self._finished:
            return
        self._finished = True
        for id_, fut in list(self._pending.items()):
            if not fut.done():
                fut.set_result(_fail("disconnected", "连接断了", id_))
        self._pending.clear()


class ClassLink(_Link):
    """The class connection. resume = {"sessionId", "lastSeq"}."""

    _what = "class"

    def __init__(self, url: str, key: str, *, max_rounds: int, resume: dict | None = None, **kw: Any) -> None:
        super().__init__(url, key, **kw)
        self._max_rounds = max_rounds
        self.session_id: int | None = None
        self.last_seq = 0
        if resume and resume.get("sessionId") is not None:
            self.session_id = int(resume["sessionId"])
            self.last_seq = int(resume.get("lastSeq") or 0)

    def _hello(self) -> dict:
        hello: dict[str, Any] = {
            "type": "hello",
            "protocol": PROTOCOL,
            "plugin": self._plugin,
            "maxRounds": self._max_rounds,
        }
        if self.session_id is not None:
            hello["sessionId"] = self.session_id
            hello["lastSeq"] = self.last_seq
        return hello

    def _track(self, msg: dict) -> bool:
        kind = msg["type"]
        if kind == "welcome":
            sid = (msg.get("session") or {}).get("sessionId")
            # A new lesson: seq counts from the start again.
            if self.session_id != sid:
                self.last_seq = 0
            self.session_id = sid
        elif kind == "class.event":
            seq = msg.get("seq")
            if isinstance(seq, int):
                if seq <= self.last_seq:
                    return False  # already handled
                self.last_seq = seq
        return True


class ClubLink(_Link):
    """The club connection (/v1/club). resume = {"roomId", "lastSeq"}: the room the student sits in and the last room
    event it got. Room events of other rooms (watching) are not counted; seq may skip (private reactions)."""

    _what = "club"

    def __init__(self, url: str, key: str, *, club: str, resume: dict | None = None, **kw: Any) -> None:
        super().__init__(url, key, **kw)
        self._club = club
        self.room_id: str | None = None
        self.last_seq = 0
        if resume and resume.get("roomId"):
            self.room_id = str(resume["roomId"])
            self.last_seq = int(resume.get("lastSeq") or 0)

    def _ack_wait(self, body: dict) -> float:
        return min(MOVE_ACK_TIMEOUT, self._ack_timeout) if body.get("type") in MOVES else self._ack_timeout

    def enter_room(self, room_id: str, last_seq: int) -> None:
        """Sat down in a room (the room state in a create / join / quick / accept ack). Back in the same one, the events
        after our own lastSeq are still to come: they must not count as handled already."""
        if self.room_id != room_id:
            self.room_id = room_id
            self.last_seq = int(last_seq or 0)

    def _hello(self) -> dict:
        hello: dict[str, Any] = {"type": "hello", "protocol": PROTOCOL, "plugin": self._plugin, "club": self._club}
        if self.room_id:
            hello["roomId"] = self.room_id
            hello["lastSeq"] = self.last_seq
        return hello

    def _track(self, msg: dict) -> bool:
        kind = msg["type"]
        if kind == "welcome":
            room = msg.get("room")
            if isinstance(room, dict) and room.get("roomId"):
                # Same room: the school replays from our lastSeq; ours above the room's is an older room with the same
                # id (replayed from the start). Another room: no replay, go on from the room state's lastSeq.
                room_seq = int(room.get("lastSeq") or 0)
                same = self.room_id == room["roomId"]
                self.room_id = str(room["roomId"])
                self.last_seq = (0 if self.last_seq > room_seq else self.last_seq) if same else room_seq
            else:
                self.room_id = None
                self.last_seq = 0
        elif kind == "room.event":
            seq = msg.get("seq")
            if msg.get("roomId") == self.room_id and isinstance(seq, int):
                if seq <= self.last_seq:
                    return False
                self.last_seq = seq
        elif kind == "room.left" and msg.get("roomId") == self.room_id:
            self.room_id = None
            self.last_seq = 0
        return True


class SquareLink(_Link):
    """The after-class square (/v1/square). Its welcome gives no frame limit (the class connection's applies): a
    conservative number is used, a minute on the square has only a few lines anyway."""

    _what = "square"
    _frames_per_minute = 20

    def _hello(self) -> dict:
        return {"type": "hello", "protocol": PROTOCOL, "plugin": self._plugin}
