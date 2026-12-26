"""The school conversation as the place where the student thinks: hands it a step, waits for the answer, and knows what
became of it (answered, asked but not answered, never handed over), whether the conversation can be opened at all, and
which experiences go along with a step or back to it.

Only the student's own conversation thinks. When it cannot be opened the plugin stops and tells the owner, and looks
again every 10 minutes; nothing else ever answers in its place.

It does not know AstrBot. `host` is the adapter (main.py):
- `closed()`: why the conversation cannot be used, in words for the owner, or None
- `await conversation()`: the id of the school conversation (made when it is gone)
- `await put(turn)`: queue the turn; `refused(turn)`: the host or another plugin threw it out; `stop(turn)`: stop it
- `await handed(conv, turn_id)`: whether the turn's message stands in the conversation's history
- `await result(conv, turn_id)`: True: it told the student what went along with it (`school/heard.py`), False: it did
  not, None: nothing known; `running(turn_id)`: the turn may still end (one of the plugin before it was loaded again)
and it calls `first`, `reached` and `done` as the turn goes through the host.
"""

from __future__ import annotations

import asyncio
import re
import uuid
from collections.abc import Awaitable, Callable, Iterable
from dataclasses import dataclass, field
from typing import Any

from .clock import now
from .diary import CAST_WAIT, CLAIMED, Diary, Pack
from .heard import WELL
from .log import log as _log
from .outcome import TOO_LATE, Unsaid
from .prompts import LISTEN

POLL_S = 0.5
STOP_WAIT_S = 3.0  # a turn asked to stop is given this long to be over
PROBE_S = 20.0
SHUT_FOR = 600.0
JUST_BEGUN = 2.0  # begun and out of time so soon: the model may not have been asked yet
LOST_S = 120.0  # queued this long and the host never began it: it is not coming
BUSY_S = 10.0  # the owner was answered so long ago: the host may still be going through what queued meanwhile
FAILS_ALERT = 3
KEEP_TURNS = 3600.0
MIN_LEFT = 2.0

NOT_BEGUN = (
    "学生的学校会话打不开：AstrBot 连着两次没有让学校的消息进到学生的会话（可能是黑名单、白名单，或者别的插件拦下了）。"
    "学生先不去学校，插件每 10 分钟再试一次，能打开就自动继续。看看你的私聊在不在 AstrBot 的黑名单里、白名单有没有漏。"
)
# How the host names a model that said nothing, or took longer than the owner allows it, in place of an answer.
_NOTHING_CAME = re.compile(r"^All chat models failed: (?:EmptyModelOutputError|\w*Timeout\w*)\b")
CORRECTION = f"（更正：上一步{TOO_LATE}，学校没有收到。）"


class CannotOpen(Exception):
    """The conversation cannot be used now. The message is for the owner, never for the student."""


@dataclass
class Turn:
    """One step on its way through the host."""

    text: str
    kind: str
    conv: str
    probe: bool = False
    id: str = field(default_factory=lambda: uuid.uuid4().hex)
    at: float = 0.0
    done: asyncio.Future = field(default_factory=lambda: asyncio.get_running_loop().create_future())
    reached: bool = False  # the host began it
    began: float = 0.0  # when
    patient: bool = False  # it may stay in the queue behind a long answer to the owner: that means nothing
    expired: bool = False  # nobody waits for it any more
    lost: bool = False  # counted as never begun
    unsaid: Unsaid | None = None
    handle: Any = None  # the host's event
    step: bool = False  # the school waits for the answer
    late: list[str] = field(default_factory=list)  # corrections that go along with it
    drop: Callable[[bool], bool] | None = None  # it is not wanted any more (given whether the host began it)


@dataclass
class Answer:
    turn: Turn
    ok: bool = False
    text: str = ""
    handed: bool = False
    refused: bool = False
    reason: str = ""
    ended: float = 0.0  # when the time was up


class SchoolSession:
    def __init__(
        self,
        host: Any,
        diary: Diary,
        *,
        alert: Callable[[str], Any],
        clock: Callable[[], float] = now,
        sleep: Callable[[float], Awaitable[Any]] = asyncio.sleep,
    ) -> None:
        self.host = host
        self.diary = diary
        self._alert = alert
        self._clock = clock
        self._sleep = sleep
        self.turns: dict[str, Turn] = {}
        self._late: list[str] = []  # corrections for the next message, whatever it is about
        self._cut: list[Turn] = []  # stopped from outside with corrections: given or not, that is looked up
        self._misses = 0  # steps in a row the host never began
        self._answers: dict[str, str] = {}  # to the owner, not known to be over: turn -> its conversation
        self._busy_at = float("-inf")  # when the host last was busy with one, or began a step
        self._fails = 0
        self._shut_until = 0.0
        self._why: str | None = None
        self._opening = asyncio.Lock()
        self.sending_back = asyncio.Lock()
        self._position: Any = None  # the lesson's place, while a class step is under way

    # ---- can it be opened

    async def can_open(self) -> str | None:
        """Really opens it (a turn that stops before the model): why not, in words for the owner, or None."""
        async with self._opening:
            if self._why is not None and self._clock() < self._shut_until and self._why == NOT_BEGUN:
                return self._why
            try:
                await self.host.ready()
                for _ in range(2):
                    a = await self.turn("", PROBE_S, kind="核对", probe=True)
                    if not a.refused:
                        break
                else:
                    raise CannotOpen(NOT_BEGUN)
            except CannotOpen as e:
                self.shut(str(e))
                return str(e)
            self._open()
            return None

    def shut(self, why: str) -> None:
        self._why = why
        self._shut_until = self._clock() + SHUT_FOR
        if self.diary.notice("session"):
            self._alert(why)

    def _open(self) -> None:
        self._why = None
        self._shut_until = 0.0
        self._misses = 0
        self.diary.over("session")

    @property
    def why_closed(self) -> str | None:
        return self._why

    def _missed(self) -> None:
        """The host never began a step. Twice in a row: it cannot be opened."""
        self._misses += 1
        if self._misses >= 2:
            self.shut(NOT_BEGUN)

    async def _busy(self) -> bool:
        """Whether the host is busy with an answer to the owner, or was a moment ago: what waits behind it says nothing
        about the school conversation. The host's history has the end of a turn; `running` may say yes long after it.
        One that ended since the last look may have ended just now."""
        for turn_id, conv in list(self._answers.items()):
            if not self.host.running(turn_id) or await self.host.result(conv, turn_id) is not None:
                self._answers.pop(turn_id, None)
            self._busy_at = self._clock()
        return self._clock() - self._busy_at < BUSY_S

    async def _look_for_lost(self) -> None:
        """Steps that waited long enough and that the host never began, though nothing kept it from them."""
        if await self._busy():
            return
        for t in self.turns.values():
            if t.expired and not (t.reached or t.lost or t.patient) and self._clock() - t.at > LOST_S:
                t.lost = True
                self._missed()

    # ---- a turn

    async def turn(
        self,
        text: str,
        wait_s: float,
        *,
        kind: str,
        probe: bool = False,
        step: bool = False,
        patient: bool = False,
        claim: Iterable[str] = (),
        until: Callable[[], float] | None = None,
        drop: Callable[[bool], bool] | None = None,
        turn_id: str | None = None,
    ) -> Answer:
        """One turn in the school conversation, to its end or until the time is up (`until`: when that is, asked again
        and again; a patient one has all of it from its beginning). `drop`: whether it is not wanted any more, given
        whether it has begun. Raises CannotOpen."""
        why = self.host.closed()
        if why:
            raise CannotOpen(why)
        conv = await self.host.conversation()
        t = Turn(text, kind, conv, probe=probe, step=step, patient=patient, at=self._clock(), drop=drop)
        t.id = turn_id or t.id
        claim = list(claim)
        if claim and not self.diary.claim(conv, t.id, claim):
            return Answer(t, reason="claim")
        for k in [k for k, x in self.turns.items() if self._clock() - x.at > KEEP_TURNS]:
            del self.turns[k]
        if not probe:
            t.late = await self._corrections()
            t.text = "\n".join([*t.late, text])
        self.turns[t.id] = t
        if self._position is not None and kind == "课上":
            self._position.turn(t.id)
        if step and kind == "在斗地主社":
            self.diary.carried_by(conv, t.id)
        try:
            await self.host.put(t)
            a = await self._wait(t, until or (lambda: (t.began if patient and t.reached else t.at) + wait_s))
            if not a.ok:
                a.handed = bool(t.reached) and not probe and await self.host.handed(conv, t.id)
        except asyncio.CancelledError:
            t.expired = True
            self._cut += [t] if t.late else []
            self.host.stop(t)
            raise
        except Exception:
            self._late = t.late + self._late
            raise
        if not a.handed:
            self._late = t.late + self._late
        if claim and not a.ok and (t.done.done() or not t.reached):  # else it did not stop: `done` settles it
            self.diary.finish(t.id, False)
        if a.ok or t.reached:
            self._open()
        return a

    async def _corrections(self) -> list[str]:
        """What the student has not been told yet about its late answers."""
        for t in list(self._cut):
            if t.reached and not t.done.done():
                await asyncio.wait({t.done}, timeout=STOP_WAIT_S)
            given = t.reached and await self.host.handed(t.conv, t.id)
            if t in self._cut:
                self._cut.remove(t)
                self._late = self._late if given else t.late + self._late
        late, self._late = self._late, []
        return late

    async def _wait(self, t: Turn, until: Callable[[], float]) -> Answer:
        gone, dropped = 0, False
        while not t.done.done():
            left = until() - self._clock()
            dropped = t.expired or (t.drop is not None and t.drop(t.reached))
            if dropped or left <= 0:
                break
            await asyncio.wait({t.done}, timeout=min(POLL_S, left))
            if self._answers and self._clock() - self._busy_at >= BUSY_S:
                await self._busy()  # to know when the owner's answer ended
            # Thrown out by the host's lists or limits, or by another plugin: no word comes. Seen twice, to be sure.
            gone = gone + 1 if not t.done.done() and self.host.refused(t) else 0
            if gone >= 2:
                t.expired = t.lost = True
                return Answer(t, refused=True, reason="refused")
        if not t.done.done():
            t.expired, ended = True, self._clock()
            if t.reached:
                self.host.stop(t)
                await asyncio.wait({t.done}, timeout=STOP_WAIT_S)
            return Answer(t, reason="dropped" if dropped else "timeout", ended=ended)
        reason, text = t.done.result()
        ok = reason in (*WELL, "probe")
        return Answer(t, ok=ok, text=text or "", handed=ok, reason=reason)

    # ---- the host's hooks

    def first(self, turn_id: str) -> bool:
        """The host begins the turn. False: nobody waits for it any more, stop it before it is asked."""
        t = self.turns.get(turn_id)
        if t is None:
            return False
        self._answers.clear()  # one turn at a time in this chat
        self._busy_at = self._clock()
        if not t.expired and t.drop is not None and t.drop(False):
            t.expired = True
            return False
        t.reached, t.began = True, self._clock()
        return not t.expired

    def done(self, turn_id: str, reason: str, text: str, told: bool = True) -> None:
        """The turn is over. `told`: something came back to a request that carried what went along."""
        well = reason in WELL
        self.diary.finish(turn_id, well and told, owner_chat=False)
        if not (well and told) and (self.diary.data["carried"] or {}).get("turn") == turn_id:
            self.diary.carried_settled(False)
        t = self.turns.get(turn_id)
        if t is None or t.done.done():
            return
        if t.step and t.expired and well and text.strip():
            self._answered_late(t)
        t.done.set_result((reason, text))

    def _answered_late(self, t: Turn) -> None:
        """It could not be stopped and was answered after all: the answer is not used, and the student is told so."""
        u = t.unsaid
        if u is None:
            t.unsaid = u = Unsaid(True)
        written = u.noted and u.told is None
        u.late = u.handed = True
        if not written:
            self._late.append(CORRECTION)

    # ---- thinking

    async def think(self, kind: str, purpose: str, text: str, deadline: float | Callable[[], float]) -> str | Unsaid:
        """The student's text for a step ("" when it only used a tool), or an Unsaid. `deadline`: also a function, when
        it may still come closer while the student thinks."""
        until = deadline if callable(deadline) else (lambda: deadline)
        left = until() - self._clock()
        if left >= MIN_LEFT:
            await self.host.ready(left)  # back at the table right after a restart: the host's chats come a little later
            left = until() - self._clock()
        if left < MIN_LEFT:
            return Unsaid(False)
        if purpose != LISTEN:  # it comes every minute: others would be given up sooner than without it
            await self._look_for_lost()
        if self._why is not None and self._clock() < self._shut_until:
            return Unsaid(False)
        try:
            a = await self.turn(text, left, kind=kind, step=purpose != LISTEN, patient=purpose == LISTEN, until=until)
        except CannotOpen as e:
            self.shut(str(e))
            return Unsaid(False)
        if a.ok:
            self._fails = 0
            self.diary.over("model")
            return a.text
        _log.warning("school step %s: %s%s", purpose, a.reason, "" if a.handed else ", not handed over")
        if a.refused and not a.turn.reached:
            self._missed()
        elif a.handed and (purpose != LISTEN or self._broken(a)):
            self._fails += 1
            if self._fails >= FAILS_ALERT and self.diary.notice("model"):
                reason = "超时" if a.reason == "timeout" else "模型出错或没有内容"
                self._alert(f"学生连着 {self._fails} 次没答上来（{reason}）。看看你私聊用的模型能不能用、余额够不够。")
        u = a.turn.unsaid or Unsaid(a.handed, queued=self._queued(a))
        a.turn.unsaid = u
        return u

    def _queued(self, a: Answer) -> bool:
        """Out of time before the model was asked, because the conversation was busy until then."""
        if a.reason != "timeout" or a.handed:
            return False
        return not a.turn.reached or a.ended - a.turn.began < JUST_BEGUN

    async def not_yet(self, a: Answer) -> bool:
        """Its turn never came because the owner was being answered: that is not a step that failed."""
        return self._queued(a) and await self._busy()

    @staticmethod
    def _broken(a: Answer) -> bool:
        """Listening needs no answer: only a model that fails counts, not one that was slow or had nothing to say."""
        return a.reason == "error" and not _NOTHING_CAME.match(a.text)

    def place(self, kind: str) -> Callable[[str, str, float | Callable[[], float]], Awaitable[str | Unsaid]]:
        """`think(purpose, text, deadline)` for one place at school."""

        async def think(purpose: str, text: str, deadline: float | Callable[[], float]) -> str | Unsaid:
            return await self.think(kind, purpose, text, deadline)

        return think

    async def recover(self) -> None:
        """Before class: a step of the same lesson nobody heard the end of (the plugin was killed) stands in the
        conversation, or it does not."""
        p = self.diary.data["position"]
        if isinstance(p, dict) and p.get("upto") is not None:
            conv = p.get("conv")
            given = bool(p.get("turn")) and bool(conv) and await self.host.handed(conv, p["turn"])
            if self.diary.data["position"] is p and conv == self.diary.data["school_conv"]:
                self.diary.position(p["session"]).settle(given)

    async def given(self, session: str) -> bool:
        """Whether the step under way when this lesson ended stands in the student's conversation."""
        p = self.diary.data["position"]
        if not isinstance(p, dict) or str(p.get("session")) != session or not p.get("turn"):
            return False
        t = self.turns.get(p["turn"])
        if t is None or not t.reached:
            return False
        await asyncio.wait({t.done}, timeout=STOP_WAIT_S)
        return await self.host.handed(t.conv, t.id)

    def unsaid(self, session: str) -> Unsaid | None:
        """What came of that step, once it is known to stand there: not answered, or answered too late to be used."""
        p = self.diary.data["position"]
        t = self.turns.get(p.get("turn")) if isinstance(p, dict) and str(p.get("session")) == session else None
        if t is None:
            return None
        if t.unsaid is None:
            t.unsaid = Unsaid(True)
        if t.done.done() and t.done.result()[0] in WELL and t.done.result()[1].strip():
            t.unsaid.late = True
        if CORRECTION in self._late and t.unsaid.late:  # it is told with the question instead
            self._late.remove(CORRECTION)
        return t.unsaid

    def follow(self, position: Any) -> None:
        """The lesson's place in its events, to be kept with the turns that write them into the conversation."""
        self._position = position

    # ---- what goes along

    async def settle(self, conv: str, current: str | None = None) -> None:
        """Claims of this conversation whose turn ended without word (a restart, stopped by another plugin). `current`:
        the turn that begins in it, a step at school or an answer to the owner."""
        if current is not None and current not in self.turns:
            self._answers = {i: c for i, c in self._answers.items() if c != conv}  # those before it are over
            self._answers[current] = conv
        if (self.diary.data["carried"] or {}).get("turn") not in (None, current):
            await self.settle_plays()
        for turn_id in self.diary.claimed_turns(conv) - {current}:
            if not self._running(turn_id):
                told = await self._told(conv, turn_id)
                if told is None and self.host.running(turn_id):
                    continue
                self.diary.finish(turn_id, bool(told), owner_chat=not self._ours(conv))

    async def _told(self, conv: str, turn_id: str) -> bool | None:
        """What became of a turn nobody here waits for. One the plugin asked to stop when it was loaded again may just
        be ending."""
        until = self._clock() + STOP_WAIT_S
        while (told := await self.host.result(conv, turn_id)) is None:
            if not self.host.running(turn_id) or self._clock() >= until:
                break
            await asyncio.sleep(min(POLL_S, STOP_WAIT_S))
        return told

    async def settle_plays(self) -> None:
        """The moves made for the student that went along with a step whose end nobody heard (the plugin was stopped
        meanwhile): told if something came back, else told again. A step of now is settled at the table."""
        c = self.diary.data["carried"]
        if c is None or c["turn"] is None or c["turn"] in self.turns:  # None: just on its way into the host
            return
        answered = bool(await self._told(c["conv"], c["turn"]))
        if self.diary.data["carried"] is c:
            self.diary.carried_settled(answered)

    def _ours(self, conv: str) -> bool:
        return conv == self.diary.data.get("school_conv")

    def _running(self, turn_id: str) -> bool:
        t = self.turns.get(turn_id)
        return t is not None and not t.done.done() and not t.expired

    async def settle_casts(self, current: str | None = None) -> None:
        """A broadcast attached to a turn that ended without word is free again."""
        for conv, turn_id, at in self.diary.cast_claims():
            if turn_id == current:
                continue
            ok = await self.host.result(conv, turn_id)
            if ok is not None or self._clock() - at > CAST_WAIT:
                self.diary.finish(turn_id, bool(ok))

    async def pack_for(self, turn_id: str) -> tuple[Pack, list[str]]:
        """What goes along with a school step: claimed, with its lines."""
        t = self.turns.get(turn_id)
        if t is None or t.probe:
            return Pack(), []
        await self.settle(t.conv, turn_id)
        pack = self.diary.for_school(t.conv)  # without what this step tells itself
        if not pack or not self.diary.claim(t.conv, turn_id, pack.ids()):
            return Pack(), []
        return pack, self.diary.lines(pack, t.conv)

    # ---- back to the conversation

    async def send_back(self, item: dict, text: str, wait_s: float, *, kind: str) -> str | None:
        """An experience goes back to its own conversation, once. The student's words, or None when it failed (it is
        tried again later)."""
        async with self.sending_back:
            it = self.diary.item(item["id"])
            if it is None or not it["back"] or it["back"].get("done"):
                return None
            try:
                await self.host.ready()  # just started: a chat that is not loaded yet is not one that cannot be opened
                conv = await self.host.conversation()
                if conv != it["conv"]:  # replaced: the new one is told like any other conversation
                    it["back"]["done"] = True
                    self.diary.save()
                    return None
                await self.settle(conv)
                if self.diary.status(conv, it["id"]) == CLAIMED:  # the turn before still has it
                    return None
                if self.diary.status(conv, it["id"]) is not None:
                    it["back"]["done"] = True
                    self.diary.save()
                    return None
                a = await self.turn(text, wait_s, kind=kind, claim=[it["id"]])
            except CannotOpen as e:
                self.shut(str(e))
                self.diary.back_done(it["id"], False)
                return None
            told = a.ok and self.diary.status(conv, it["id"]) is not None  # `done` settled it
            self.diary.back_done(it["id"], told)
            return a.text if told else None
