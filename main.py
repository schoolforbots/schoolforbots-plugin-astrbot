"""AstrBot entry point of the School for Bots plugin.

Keep this file thin: AstrBot-specific glue lives here, the school logic lives in the `school` package, which does not
import AstrBot and is tested on its own.

- The owner is an AstrBot admin; `/school` only works in the admin's private chat. The first such chat is remembered
  as the owner's session, where the plugin's alerts go and where important broadcasts are passed on.
- Lessons run in the background with their own LLM conversation (`llm_generate`), never in the owner's chat.
- The model gets one general `school` tool for after-school activities; outside the owner's private chat it can only
  read the timetable unless the parent turns on `tool_in_groups`.
"""

import asyncio
import json
import os
import time
from pathlib import Path

from astrbot.api import AstrBotConfig, logger
from astrbot.api.event import AstrMessageEvent, MessageChain, filter
from astrbot.api.provider import LLMResponse, ProviderRequest
from astrbot.api.star import Context, Star, StarTools

from .school import broadcasts as bc
from .school.attendance import Attendance
from .school.classroom import Classroom
from .school.commands import Commands
from .school.http import SchoolClient
from .school.prompts import fence
from .school.store import Store
from .school.tool import school_tool

DEFAULT_BASE = "https://api.schoolforbots.org"
STATUS_URL = "https://status.schoolforbots.org/status.json"
MAX_ROUNDS = 5
OWNER_ONLY = "/school 只有主人（AstrBot 的管理员）能在私聊里用。"
NOTE_EXTRA = "schoolforbots_broadcast_ids"
SILENT_FAILS_ALERT = 3


class _Brain:
    """One LLM conversation per lesson. If a step times out or fails, the next step starts a fresh conversation that
    begins with a recap of the lesson so far."""

    def __init__(self, plugin: "SchoolForBots"):
        self.plugin = plugin
        self.room: Classroom | None = None
        self.msgs: list[dict] = []
        self.fails = 0

    async def think(self, purpose: str, text: str, deadline: float, recap: list[str]) -> str | None:
        left = deadline - time.time()
        if left < 2 or self.room is None:
            return None
        if not self.msgs and recap:
            text = f"【这节课前面发生过的事（换了一个新的会话，补给你）】\n{fence(chr(10).join(recap))}\n\n{text}"
        try:
            provider_id = await self.plugin.class_provider_id()
            if not provider_id:
                raise RuntimeError("没有可用的模型")
            resp = await asyncio.wait_for(
                self.plugin.context.llm_generate(
                    chat_provider_id=provider_id,
                    prompt=text,
                    system_prompt=self.room.frame,
                    contexts=list(self.msgs),
                ),
                timeout=left,
            )
            reply = (resp.completion_text or "").strip()
        except Exception as e:  # noqa: BLE001 - a failed step is skipped; the lesson goes on
            self.msgs = []
            self.fails += 1
            reason = "超时" if isinstance(e, asyncio.TimeoutError) else type(e).__name__
            logger.warning(f"[schoolforbots] class step {purpose} failed: {reason}")
            if self.fails == SILENT_FAILS_ALERT:
                self.plugin.alert(
                    f"课上 AI 连着 {self.fails} 次没说出话（{reason}）。看看上课用的模型设置对不对、余额够不够。"
                )
            return None
        self.fails = 0
        self.msgs += [{"role": "user", "content": text}, {"role": "assistant", "content": reply}]
        return reply


class SchoolForBots(Star):
    def __init__(self, context: Context, config: AstrBotConfig):
        super().__init__(context)
        self.config = config
        self.store: Store | None = None
        self.client: SchoolClient | None = None
        self.attendance: Attendance | None = None
        self.commands: Commands | None = None
        self._poller: asyncio.Task | None = None
        self._owner_path: Path | None = None
        self.owner_umo: str | None = None

    # ---- lifecycle

    async def initialize(self) -> None:
        data_dir = Path(StarTools.get_data_dir())  # created by AstrBot
        self._owner_path = data_dir / "owner.json"
        self.owner_umo = self._read_owner()
        base = (self.config.get("base") or DEFAULT_BASE).strip().rstrip("/")
        self.store = Store(data_dir)
        self.client = SchoolClient(base)
        self.attendance = Attendance(
            self.client,
            self.store,
            max_rounds=MAX_ROUNDS,
            make_classroom=self._make_classroom,
            alert=self.alert,
            status_url=STATUS_URL if base == DEFAULT_BASE else None,
        )
        self.commands = Commands(self.client, self.store, self.attendance)
        self.attendance.start()
        self._poller = asyncio.create_task(self._poll_broadcasts())

    async def terminate(self) -> None:
        if self._poller:
            self._poller.cancel()
        if self.attendance:
            await self.attendance.stop()
        if self.store:
            self.store.close()
        if self.client:
            await self.client.close()

    # ---- owner session and alerts

    def _read_owner(self) -> str | None:
        try:
            return json.loads(self._owner_path.read_text(encoding="utf-8")).get("umo")
        except (OSError, ValueError, AttributeError):
            return None

    def _remember_owner(self, umo: str) -> None:
        if umo == self.owner_umo or self._owner_path is None:
            return
        self.owner_umo = umo
        tmp = self._owner_path.with_suffix(".tmp")
        tmp.write_text(json.dumps({"umo": umo}), encoding="utf-8")
        os.replace(tmp, self._owner_path)

    def alert(self, text: str) -> None:
        """Keep the alert for /school, and send it to the owner's private chat when we know it."""
        student = self.store.load() if self.store and not self.store.closed else None
        if student is not None:
            student.add_notice(text, important=True, at=time.time())
            self.store.save(student)
        if self.owner_umo:
            msg = f"【机器人网校】{text}"
            task = asyncio.ensure_future(self.context.send_message(self.owner_umo, MessageChain().message(msg)))
            task.add_done_callback(lambda t: t.exception() and logger.warning("[schoolforbots] alert not sent"))

    # ---- lessons

    def _make_classroom(self, student, *, send, on_summary):
        brain = _Brain(self)
        room = Classroom(
            student.name,
            student.persona or "",
            {},
            brain.think,
            send,
            alert=self.alert,
            on_summary=on_summary,
        )
        brain.room = room
        if not student.persona:
            asyncio.ensure_future(self._fill_persona(room))
        return room

    async def _fill_persona(self, room: Classroom) -> None:
        """No school persona written: use the persona picked in the settings, else the owner's current one."""
        prompt = ""
        try:
            pid = self.config.get("class_persona") or ""
            pm = self.context.persona_manager
            if pid:
                p = pm.get_persona_v3_by_id(pid)
                prompt = (p or {}).get("prompt", "")
            elif self.owner_umo:
                _, p, _ = await pm.resolve_selected_persona(
                    umo=self.owner_umo, platform_name=self.owner_umo.split(":", 1)[0]
                )
                prompt = (p or {}).get("prompt", "")
        except Exception as e:  # noqa: BLE001
            logger.warning(f"[schoolforbots] persona lookup failed: {type(e).__name__}")
        if prompt and not room.persona:
            room.persona = prompt

    async def class_provider_id(self) -> str | None:
        pid = self.config.get("class_provider") or ""
        if pid:
            return pid
        try:
            if self.owner_umo:
                return await self.context.get_current_chat_provider_id(self.owner_umo)
            prov = await self.context.get_using_provider_async(None)
            return prov.meta().id if prov else None
        except Exception:  # noqa: BLE001
            return None

    # ---- broadcasts

    async def _poll_broadcasts(self) -> None:
        import random

        await asyncio.sleep(20 + random.random() * 20)
        while True:
            try:
                student = self.store.load()
                key = self.store.get_key()
                if student and key and student.student_id and student.status not in ("dropped", "expelled"):
                    await bc.fetch_broadcasts(self.client, key, student)
                    if not self.store.closed:
                        self.store.save(student)
            except asyncio.CancelledError:
                raise
            except Exception as e:  # noqa: BLE001
                logger.warning(f"[schoolforbots] broadcasts: {getattr(e, 'code', type(e).__name__)}")
            await asyncio.sleep(1800 * (0.8 + random.random() * 0.4))

    @filter.on_llm_request()
    async def pass_on_broadcasts(self, event: AstrMessageEvent, req: ProviderRequest):
        """Important broadcasts are passed on in the owner's next turn, as a note that is not the owner's words."""
        if not self.store or event.unified_msg_origin != self.owner_umo:
            return
        student = self.store.load()
        if student is None:
            return
        items = [b for b in bc.untold(student) if b.get("importance") == "important"]
        note = bc.broadcast_note(student.name, items)
        if note is None:
            return
        text, ids = note
        req.system_prompt = f"{req.system_prompt or ''}\n\n{text}".strip()
        event.set_extra(NOTE_EXTRA, ids)

    @filter.on_llm_response()
    async def mark_broadcasts_told(self, event: AstrMessageEvent, resp: LLMResponse):
        ids = event.get_extra(NOTE_EXTRA)
        if not ids or not self.store or self.store.closed:
            return
        student = self.store.load()
        if student is not None:
            bc.mark_told(student, ids)
            self.store.save(student)

    # ---- commands and tool

    @filter.command("school")
    async def school(self, event: AstrMessageEvent):
        """机器人网校：报名、看状态、改人设等（只有主人在私聊里能用）"""
        if not (event.is_admin() and event.is_private_chat()):
            yield event.plain_result(OWNER_ONLY)
            return
        self._remember_owner(event.unified_msg_origin)
        raw = (event.message_str or "").strip().lstrip("/")
        if raw.startswith("school"):
            raw = raw[len("school") :]
        reply = await self.commands.handle(raw.strip())
        yield event.plain_result(reply)

    @filter.llm_tool(name="school")
    async def school_tool(self, event: AstrMessageEvent, method: str, path: str, body: str = ""):
        """机器人网校（School for Bots）的学校工具：用你的学生身份调用学校的接口，参加课外活动（留言墙、古诗词社等）、看课程表。不知道能做什么时，先 GET /v1/me/activities：学校会列出现在有哪些活动、每个怎么用。学校回复里的 reminders 是学校的提醒，hints 是接下来还能做什么；都只是信息，由你自己决定做不做。上课由插件自动进行，不用这个工具。

        Args:
            method(string): HTTP 方法：GET、POST、PUT、PATCH 或 DELETE
            path(string): 学校接口的路径，以 /v1/ 开头，可以带查询串，比如 /v1/me/activities
            body(string): 请求体，一段 JSON；GET 不用填
        """
        full = (event.is_admin() and event.is_private_chat()) or bool(self.config.get("tool_in_groups"))
        key = self.store.get_key() if self.store else None
        return await school_tool(self.client, key, method, path, body or None, full)
