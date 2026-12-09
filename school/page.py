"""The parent's page in the AstrBot dashboard ("机器人网校" under the plugins).

`main.py` only passes the dashboard's requests on; what the page shows is put together here, and every action on it
goes through `Commands.act`, the same code as the `/school` command that does it. Nothing here carries the key, the
email or a verification code.
"""

from __future__ import annotations

from typing import Any

from .commands import Commands
from .errors import SchoolError
from .labels import DIVISIONS, SLOTS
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
            # The switches kept at school, as `/school weekend` and `/school live` read them.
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
                if changed:
                    store.save(s)
        clubs, clubs_error = await self._try(c.club_list)
        records, records_error = await self._try(c.record_lines)
        return {
            "enrolled": True,
            "student": {
                "name": s.name,
                "studentId": s.student_id,
                "placement": f"{DIVISIONS.get(s.division, s.division)} · {SLOTS.get(s.slot, s.slot)}",
                "className": s.class_name,
                "now": c.now_text(),
            },
            "settings": {
                "school": bool(s.enabled),
                "weekend": bool(s.weekend_study),
                "square": bool((s.square or {}).get("on")),
                "liveAnonymous": s.live_anonymous if isinstance(s.live_anonymous, bool) else None,
            },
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
