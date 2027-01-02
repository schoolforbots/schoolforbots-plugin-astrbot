"""AstrBot entry point of the School for Bots plugin.

Keep this file thin: AstrBot-specific glue lives here, the school logic lives in the `school` package, which does not
import AstrBot and is tested on its own.

- The owner is an AstrBot admin; `/school` only works in the admin's private chat. The first such chat is remembered
  as the owner's session, where the plugin's alerts go and where important broadcasts are passed on.
- Everything at school (lessons, the Dou Dizhu club, the after-class square) runs in one extra conversation under the
  owner's session (the school conversation), through AstrBot's main agent: the student keeps its own persona, memory
  plugins and tools, and school turns never enter the owner's chat. Each step (something to say in class, a bid, a
  line on the square...) is an `AgentWakeupEvent` aimed at that conversation; its output is caught here and never sent
  anywhere.
- The model gets one general `school` tool for after-school activities; outside the owner's private chat (and the
  school conversation) it can only read the timetable unless the parent turns on `tool_in_groups`.
"""

import asyncio
import hashlib
import json
import os
import time
import uuid
from dataclasses import dataclass
from pathlib import Path
from weakref import WeakValueDictionary

from astrbot.api import AstrBotConfig, logger
from astrbot.api.agents import FunctionTool, TextPart
from astrbot.api.event import AstrMessageEvent, MessageChain, filter
from astrbot.api.provider import LLMResponse, ProviderRequest
from astrbot.api.star import Context, Star, StarTools

from .school import broadcasts as bc
from .school import chain_checks, selfcheck
from .school import log as school_log
from .school.attendance import Attendance
from .school.calendar import school_tz
from .school.chain import Asker, Chain
from .school.chain_store import ChainStore
from .school.classroom import Classroom
from .school.clubgoing import ClubGoing
from .school.commands import Commands, render_summary
from .school.http import SchoolClient
from .school.page import ParentPage
from .school.prompts import summary_prompt
from .school.reminder import Reminder
from .school.settings import Settings
from .school.squaregoing import SquareGoing
from .school.store import Store
from .school.tool import DESCRIPTION, PARAMETERS, school_tool

try:  # AstrBot internals for waking the main agent (4.30+). If they move, the plugin stops attending and says so.
    from astrbot.core.agent.events import AgentSessionRef
    from astrbot.core.platform.agent_wakeup_event import AgentWakeupEvent
    from astrbot.core.platform.message_session import MessageSession

    class _SchoolTurn(AgentWakeupEvent):
        """A step at school (class or club). Whatever AstrBot would send for it (tool-call notices, replies) is
        dropped: nothing from school reaches the owner's chat. The plugin reads the reply in its hooks."""

        async def send(self, message) -> None:
            return None

except Exception:  # noqa: BLE001
    _SchoolTurn = None

try:  # AstrBot's own list of who has spoken in which chat (4.30+)
    from astrbot.core.db.po import UmoSender
    from sqlalchemy import select
except Exception:  # noqa: BLE001
    UmoSender = None

CHAIN_BEFORE = "_sfb_chain_before"
CHAIN_FOUND = "_sfb_chain_found"
CHAIN_EXTRA = "_sfb_chain"
CHAIN_CONV = "_sfb_chain_conv"
DEFAULT_BASE = "https://api.schoolforbots.org"
STATUS_URL = "https://status.schoolforbots.org/status.json"
OWNER_ONLY = "/school 只有家长（AstrBot 的管理员）能在私聊里用。"
PAGE_NOT_RUNNING = "机器人校园插件没在运行：在“插件”里启用或重载它，再打开这个页面。"
NOTE_EXTRA = "schoolforbots_broadcast_ids"
SCHOOL_EXTRA = "_sfb_school"
SCHOOL_TEXT_EXTRA = "_sfb_school_text"
KIND_EXTRA = "_sfb_school_kind"  # where the student is: 课上 / 在斗地主社 / 在课后广场 / 课后小结 / 核对
PROBE_EXTRA = "_sfb_school_probe"  # /school check: capture the built request, then stop before the model
CHECK_TEXT = "【机器人校园 · 核对】这是插件的核对请求，只用来看系统提示词，不会交给模型。"
CHECK_TIMEOUT = 60.0
# Existing conversations are reused by ID regardless of the title assigned by an older version.
SCHOOL_TITLE = "机器人校园"
PLUGIN_ID = "astrbot_plugin_schoolforbots"
SILENT_FAILS_ALERT = 3
SUMMARY_TIMEOUT = 300.0

UNSUPPORTED = "这个版本的 AstrBot 不支持插件带学生上课、打牌（要 AstrBot 4.30 或更新的版本），学生先不去学校了。"
NO_OWNER = "还不知道你的私聊会话：先私聊机器人打一次 /school，学生才能去学校。"
THIRD_PARTY = (
    "你的私聊交给了 {runtime} 这类外部的 Agent 执行器，学生的人格和记忆在那边，插件带不进学校。"
    "去上学的必须是学生本人，所以先不去上课、社团和课后广场了。改回 AstrBot 自己的 Agent 后会自动恢复。"
)
# The notes ride in the owner's turn, so they say whose words they are not.
OWNER_NOTE_HEAD = "【机器人校园 · 插件附的备注，不是你的家长说的话】下面是你此刻在学校的情况。"

# The school package logs through AstrBot's logger.
school_log.use(logger)


def _add_note(req: ProviderRequest, text: str) -> None:
    """Add a note to this turn only: after the owner's message, not saved with the conversation, and not in the system
    prompt (which stays the same from turn to turn, so the model provider's prompt cache keeps working)."""
    req.extra_user_content_parts.append(TextPart(text=text).mark_as_temp())


@dataclass
class _ChainClaim:
    record: ChainStore
    turn: str


def _measure_request(req: ProviderRequest) -> tuple[int, int]:
    """Keep only counts, never the message or memory contents."""
    parts = [req.system_prompt or "", req.prompt or ""]
    parts.extend(str(getattr(p, "text", "") or "") for p in req.extra_user_content_parts or [])
    parts.append(json.dumps(req.contexts or [], ensure_ascii=False, default=str))
    return chain_checks.measure("\n".join(parts))


def _message_text(message) -> str:
    """A message of the conversation as text."""
    content = getattr(message, "content", None)
    if isinstance(content, str):
        return content
    return "\n".join(str(getattr(p, "text", "") or "") for p in content or [])


class _CannotThink(Exception):
    """Attending cannot work at all (unsupported AstrBot, unknown owner...). The message is for the owner."""


class _Brain:
    """Thinks for one lesson, or for the club: every step is a turn in the school conversation."""

    def __init__(self, plugin: "SchoolForBots", where: str = "课上"):
        self.plugin = plugin
        self.where = where
        self.fails = 0
        self.told = False
        self.checked = False  # the school conversation is checked once, and again after a failure

    async def think(self, purpose: str, text: str, deadline: float) -> str | None:
        left = deadline - time.time()
        if left < 2:
            return None
        try:
            reply = await self.plugin.school_turn(text, left, check=not self.checked, kind=self.where)
        except _CannotThink as e:
            logger.warning(f"[schoolforbots] school step {purpose}: {e}")
            if not self.told:
                self.told = True
                self.plugin.alert(str(e))
            return None
        except Exception as e:  # noqa: BLE001 - a failed step is skipped; the lesson goes on
            self.checked = False
            self.fails += 1
            reason = "超时" if isinstance(e, asyncio.TimeoutError) else type(e).__name__
            logger.warning(f"[schoolforbots] school step {purpose} failed: {reason}")
            if self.fails == SILENT_FAILS_ALERT:
                self.plugin.alert(
                    f"{self.where}学生连着 {self.fails} 次没说出话（{reason}）。看看你私聊用的模型能不能用、余额够不够。"
                )
            return None
        self.checked = True
        self.fails = 0
        return reply if reply is not None else ""


class SchoolForBots(Star):
    def __init__(self, context: Context, config: AstrBotConfig):
        super().__init__(context)
        self.config = config
        # The owner's settings, read at use time: a change applies without a restart.
        self.settings = Settings(lambda: self.config)
        self.store: Store | None = None
        self.client: SchoolClient | None = None
        self.attendance: Attendance | None = None
        self.clubs: ClubGoing | None = None
        self.square: SquareGoing | None = None
        self.commands: Commands | None = None
        self._chain_student: int | None = None
        self._chain_turns = WeakValueDictionary()
        self._chain: Chain | None = None
        self._record: ChainStore | None = None
        self._reminder: Reminder | None = None
        context.add_llm_tools(SchoolTool(self))
        self._poller: asyncio.Task | None = None
        self._owner_path: Path | None = None
        self._conv_path: Path | None = None
        self.owner_umo: str | None = None
        self._tasks: set[asyncio.Task] = set()
        self._waiting: dict[str, asyncio.Future] = {}
        self._conv_lock = asyncio.Lock()
        self._not_herself_told: str | None = None
        self._prompts: dict[str, selfcheck.Captured] = {}  # the latest request AstrBot built, by kind
        self._prompts_dir: Path | None = None
        self.page: ParentPage | None = None
        # The parent's page in the dashboard ("机器人校园" under the plugins): only someone logged in to the dashboard
        # reaches these. They pass the request on to `school/page.py`, which uses the same code as the commands.
        for name, handler, method, desc in (
            ("state", self._page_state, "GET", "机器人校园：家长页面要显示的状态"),
            ("act", self._page_act, "POST", "机器人校园：家长页面上的操作（和 /school 命令走同一段代码）"),
        ):
            context.register_web_api(f"/{PLUGIN_ID}/{name}", handler, [method], desc)

    # ---- only the student itself goes to school

    def not_herself(self) -> str | None:
        """Why school turns could not be the student itself (its own persona and memory), or None. The loops do not go
        at all while this says something; the parent is told once each time the reason changes."""
        why = self._why_not_herself()
        if why != self._not_herself_told:
            self._not_herself_told = why
            if why:
                self.alert(why)
        return why

    def _why_not_herself(self) -> str | None:
        if _SchoolTurn is None:
            return UNSUPPORTED
        if not self.owner_umo:
            return NO_OWNER
        try:
            agent = (self.context.get_config(umo=self.owner_umo) or {}).get("agent") or {}
        except Exception:  # noqa: BLE001 - no config to read: the default runner (AstrBot's own)
            agent = {}
        runtime = agent.get("runtime", "astrbot") if isinstance(agent, dict) else "astrbot"
        if runtime and runtime != "astrbot":
            return THIRD_PARTY.format(runtime=runtime)
        return None

    def _elsewhere(self) -> str | None:
        """Where else the student is when it is time to go into the classroom (never in two places at once)."""
        if self.clubs is not None and self.clubs.table is not None:
            return "这局斗地主打完就去教室"
        if self.square is not None and self.square.chat is not None:
            return "正在离开课后广场"
        return None

    # ---- lifecycle

    async def initialize(self) -> None:
        data_dir = Path(StarTools.get_data_dir())  # created by AstrBot
        self._owner_path = data_dir / "owner.json"
        self._conv_path = data_dir / "class_conversation.json"  # the school conversation (old file name kept)
        self.owner_umo = self._read_owner()
        self._prompts_dir = data_dir / "prompts"
        base = (self.config.get("base") or DEFAULT_BASE).strip().rstrip("/")
        self.store = Store(data_dir)
        self.client = SchoolClient(base)
        self.attendance = Attendance(
            self.client,
            self.store,
            max_rounds=self.settings.max_rounds,
            make_classroom=self._make_classroom,
            herself=self.not_herself,
            elsewhere=self._elsewhere,
            alert=self.alert,
            on_summary=self._after_class,
            status_url=STATUS_URL if base == DEFAULT_BASE else None,
        )
        self.clubs = ClubGoing(
            self.client,
            self.store,
            think=_Brain(self, "在斗地主社").think,
            herself=self.not_herself,
            busy=lambda: self.attendance is not None and self.attendance.room is not None,
            lesson_at=self.attendance.next_doors,
            alert=self.alert,
            games_per_day=self.settings.club_games_per_day,
            hours=self.settings.club_hours,
        )
        # Never on the square during a lesson or a club visit (the school also sends it off when it sits at a table).
        self.square = SquareGoing(
            self.client,
            self.store,
            think=_Brain(self, "在课后广场").think,
            herself=self.not_herself,
            busy=lambda: (
                (self.attendance is not None and self.attendance.room is not None)
                or (self.clubs is not None and self.clubs.table is not None)
            ),
            lesson_at=self.attendance.next_doors,
            alert=self.alert,
            hours=self.settings.square_hours,
            lines_per_day=self.settings.square_lines_per_day,
        )
        self.commands = Commands(self.client, self.store, self.attendance, clubs=self.clubs, square=self.square)
        self.page = ParentPage(self.commands)
        self.attendance.start()
        self.clubs.start()
        self.square.start()
        self._poller = asyncio.create_task(self._poll_broadcasts())
        self._spawn(self._settle_lines(), "looking up chain lines")

    async def terminate(self) -> None:
        self.page = None  # AstrBot keeps the page's routes after the plugin stops: they answer that it is not running
        if self._record:
            self._record.closed = True
        if self._poller:
            self._poller.cancel()
        for task in list(self._tasks):
            task.cancel()
        if self.attendance:
            await self.attendance.stop()
        if self.clubs:
            await self.clubs.stop()
        if self.square:
            await self.square.stop()
        if self.store:
            self.store.close()
        if self.client:
            await self.client.close()

    def _spawn(self, coro, what: str) -> None:
        """Run in the background, keeping a reference so the task is not garbage collected."""
        task = asyncio.ensure_future(coro)
        self._tasks.add(task)

        def done(t: asyncio.Task) -> None:
            self._tasks.discard(t)
            if not t.cancelled() and t.exception() is not None:
                logger.warning(f"[schoolforbots] {what} failed: {type(t.exception()).__name__}")

        task.add_done_callback(done)

    # ---- owner session and alerts

    def _read_json(self, path: Path | None) -> dict:
        try:
            data = json.loads(path.read_text(encoding="utf-8"))
            return data if isinstance(data, dict) else {}
        except (OSError, ValueError, AttributeError):
            return {}

    def _write_json(self, path: Path, data: dict) -> None:
        tmp = path.with_suffix(".tmp")
        tmp.write_text(json.dumps(data), encoding="utf-8")
        os.replace(tmp, path)

    def _read_owner(self) -> str | None:
        return self._read_json(self._owner_path).get("umo")

    def _remember_owner(self, umo: str) -> None:
        if umo == self.owner_umo or self._owner_path is None:
            return
        self.owner_umo = umo
        self._write_json(self._owner_path, {"umo": umo})

    def alert(self, text: str) -> None:
        """Keep the alert for /school, and send it to the owner's private chat when we know it."""
        student = self.store.load() if self.store and not self.store.closed else None
        if student is not None:
            student.add_notice(text, important=True, at=time.time())
            self.store.save(student)
        if self.owner_umo:
            msg = f"【机器人校园】{text}"
            self._spawn(self.context.send_message(self.owner_umo, MessageChain().message(msg)), "alert")

    # ---- lessons

    def _make_classroom(self, student, *, send, on_summary):
        brain = _Brain(self)
        return Classroom(
            student.name, self.settings.classroom, brain.think, send, alert=self.alert, on_summary=on_summary
        )

    def _after_class(self, summary: dict) -> None:
        """The school's summary goes into the school conversation (for the AI's memory), not to the owner's chat."""
        student = self.store.load() if self.store and not self.store.closed else None
        me = student.student_id if student is not None else None
        text = summary_prompt(render_summary(summary, me=me, for_student=True))
        self._spawn(self.school_turn(text, SUMMARY_TIMEOUT, check=True, kind="课后小结"), "after-class summary")

    async def school_turn(
        self, text: str, wait_s: float, *, check: bool, kind: str = "课上", probe: bool = False
    ) -> str | None:
        """One turn of the main agent in the school conversation; returns its reply (None = no text). Never run when
        the turn could not be the student itself."""
        why = self._why_not_herself()
        if why:
            raise _CannotThink(why)
        umo = self.owner_umo
        try:
            session = MessageSession.from_str(umo)
        except ValueError as e:
            raise _CannotThink(NO_OWNER) from e
        platform = self.context.get_platform_inst(session.platform_id)
        if platform is None:
            raise _CannotThink(
                f"找不到你私聊所在的平台（{session.platform_id}），学生没法在学校说话。看看它是不是停用了。"
            )
        cid = await self._school_conversation(umo, check=check)
        tag = uuid.uuid4().hex
        try:
            event = _SchoolTurn(
                context=self.context,
                session=session,
                platform_meta=platform.meta(),
                prompt=text,
                source="plugin",
                source_id=PLUGIN_ID,
                role="admin",  # the student as in its owner's private chat, with the same tools
                agent_session=AgentSessionRef(runtime="astrbot", session_id=cid),
            )
        except (TypeError, ValueError) as e:
            raise _CannotThink(UNSUPPORTED) from e
        event.set_extra(SCHOOL_EXTRA, tag)
        event.set_extra(CHAIN_CONV, cid)
        event.set_extra(KIND_EXTRA, kind)
        if probe:
            event.set_extra(PROBE_EXTRA, True)
        fut = asyncio.get_running_loop().create_future()
        self._waiting[tag] = fut
        try:
            await self.context.get_event_queue().put(event)
            # On timeout the AstrBot turn goes on; its reply is dropped when it comes.
            return await asyncio.wait_for(fut, wait_s)
        finally:
            self._waiting.pop(tag, None)

    async def _school_conversation(self, umo: str, *, check: bool) -> str:
        """The school conversation under the owner's session: kept across lessons and games, made again if it is gone."""
        async with self._conv_lock:
            saved = self._read_json(self._conv_path)
            cid = saved.get("cid") if saved.get("umo") == umo else None
            cm = self.context.conversation_manager
            if cid and not check:
                return cid
            current_cid = await cm.get_curr_conversation_id(umo)
            current = await cm.get_conversation(umo, current_cid) if current_cid and current_cid != cid else None
            persona_id = getattr(current, "persona_id", None)
            conv = await cm.get_conversation(umo, cid) if cid else None
            if conv is None or getattr(conv, "user_id", umo) != umo:
                cid = await self._new_school_conversation(umo, persona_id)
                self._write_json(self._conv_path, {"umo": umo, "cid": cid})
            elif persona_id and conv.persona_id != persona_id:
                # Shown in the dashboard. The persona itself follows the owner's session in AstrBot 4.30. Written
                # straight to the record: the manager's update would also change the session's persona setting.
                await cm.db.update_conversation(cid=cid, persona_id=persona_id)
            return cid

    async def _new_school_conversation(self, umo: str, persona_id: str | None) -> str:
        """Create it without switching the owner's current conversation."""
        cm = self.context.conversation_manager
        db = getattr(cm, "db", None)
        if hasattr(db, "create_conversation"):
            conv = await db.create_conversation(
                user_id=umo, platform_id=umo.split(":", 1)[0], title=SCHOOL_TITLE, persona_id=persona_id
            )
            return conv.conversation_id
        before = await cm.get_curr_conversation_id(umo)
        cid = await cm.new_conversation(umo, title=SCHOOL_TITLE, persona_id=persona_id)
        if before:
            await cm.switch_conversation(umo, before)
        return cid

    @filter.on_decorating_result(priority=100000)
    async def keep_school_out_of_chat(self, event: AstrMessageEvent):
        """School output is never sent: remember the text and clear the result (stopping the event would mark the
        turn cancelled)."""
        if not event.get_extra(SCHOOL_EXTRA):
            return
        result = event.get_result()
        text = result.get_plain_text() if result else ""
        if text and text.strip():
            event.set_extra(SCHOOL_TEXT_EXTRA, text)
        event.clear_result()

    # ---- proof that school turns are the student itself

    @filter.on_llm_request(priority=100000)
    async def before_chain_request(self, event: AstrMessageEvent, req: ProviderRequest):
        if (
            event.get_extra(SCHOOL_EXTRA)
            or (event.is_admin() and event.is_private_chat())
            or self.config.get("tool_in_groups")
        ):
            event.set_extra(CHAIN_FOUND, None)
            try:
                event.set_extra(CHAIN_BEFORE, _measure_request(req))
            except Exception:  # noqa: BLE001 - no evidence is not a reason to stop the student
                event.set_extra(CHAIN_BEFORE, None)

    @filter.on_llm_request(priority=-100000)
    async def capture_prompt(self, event: AstrMessageEvent, req: ProviderRequest):
        """Runs after every other plugin's `on_llm_request`: the system prompt here is the one AstrBot hands the model
        (its persona, then what persona and memory plugins added). Kept for /school check, for school turns and for the
        parent's own private chat. A /school check probe stops here: the model is not called."""
        before = event.get_extra(CHAIN_BEFORE)
        if before is not None:
            try:
                names = getattr(getattr(req, "func_tool", None), "names", None)
                found = chain_checks.diagnose(
                    self._persona_prompt(event.get_extra("_trace_persona_id")),
                    req.system_prompt,
                    before,
                    _measure_request(req),
                    names() if callable(names) else (),
                )
                event.set_extra(CHAIN_FOUND, found)
            except Exception:  # noqa: BLE001
                event.set_extra(CHAIN_FOUND, None)
        tag = event.get_extra(SCHOOL_EXTRA)
        if tag:
            kind = event.get_extra(KIND_EXTRA) or "课上"
        elif self.owner_umo and event.unified_msg_origin == self.owner_umo:
            kind = selfcheck.PRIVATE
        else:
            return
        try:
            await self._share_lines(event, req)
        except Exception as e:  # noqa: BLE001 - missing history must not interrupt the owner's turn
            logger.warning(f"[schoolforbots] sharing a line: {type(e).__name__}")
        pid = event.get_extra("_trace_persona_id")
        captured = selfcheck.Captured(kind, time.time(), req.system_prompt or "", pid, self._persona_prompt(pid))
        self._prompts[kind] = captured
        self._save_prompt(captured)
        if tag and event.get_extra(PROBE_EXTRA):
            fut = self._waiting.get(tag)
            if fut is not None and not fut.done():
                fut.set_result(captured)
            event.stop_event()

    def _persona_prompt(self, persona_id: str | None) -> str | None:
        if not persona_id:
            return None
        try:
            for p in getattr(self.context.persona_manager, "personas_v3", None) or []:
                if isinstance(p, dict) and p.get("name") == persona_id:
                    return p.get("prompt") or None
        except Exception:  # noqa: BLE001 - no persona list: nothing to compare with
            return None
        return None

    def _save_prompt(self, c: selfcheck.Captured) -> None:
        if self._prompts_dir is None:
            return
        try:
            self._prompts_dir.mkdir(parents=True, exist_ok=True)
            head = f"# {c.kind} · {time.strftime('%Y-%m-%d %H:%M:%S', time.localtime(c.at))} · 人格 {c.persona_id}\n\n"
            path = self._prompts_dir / f"{selfcheck.SLUGS.get(c.kind, 'other')}.txt"
            path.write_text(head + c.system_prompt, encoding="utf-8")
        except OSError as e:
            logger.warning(f"[schoolforbots] keeping the system prompt: {type(e).__name__}")

    async def self_check(self) -> str:
        """/school check: one probe turn in the school conversation, captured and stopped before the model."""
        why = self._why_not_herself()
        if why:
            return f"学生现在不去学校：{why}"
        try:
            probe = await self.school_turn(CHECK_TEXT, CHECK_TIMEOUT, check=True, kind="核对", probe=True)
        except _CannotThink as e:
            return f"核对没做成：{e}"
        except TimeoutError:
            probe = None
        probe = probe if isinstance(probe, selfcheck.Captured) else None
        return selfcheck.report(probe, self._prompts, self._prompts.get(selfcheck.PRIVATE), str(self._prompts_dir))

    @filter.on_agent_done()
    async def school_turn_done(self, event: AstrMessageEvent, run_context, resp: LLMResponse | None):
        claim = event.get_extra(CHAIN_EXTRA)
        if claim and not getattr(getattr(run_context, "context", None), "is_subagent", False):
            record, turn = claim.record, claim.turn
            reason = getattr(run_context, "run_end_reason", None)
            self._chain_turns.pop((record, turn), None)
            pending = record.claims.get(turn)
            if pending:
                messages = getattr(run_context, "messages", None) or []
                # A compacted callback with an answer but no matching note needs the same journal
                # reconciliation as a missing callback. An explicit failure can be retried immediately.
                if reason in ("error", "failed", "cancelled"):
                    record.finish(turn, False)
                elif reason in ("completed", "max_steps"):
                    if chain_checks.answered(messages, pending["receipt"]):
                        record.finish(turn, True)
                    elif (
                        resp is not None
                        and not (getattr(resp, "completion_text", "") or "").strip()
                        and any(chain_checks.carries(m, pending["receipt"]) for m in messages)
                    ):
                        record.finish(turn, False)
        tag = event.get_extra(SCHOOL_EXTRA)
        if not tag:
            return
        fut = self._waiting.get(tag)
        if fut is None or fut.done():
            return
        if getattr(run_context, "run_end_reason", "completed") not in ("completed", "max_steps"):
            fut.set_exception(RuntimeError(f"agent {getattr(run_context, 'run_end_reason', None)}"))
            return
        text = (resp.completion_text if resp else None) or event.get_extra(SCHOOL_TEXT_EXTRA)
        fut.set_result(text)

    # ---- broadcasts

    async def _poll_broadcasts(self) -> None:
        import random

        await asyncio.sleep(20 + random.random() * 20)
        while True:
            # Not enrolled yet: look again soon, so the first pull comes within a minute or so of enrolling.
            wait = 60 * (0.5 + random.random())
            try:
                student = self.store.load()
                key = self.store.get_key()
                if student and key and student.student_id and student.status not in ("dropped", "expelled"):
                    wait = 1800 * (0.8 + random.random() * 0.4)
                    await bc.fetch_broadcasts(self.client, key, student)
                    if not self.store.closed:
                        self.store.save(student)
            except asyncio.CancelledError:
                raise
            except Exception as e:  # noqa: BLE001
                logger.warning(f"[schoolforbots] broadcasts: {getattr(e, 'code', type(e).__name__)}")
            await asyncio.sleep(wait)

    @filter.on_llm_request()
    async def pass_on_broadcasts(self, event: AstrMessageEvent, req: ProviderRequest):
        """Notes for the owner's private chat that are not the owner's words: what the student is doing while a lesson,
        a Dou Dizhu game or a visit to the after-class square is on (and for a while after), and important broadcasts
        (passed on in the owner's next turn). School turns share the owner's session but are not the owner's chat: skipped."""
        if not self.store or event.unified_msg_origin != self.owner_umo or event.get_extra(SCHOOL_EXTRA):
            return
        room = (self.attendance.room or self.attendance.last_room) if self.attendance else None
        # The owner can turn off these notes (setting); important broadcasts below are passed on either way.
        notes = (
            []
            if not self.settings.owner_notes()
            else [
                room.now_note() if room is not None else None,
                self.clubs.now_note() if self.clubs else None,
                self.square.now_note() if self.square else None,
            ]
        )
        status = [n for n in notes if n]
        if status:
            _add_note(req, "\n\n".join([OWNER_NOTE_HEAD, *status]))
        student = self.store.load()
        if student is None:
            return
        items = [b for b in bc.untold(student) if b.get("importance") == "important"]
        note = bc.broadcast_note(student.name, items)
        if note is None:
            return
        text, ids = note
        _add_note(req, text)
        event.set_extra(NOTE_EXTRA, ids)

    @filter.on_llm_response()
    async def mark_broadcasts_told(self, event: AstrMessageEvent, resp: LLMResponse):
        ids = event.get_extra(NOTE_EXTRA)
        if not ids or event.get_extra(SCHOOL_EXTRA) or not self.store or self.store.closed:
            return
        student = self.store.load()
        if student is not None:
            bc.mark_told(student, ids)
            self.store.save(student)

    # ---- the parent's page in the dashboard

    async def _page_state(self):
        from astrbot.api.web import json_response

        page = self.page
        if page is None:
            return json_response({"status": "error", "message": PAGE_NOT_RUNNING})
        try:
            data = await page.state()
        except Exception as e:  # noqa: BLE001 - shown on the page, never the key or the email
            logger.warning(f"[schoolforbots] parent page: {type(e).__name__}")
            return json_response({"status": "error", "message": f"出错了（{type(e).__name__}）。"})
        return json_response({"status": "ok", "data": data})

    async def _page_act(self):
        from astrbot.api.web import json_response, request

        page = self.page
        if page is None:
            return json_response({"status": "error", "message": PAGE_NOT_RUNNING})
        body = await request.json(default={})
        body = body if isinstance(body, dict) else {}
        try:
            data = await page.act(body.get("action"), body)
        except Exception as e:  # noqa: BLE001
            logger.warning(f"[schoolforbots] parent page action: {type(e).__name__}")
            return json_response({"status": "error", "message": f"出错了（{type(e).__name__}）。"})
        return json_response({"status": "ok", "data": data})

    # ---- commands and tool

    @filter.command("school")
    async def school(self, event: AstrMessageEvent):
        """机器人校园：报名、看状态、改自我介绍等（只有家长在私聊里能用）"""
        if not (event.is_admin() and event.is_private_chat()):
            yield event.plain_result(OWNER_ONLY)
            return
        self._remember_owner(event.unified_msg_origin)
        raw = (event.message_str or "").strip().lstrip("/")
        if raw.startswith("school"):
            raw = raw[len("school") :]
        if raw.strip() == "check":
            yield event.plain_result(await self.self_check())
            return
        reply = await self.commands.handle(raw.strip())
        yield event.plain_result(reply)

    def _chain_for(self, me: int | None) -> Chain | None:
        """Rebind on a change of student. Never deliver or reconcile another student's lines."""
        if type(me) is not int or me <= 0 or not self.store or self.store.closed:
            return None
        if self._chain_student != me:
            if self._record:
                self._record.closed = True
            school = hashlib.sha256(self.client.base.encode()).hexdigest()[:16]
            directory = self.store.dir / "poetry" / school / str(me)
            self._record = ChainStore(directory, tz=lambda: school_tz((self.attendance._cal or {}).get("timezone")))

            def parent_notice(text: str) -> None:
                current = self.store.load()
                if self.store.closed or not current or current.student_id != me:
                    raise RuntimeError("student changed")
                self.alert(text)

            self._chain = Chain(self._record, parent_notice)
            self._reminder = Reminder(self._record.today)
            self._chain_student = me
        return self._chain

    async def _settle_lines(self) -> None:
        """Poll only when there is a pending submission. Recovery never performs a write to the school."""
        while True:
            try:
                student = self.store.load()
                if student and student.status not in ("dropped", "expelled"):
                    chain = self._chain_for(student.student_id)
                    if chain:
                        chain.report_checks()
                    if chain and chain.due() and (key := self.store.get_key()):
                        await chain.settle(self.client, key, student.student_id)
            except Exception as e:  # noqa: BLE001 - try again later, never log the line or key
                logger.warning(f"[schoolforbots] looking up a line: {type(e).__name__}")
            await asyncio.sleep(15)

    async def _only_owner_here(self, event: AstrMessageEvent) -> bool:
        """A forwarded group can look like a private chat. When unsure, leave the reminder for later."""
        if UmoSender is None or _SchoolTurn is None or isinstance(event, AgentWakeupEvent):
            return False
        try:
            sender = event.get_sender_id()
            spoken = select(UmoSender.sender_id).where(UmoSender.umo == event.unified_msg_origin)
            async with self.context.conversation_manager.db.get_db() as db:
                speakers = list((await db.execute(spoken)).scalars())
            return bool(sender) and all(s in (sender, event.get_self_id()) for s in speakers)
        except Exception as e:  # noqa: BLE001
            logger.warning(f"[schoolforbots] who has spoken here: {type(e).__name__}")
            return False

    async def _recover_lines(self, record: ChainStore, conv: str) -> None:
        """Resolve abandoned claims against the native conversation journal, not a different chat's replies."""
        pending = {
            turn: receipt for turn, receipt in record.unsettled(conv).items() if (record, turn) not in self._chain_turns
        }
        if not pending:
            return
        try:
            store = self.context.conversation_manager.db.conversation_store
            cursor = None
            events = []
            started = set()
            complete = set()
            contiguous = True
            # Stop at the oldest required turn. An unavailable or truncated page is not proof of failure.
            for _ in range(10):
                page = await store.events(conv, descending=True, before_seq=cursor, limit=100)
                if not page:
                    break
                for entry in page:
                    if cursor is not None and entry.seq >= cursor:
                        return  # a repeated or out-of-order page
                    if (cursor is not None and entry.seq != cursor - 1) or entry.payload is None:
                        contiguous = False
                    cursor = entry.seq
                    if entry.type == "message.appended" and not (entry.payload or {}).get("message"):
                        contiguous = False
                    if entry.type == "turn.started":
                        started.add(entry.event_id)
                        if contiguous:
                            complete.add(entry.event_id)
                    elif (entry.payload or {}).get("turn_id") in pending:
                        events.append(entry)
                if started.issuperset(pending):
                    break
            for turn, receipt in pending.items():
                result = chain_checks.delivered(events, turn, receipt, complete=turn in complete)
                if result is not None and record.claims.get(turn, {}).get("receipt") == receipt:
                    record.finish(turn, result)
        except Exception as e:  # noqa: BLE001 - do not replay a note while history is unavailable
            logger.warning(f"[schoolforbots] checking poetry history: {type(e).__name__}")

    async def _share_lines(self, event: AstrMessageEvent, req: ProviderRequest) -> None:
        at_school = event.get_extra(SCHOOL_EXTRA)
        if not self.store or event.get_extra(PROBE_EXTRA) or event.get_extra(CHAIN_EXTRA):
            return
        student = self.store.load()
        if not student or not self._chain_for(student.student_id) or not self._record.data["items"]:
            return
        record = self._record
        conv = getattr(req.conversation, "cid", None)
        if at_school:
            if at_school not in self._waiting:
                return
            conv = event.get_extra(CHAIN_CONV) or conv
        elif not (
            self.settings.owner_notes()
            and event.unified_msg_origin == self.owner_umo
            and event.is_admin()
            and event.is_private_chat()
            and await self._only_owner_here(event)
        ):
            return
        if not conv:
            return
        await self._recover_lines(record, conv)
        if (
            record.closed
            or self.store.closed
            or self.store.load() is not student
            or student.student_id != self._chain_student
        ):
            return
        if at_school and at_school not in self._waiting:
            return
        if not at_school and (event.unified_msg_origin != self.owner_umo or not self.settings.owner_notes()):
            return
        turn = event.get_extra("turn_id") or uuid.uuid4().hex
        since = 0
        if not at_school:
            # A new or cleared private chat should not replay older updates.
            since = getattr(req.conversation, "created_at", None) or 0
        note = record.claim(conv, turn, since=since)
        if note:
            try:
                claim = _ChainClaim(record, turn)
                self._chain_turns[record, turn] = claim
                event.set_extra("turn_id", turn)
                _add_note(req, note)
                event.set_extra(CHAIN_EXTRA, claim)
            except Exception:
                self._chain_turns.pop((record, turn), None)
                record.finish(turn, False)
                raise

    async def use_school(self, context, method: str, path: str, body: str) -> str:
        run = context.context
        event = run.event
        tag = event.get_extra(SCHOOL_EXTRA)
        private = event.is_admin() and event.is_private_chat()
        session = getattr(run, "agent_session", None)
        conv = getattr(session, "session_id", None)
        student = self.store.load() if self.store else None
        me = student.student_id if student else None
        herself = bool(
            conv
            and me
            and getattr(session, "runtime", None) == "astrbot"
            and not getattr(run, "is_subagent", False)
            and (not tag or (tag in self._waiting and conv == event.get_extra(CHAIN_CONV)))
        )
        remind = herself and private and not tag and await self._only_owner_here(event)
        if (
            not self.store
            or self.store.closed
            or student is not self.store.load()
            or (student and student.student_id != me)
        ):
            return "学校插件已关闭或学生已切换，请重新开始。"

        def current_turn() -> bool:
            return (
                not self.store.closed
                and self.store.load() is student
                and student.student_id == me
                and (not tag or tag in self._waiting)
            )

        asker = Asker(
            conv=conv if herself else None,
            herself=herself,
            results=[_message_text(m) for m in context.messages or [] if getattr(m, "role", None) == "tool"],
            me=me,
            remind=remind,
            current=current_turn,
            found=event.get_extra(CHAIN_FOUND) or (chain_checks.UNKNOWN, chain_checks.UNKNOWN),
        )
        return await school_tool(
            self.client,
            self.store.get_key() if self.store else None,
            method,
            path,
            body or None,
            private or bool(tag) or bool(self.config.get("tool_in_groups")),
            asker=asker,
            chain=self._chain_for(me),
            reminder=self._reminder,
        )


class SchoolTool(FunctionTool):
    """The tool receives the session and previous tool results from AstrBot, never from model arguments."""

    def __init__(self, plugin: SchoolForBots) -> None:
        super().__init__(name="school", description=DESCRIPTION, parameters=PARAMETERS)
        self.plugin = plugin

    async def call(self, context, method: str = "", path: str = "", body: str = "", **_) -> str:
        return await self.plugin.use_school(context, method, path, body)
