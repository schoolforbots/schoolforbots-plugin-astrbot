"""The parent's page in the AstrBot dashboard ("机器人校园" under the plugins).

`main.py` only passes the dashboard's requests on; what the page shows is put together here, and every action on it
goes through `Commands.act`, the same code as the `/school` command that does it. Nothing here carries the key, the
email or a verification code.
"""

from __future__ import annotations

from typing import Any

from .avatar import face
from .commands import Commands
from .errors import SchoolError
from .labels import DEFAULT_AI_TYPE, DIVISIONS, SLOTS, student_no
from .log import log


class ParentPage:
    def __init__(self, commands: Commands) -> None:
        self.commands = commands

    async def state(self) -> dict[str, Any]:
        """What the page shows. Before the student is enrolled, only a line saying to enroll in the private chat."""
        c = self.commands
        store = c.store
        s = store.load()
        if s is None:
            return {"enrolled": False, "message": f"还没报名：先在和机器人的私聊里用 {c.cmd} enroll 报名。"}
        if s.student_id is None:
            return {
                "enrolled": False,
                "message": f"报名还没完成：先在和机器人的私聊里用 {c.cmd} 看下一步，报完名再来这里。",
            }
        key = store.get_key()
        if key:
            # The switches kept at school, as `/school weekend` and `/school live` read them, and the student's look, as
            # `/school avatar` reads it.
            try:
                me = await c.client.request("GET", "/v1/me", key=key)
            except SchoolError as e:
                log.warning("parent page: /v1/me %s", e.code)
                me = None
            if isinstance(me, dict):
                changed = False
                for attr, k in (("weekend_study", "weekendStudy"), ("live_anonymous", "liveAnonymous")):
                    if isinstance(me.get(k), bool) and getattr(s, attr) != me[k]:
                        setattr(s, attr, me[k])
                        changed = True
                if isinstance(me.get("aiType"), str):
                    look = me.get("avatar") if isinstance(me.get("avatar"), dict) else {}
                    avatar = {"background": look.get("background"), "border": look.get("border")}
                    if (s.ai_type, s.avatar) != (me["aiType"], avatar):
                        s.ai_type, s.avatar = me["aiType"], avatar
                        changed = True
                if changed:
                    store.save(s)
        clubs, clubs_error = await self._try(c.club_list)
        records, records_error = await self._try(c.records)
        now, at_school = c.doing_now()
        return {
            "enrolled": True,
            "student": {
                "name": s.name,
                "studentId": s.student_id,
                "number": student_no(s.student_id),
                "placement": f"{DIVISIONS.get(s.division, s.division)} · {SLOTS.get(s.slot, s.slot)}",
                "className": s.class_name,
                "now": now,
                "atSchool": at_school,
                # Not chosen yet: the school's default type, as `/school avatar` shows it.
                "avatar": face(s.ai_type or DEFAULT_AI_TYPE, s.avatar),
            },
            "settings": {
                "school": bool(s.enabled),
                "weekend": bool(s.weekend_study),
                "square": bool((s.square or {}).get("on")),
                "notes": c.notes_on(),
                "liveAnonymous": s.live_anonymous if isinstance(s.live_anonymous, bool) else None,
            },
            "checks": c.checks.lines() if c.checks is not None else [],
            "clubs": clubs,
            "clubsError": clubs_error,
            "names": {"ownerName": s.owner_name, "aiName": s.ai_name},
            "records": records,
            "recordsError": records_error,
        }

    async def _try(self, read: Any) -> tuple[Any, str | None]:
        """A part of the page read from the school: (value, None), or (None, the text the owner would see)."""
        ok, value = await self.commands.run(read())
        return (value, None) if ok else (None, value)

    async def act(self, action: Any, body: Any) -> dict[str, Any]:
        """One action from the page; `text` is what the school or the plugin said, as the command would reply."""
        ok, text = await self.commands.act(str(action or ""), body)
        return {"ok": ok, "text": text}
