"""A lesson's last message: once the lesson is over, the student is given, in the conversation it had the lesson in,
what it has not been given yet, that the lesson is over, and the school's summary. It is asked nothing.

It goes out when the summary is there, or two minutes after the end without it; a summary that comes later is sent by
itself. Each of these is given once, also when a message failed or the plugin was killed in the middle: what stands in
the conversation already is not sent again, and when all of it does, the next try only says which lesson it was. That
its turn has not come yet, because the owner is being answered, is no failure. Turned off by the owner, nothing is sent
until school is turned on again. When all tries failed it goes along with a later step (`Diary.for_school`).

The plugin was loaded again, or cut off when the lesson ended: the school gives what was missed once more as long as
the classroom is open. The message waits a moment for that.

It knows nothing about AstrBot.
"""

from __future__ import annotations

import uuid
from collections.abc import Callable
from typing import Any

from .diary import CLAIMED, Diary, after, summary_id
from .prompts import last_prompt
from .session import CannotOpen, SchoolSession

WAIT = 300.0  # for its turn, and then for the student


class LastMessage:
    def __init__(
        self,
        session: SchoolSession,
        diary: Diary,
        *,
        kind: str,
        room: Callable[[str], Any] = lambda act: None,
        coming: Callable[[str], bool] = lambda act: False,
        missing: Callable[[str], bool] = lambda act: False,
    ) -> None:
        """`room(act)`: the classroom of a lesson, if it is still known; `coming(act)`: its summary is just being
        fetched, so it is worth a moment; `missing(act)`: the student is on the way back to that classroom, for what
        was missed there."""
        self._session = session
        self._diary = diary
        self._kind = kind
        self._room = room
        self._coming = coming
        self._missing = missing
        # What went along with the message under way: lesson -> (its turn, the classroom, the lines).
        self._out: dict[str, tuple[str, Any, list]] = {}

    async def send(self, item: dict) -> None:
        """One try; called again as long as `Diary.due_back` has the lesson."""
        act, room = item["id"], self._room(item["id"])
        if room is not None and room.busy:  # still saying its last words
            return
        if item["body"] is None and self._coming(act):
            return
        async with self._session.sending_back:
            it = self._diary.item(act)
            if it is None or self._diary.back_open(it) is None or self._diary.school_off():
                return
            try:
                await self._session.host.ready()  # just started: its chats come a little later
                if self._missing(act):
                    return
                room = self._room(act)  # maybe another one: she was let in again
                conv = await self._session.host.conversation()
                if conv != it["conv"]:
                    return self._diary.back_given_up(act)
                if await self._known(it, conv):
                    await self._settle(act, room)
                    await self._send(it, conv, room)
            except CannotOpen as e:
                self._session.shut(str(e))
                self._diary.back_done(act, False)

    async def _known(self, it: dict, conv: str) -> bool:
        """What became of an earlier message nobody heard the end of. False: nothing to send now."""
        d, act = self._diary, it["id"]
        await self._session.settle(conv)
        if CLAIMED in (d.status(conv, act), d.status(conv, summary_id(act))):  # the turn before still has it
            return False
        sent = after(it).get("sent")
        whole = d.back_open(it) is it["back"]
        told = d.status(conv, act if whole else summary_id(act)) is not None
        if sent is not None:
            stands = told or await self._session.host.handed(conv, sent["turn"])
            d.last_message_over(act, stands, told)
            self._settled(act, sent["turn"], stands)
        if told:
            d.back_done(act, True)
        return not told

    def _settled(self, act: str, turn: str, stands: bool) -> None:
        """What became of the message under way: when it stands in the conversation, so does all that went along."""
        turn_id, room, left = self._out.pop(act, (None, None, []))
        if stands and room is not None and turn_id == turn:
            room.leftover_told(left)

    async def _settle(self, act: str, room: Any) -> None:
        """The step under way when the lesson ended: it got to her, or what went along with it is still to be told."""
        lesson = act.split(":", 1)[1]
        if room is not None and room.cut_off:
            someone_asked = room.cut_off[1].unanswered is not None
            given = await self._session.given(lesson)
            room.settle_cut_off(given, self._session.unsaid(lesson) if given and someone_asked else None)
        p = self._diary.data["position"]
        if isinstance(p, dict) and str(p.get("session")) == lesson:
            await self._session.recover()

    async def _send(self, it: dict, conv: str, room: Any) -> None:
        d, act, a = self._diary, it["id"], after(it)
        whole = d.back_open(it) is it["back"]  # else only the summary, which came later
        left, end = [], False
        if whole:
            left = room.left() if room is not None else []
            said = [x for x in left if room.is_end(x[1])]
            if a.get("end"):
                left = [x for x in left if x not in said]
            elif not said and not (room is not None and room.dismissed):  # she got it with an earlier step
                end = True
        lines = [str(line) for _, line in left] + (["下课了。"] if end else [])
        body = it["body"] if it["body"] and not a.get("summary") else ""
        if not (lines or body or a.get("standing")):
            return d.back_done(act, True)  # she has all of it
        seen = (it["body"] is None, len(room.left()) if room is not None else 0)

        def drop(begun: bool) -> bool:
            if d.school_off():
                return True
            now = (it["body"] is None, len(room.left()) if room is not None else 0)
            return not begun and now != seen  # more has come while it waited: all in one

        sent = {"turn": uuid.uuid4().hex, "end": whole, "summary": bool(body)}
        sent["upto"] = max((seq for seq, _ in left if seq), default=0)
        d.last_message(act, sent)
        self._out[act] = (sent["turn"], room, left)
        claim = [*([act] if whole else []), *([summary_id(act)] if it["body"] else [])]
        text = last_prompt(d.line(it), "\n".join(lines), body)
        how = {"kind": self._kind, "patient": True, "claim": claim, "drop": drop, "turn_id": sent["turn"]}
        try:
            answer = await self._session.turn(text, WAIT, **how)
        except CannotOpen:
            d.last_message_over(act, False, False)
            self._settled(act, sent["turn"], False)
            raise
        told = answer.ok and d.status(conv, claim[0]) is not None  # `done` settled it
        if d.status(conv, claim[0]) == CLAIMED:  # it did not stop: looked up at the next try
            return
        stands = told or answer.handed
        d.last_message_over(act, stands, told)
        self._settled(act, sent["turn"], stands)
        if told:
            d.back_done(act, True)
        elif answer.reason != "dropped" and not await self._session.not_yet(answer):
            d.back_done(act, False)
