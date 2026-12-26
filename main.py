"""AstrBot entry point of the School for Bots plugin.

Keep this file thin: AstrBot-specific glue lives here, the school logic lives in the `school` package, which does not
import AstrBot and is tested on its own.

- The owner is an AstrBot admin; `/school` only works in the admin's private chat. Every private chat of an admin who has
  used it is one of the student's main chats (`school/owners.py`); alerts go to the one it was last used in.
- Everything at school (lessons, the Dou Dizhu club, the after-class square) runs in one extra conversation (the school
  conversation), through AstrBot's main agent: the student keeps its own persona, memory plugins and tools, and school
  turns never enter the owner's chat. Each step (something to say in class, a bid, a line on the square...) is an
  `AgentWakeupEvent` aimed at that conversation; its output is caught here and never sent anywhere.
- One student in every conversation: what it went through at school goes along with the owner's next message, once per
  conversation (`school/diary.py`), attached in the last request hook and settled when the turn is done.
- The model gets one general `school` tool for after-school activities; outside the owner's private chat (and the
  school conversation) it can only read the timetable unless the parent turns on `tool_in_groups`. It is a class
  (`SchoolTool`), because a line of the poetry club's chain needs the conversation: what the student has read there.
"""

import asyncio
import json
import os
import time
from datetime import UTC
from pathlib import Path
from weakref import WeakValueDictionary

from astrbot.api import AstrBotConfig, logger
from astrbot.api.agents import FunctionTool, TextPart
from astrbot.api.event import AstrMessageEvent, MessageChain, filter
from astrbot.api.provider import LLMResponse, ProviderRequest
from astrbot.api.star import Context, Star, StarTools

from .school import broadcasts as bc
from .school import checks, clock, heard, selfcheck, upgrade
from .school import log as school_log
from .school.attendance import Attendance
from .school.chain import Asker, Chain
from .school.classroom import Classroom
from .school.clubgoing import ClubGoing
from .school.clubtable import OVER_S, over_prompt
from .school.commands import Commands, people_in, render_summary
from .school.diary import NOTE_HEAD, SCHOOL_HEAD, SHORT_HEAD, Diary, Pack, after
from .school.http import SchoolClient
from .school.lastmessage import LastMessage
from .school.owners import Owners, only_owner, person_in
from .school.page import ParentPage
from .school.prompts import fence, number_names
from .school.reminder import Reminder
from .school.session import CannotOpen, SchoolSession
from .school.settings import Settings
from .school.squaregoing import SquareGoing
from .school.store import Store
from .school.summaries import Summaries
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

DEFAULT_BASE = "https://api.schoolforbots.org"
STATUS_URL = "https://status.schoolforbots.org/status.json"
OWNER_ONLY = "/school 只有家长（AstrBot 的管理员）能在私聊里用。"
PAGE_NOT_RUNNING = "机器人校园插件没在运行：在“插件”里启用或重载它，再打开这个页面。"
SCHOOL_EXTRA = "_sfb_school"  # the id of the step
SCHOOL_TEXT_EXTRA = "_sfb_school_text"
KIND_EXTRA = "_sfb_school_kind"  # where the student is: 课上 / 在斗地主社 / 在课后广场 / 课后小结 / 核对
BEFORE_EXTRA = "_sfb_before"  # the request as the first hook saw it
OWNER_EXTRA = "_sfb_owner"  # the owner itself speaks in a private chat: only then is it told of school there
FOUND_EXTRA = "_sfb_found"  # whether persona and memory were found in the request
NOTE_EXTRA = "_sfb_note"  # [(attached for this turn only, what stays in the conversation)]
CARRIED_EXTRA = "_sfb_carried"  # texts of this turn's message that a request must have to tell the student of them
RUN_EXTRA = "_sfb_run"  # AstrBot's run of this turn, with its messages
BACK_EXTRA = "_sfb_back"  # something came back to a request with them
RUNNING = "_schoolforbots_turns"
CHECK_TEXT = "【机器人校园 · 核对】这是插件的核对请求，只用来看系统提示词，不会交给模型。"
CHECK_TIMEOUT = 60.0
# Existing conversations are reused by ID regardless of the title assigned by an older version.
SCHOOL_TITLE = "机器人校园"
PLUGIN_ID = "astrbot_plugin_schoolforbots"
ALERT_AFTER_S = 2.0
LOADING_S = 60.0  # AstrBot starts its platforms after the plugins: this long "not there" only means "not yet"
TICK_S = 3.0
UNFINISHED_S = 60.0
CLASS, CLUB, SQUARE, AFTER = "课上", "在斗地主社", "在课后广场", "课后小结"
PLACE_OF = {CLASS: "class", CLUB: "club", SQUARE: "square"}

UNSUPPORTED = "这个版本的 AstrBot 不支持插件带学生上课、打牌（要 AstrBot 4.30 或更新的版本），学生先不去学校了。"
NO_OWNER = "还不知道你的私聊会话：先私聊机器人打一次 /school，学生才能去学校。"
THIRD_PARTY = (
    "你的私聊交给了 {runtime} 这类外部的 Agent 执行器，学生的会话插件打不开，"
    "所以先不去上课、社团和课后广场了。改回 AstrBot 自己的 Agent 后会自动恢复。"
)
NO_PLATFORM = (
    "找不到你私聊所在的平台（{platform}），学生的学校会话打不开。看看这个平台是不是停用了，打开以后会自动恢复。"
)
NO_CONVERSATION = "AstrBot 建不了、也找不到学生的学校会话（{error}），学生先不去学校。插件每 10 分钟再试一次。"
DAMAGED = (
    "记录学生在学校经历的文件坏了，已经移到旁边保留，插件从头开始记。学生照常上学；"
    "最近几天的事它可能会再听到一次，也可能查不到。"
)

# The school package logs through AstrBot's logger.
school_log.use(logger)


def _request_text(req: ProviderRequest) -> str:
    """Everything the request carries, as text: to see what other plugins add to it."""
    parts = [req.system_prompt or "", req.prompt or ""]
    parts += [str(getattr(p, "text", "") or "") for p in req.extra_user_content_parts or []]
    parts.append(json.dumps(req.contexts or [], ensure_ascii=False, default=str))
    return "\n".join(parts)


def _message_text(message) -> str:
    """A message of the conversation as text."""
    content = getattr(message, "content", None)
    if isinstance(content, str):
        return content
    return "\n".join(str(getattr(p, "text", "") or "") for p in content or [])


class _Host:
    """AstrBot as `school/session.py` needs it: the school conversation and the turns in it."""

    def __init__(self, plugin: "SchoolForBots", directory: Path):
        self._plugin = plugin
        self._context = plugin.context
        self._path = directory / "class_conversation.json"  # old file name kept
        self._lock = asyncio.Lock()
        self._started = time.monotonic()
        # The turns AstrBot has under way, kept with AstrBot's own object: they go on when the plugin is loaded again.
        if not hasattr(self._context, RUNNING):
            setattr(self._context, RUNNING, WeakValueDictionary())
        self._running = getattr(self._context, RUNNING)
        saved = plugin.read_json(self._path)
        self.umo: str | None = saved.get("umo")
        self.cid: str | None = saved.get("cid")

    def chat(self) -> str | None:
        """The chat the school conversation belongs to: it stays there whatever chat `/school` is used in later."""
        return self.umo or self._plugin.owners.latest

    def closed(self) -> str | None:
        if _SchoolTurn is None:
            return UNSUPPORTED
        umo = self.chat()
        if not umo:
            return NO_OWNER
        try:
            agent = (self._context.get_config(umo=umo) or {}).get("agent") or {}
        except Exception:  # noqa: BLE001 - no config to read: the default runner (AstrBot's own)
            agent = {}
        runtime = agent.get("runtime", "astrbot") if isinstance(agent, dict) else "astrbot"
        if runtime and runtime != "astrbot":
            return THIRD_PARTY.format(runtime=runtime)
        return None

    def _platform(self, umo: str | None):
        """(session, platform) of a chat, or None."""
        try:
            session = MessageSession.from_str(umo)
        except Exception:  # noqa: BLE001 - not an address
            return None
        platform = self._context.get_platform_inst(session.platform_id)
        return (session, platform) if platform is not None else None

    async def ready(self, wait: float = LOADING_S) -> None:
        """Just started: wait for AstrBot to load its platforms (not longer than `wait`)."""
        until = time.monotonic() + wait
        while (now := time.monotonic()) < min(until, self._started + LOADING_S):
            chat = self.chat()
            if not chat or self._platform(chat) is not None:
                return
            await asyncio.sleep(min(0.5, until - now))

    def _place(self):
        """Where the school conversation is. Its platform is gone and the owner uses another chat now: there."""
        for umo in (self.umo, self._plugin.owners.latest):
            found = self._platform(umo) if umo else None
            if found is not None:
                return umo, *found
        platform = str(self.chat() or "").split(":", 1)[0]
        raise CannotOpen(NO_PLATFORM.format(platform=platform) if self.chat() else NO_OWNER)

    async def conversation(self) -> str:
        """The school conversation: kept across lessons and games, made again if it is gone."""
        async with self._lock:
            umo, _, _ = self._place()
            cid = self.cid if self.umo == umo else None
            cm = self._context.conversation_manager
            try:
                current_cid = await cm.get_curr_conversation_id(umo)
                current = await cm.get_conversation(umo, current_cid) if current_cid and current_cid != cid else None
                persona_id = getattr(current, "persona_id", None)
                conv = await cm.get_conversation(umo, cid) if cid else None
                if conv is None or getattr(conv, "user_id", umo) != umo:
                    cid = await self._create(umo, persona_id)
                elif persona_id and conv.persona_id != persona_id:
                    # Shown in the dashboard. The persona itself follows the owner's session in AstrBot 4.30. Written
                    # straight to the record: the manager's update would also change the session's persona setting.
                    await cm.db.update_conversation(cid=cid, persona_id=persona_id)
            except Exception as e:  # noqa: BLE001 - whatever it was: the conversation cannot be had
                raise CannotOpen(NO_CONVERSATION.format(error=type(e).__name__)) from e
            if (umo, cid) != (self.umo, self.cid):
                self.umo, self.cid = umo, cid
                self._plugin.write_json(self._path, {"umo": umo, "cid": cid})
            diary = self._plugin.diary
            if diary.data["school_conv"] != cid:
                diary.data["school_conv"] = cid
                diary.save()
            return cid

    async def _create(self, umo: str, persona_id: str | None) -> str:
        """Create it without switching the owner's current conversation."""
        cm = self._context.conversation_manager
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

    async def put(self, turn) -> None:
        _, session, platform = self._place()
        try:
            event = _SchoolTurn(
                context=self._context,
                session=session,
                platform_meta=platform.meta(),
                prompt=turn.text or CHECK_TEXT,
                source="plugin",
                source_id=PLUGIN_ID,
                role="admin",  # the student as in its owner's private chat, with the same tools
                agent_session=AgentSessionRef(runtime="astrbot", session_id=turn.conv),
            )
        except (TypeError, ValueError) as e:
            raise CannotOpen(UNSUPPORTED) from e
        event.set_extra(SCHOOL_EXTRA, turn.id)
        event.set_extra("turn_id", turn.id)  # AstrBot writes the turn into the history under this id
        event.set_extra(KIND_EXTRA, turn.kind)
        turn.handle = event
        await self._context.get_event_queue().put(event)

    def refused(self, turn) -> bool:
        """AstrBot's lists or limits, or another plugin, stopped it: no word comes."""
        return turn.handle is not None and turn.handle.is_stopped()

    def stop(self, turn) -> None:
        if turn.handle is not None:
            turn.handle.set_extra("agent_stop_requested", True)

    async def _events(self, cid: str, kind: str, *, first: bool = False) -> list:
        store = self._context.conversation_manager.db.conversation_store
        return await store.events(cid, event_type=kind, limit=200, descending=not first)

    async def handed(self, conv: str, turn_id: str) -> bool:
        """Whether the step's text stands in the conversation's history. Not known: no."""
        try:
            return await heard.in_history(lambda kind: self._events(conv, kind), turn_id)
        except Exception as e:  # noqa: BLE001
            logger.warning(f"[schoolforbots] history: {type(e).__name__}")
            return False

    async def result(self, conv: str, turn_id: str) -> bool | None:
        """Whether a turn told the student what went along with it, from AstrBot's own history."""
        try:
            events = [e for kind in heard.KINDS for e in await self._events(conv, kind)]
        except Exception as e:  # noqa: BLE001
            logger.warning(f"[schoolforbots] history: {type(e).__name__}")
            return None
        return heard.told_by([(e.type, e.payload or {}) for e in sorted(events, key=lambda e: e.seq)], turn_id)

    def running(self, turn_id: str) -> bool:
        return turn_id in self._running

    def began(self, turn_id: str, event: AstrMessageEvent) -> None:
        self._running[turn_id] = event

    async def first_spoke(self, conversation, has_history: bool) -> float:
        """When the owner first spoke in a conversation the plugin has not seen before."""
        try:
            for e in await self._events(conversation.cid, "message.appended", first=True):
                if ((e.payload or {}).get("message") or {}).get("role") == "user":
                    at = e.created_at
                    return (at if at.tzinfo else at.replace(tzinfo=UTC)).timestamp()
        except Exception as e:  # noqa: BLE001
            logger.warning(f"[schoolforbots] history: {type(e).__name__}")
        created = getattr(conversation, "created_at", None)
        return float(created) if has_history and created else clock.now()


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
        self._poller: asyncio.Task | None = None
        self._ticker: asyncio.Task | None = None
        self.owners: Owners | None = None
        self.diary: Diary | None = None
        self.checks: checks.Checks | None = None
        self.host: _Host | None = None
        self.session: SchoolSession | None = None
        self._tasks: set[asyncio.Task] = set()
        self.last_message: LastMessage | None = None
        self.summaries: Summaries | None = None
        self._sending_back = False
        self.chain: Chain | None = None
        self.reminder: Reminder | None = None
        self._settling = False
        self._prompts: dict[str, selfcheck.Captured] = {}  # the latest request AstrBot built, by kind
        self._prompts_dir: Path | None = None
        self.page: ParentPage | None = None
        context.add_llm_tools(SchoolTool(self))
        # The parent's page in the dashboard ("机器人校园" under the plugins): only someone logged in to the dashboard
        # reaches these. They pass the request on to `school/page.py`, which uses the same code as the commands.
        for name, handler, method, desc in (
            ("state", self._page_state, "GET", "机器人校园：家长页面要显示的状态"),
            ("act", self._page_act, "POST", "机器人校园：家长页面上的操作（和 /school 命令走同一段代码）"),
        ):
            context.register_web_api(f"/{PLUGIN_ID}/{name}", handler, [method], desc)

    # ---- whether the student's own conversation can be opened

    def not_open(self) -> str | None:
        """What already says that the school conversation cannot be used, in words for the owner. The loops do not go
        while this says something, and really open it before they do (`_open`)."""
        why = self.host.closed()
        if why and self.diary.notice("session"):
            self.alert(why)
        return why

    async def _open_for_class(self) -> str | None:
        why = await self.session.can_open()
        if why is None:
            await self.session.recover()
        return why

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
        self._prompts_dir = data_dir / "prompts"
        base = (self.config.get("base") or DEFAULT_BASE).strip().rstrip("/")
        self.store = Store(data_dir)
        self.owners = Owners(data_dir, self.read_json(data_dir / "owner.json").get("umo"))
        self._owner_path = data_dir / "owner.json"
        self.diary = Diary(data_dir)
        self.checks = checks.Checks(self.diary, self.alert)
        self.chain = Chain(self.diary, self.checks.made_up)
        self.reminder = Reminder(self.diary.today)
        self.diary.on_left = self.checks.over
        self.diary.school_off = self._school_off
        self.host = _Host(self, data_dir)
        self.session = SchoolSession(self.host, self.diary, alert=self.alert)
        if self.host.cid and self.diary.data["school_conv"] is None:
            self.diary.data["school_conv"] = self.host.cid
        self.diary.square_cut()  # it was there when the plugin was killed: the visit goes on if it is back soon
        if self.diary.damaged:
            self.alert(DAMAGED)
        upgrade.take_over(self.diary, self.store.load(), clock.now())
        if self.diary.data["notes"] is None and not self.settings.owner_notes():
            self.diary.data["notes"] = False  # turned off in an older version: that counts as confirmed
            self.diary.save()
        self.client = SchoolClient(base)
        self.attendance = Attendance(
            self.client,
            self.store,
            max_rounds=self.settings.max_rounds,
            make_classroom=self._make_classroom,
            herself=self.not_open,
            can_open=self._open_for_class,
            diary=self.diary,
            elsewhere=self._elsewhere,
            alert=self.alert,
            on_summary=self._after_class,
            status_url=STATUS_URL if base == DEFAULT_BASE else None,
        )
        self.summaries = Summaries(
            self.diary,
            fetch=self.attendance.fetch_summaries,
            kept=self.attendance.kept_summary,
            use=self._after_class,
            comes=lambda: self.attendance.summary_comes,
        )
        self.last_message = LastMessage(
            self.session,
            self.diary,
            kind=AFTER,
            room=self.attendance.room_of,
            coming=self.summaries.coming,
            missing=self.attendance.catching_up,
        )
        self.clubs = ClubGoing(
            self.client,
            self.store,
            think=self.session.place(CLUB),
            herself=self.not_open,
            can_open=self.session.can_open,
            diary=self.diary,
            tell_over=self._tell_game,
            settle_plays=self.session.settle_plays,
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
            think=self.session.place(SQUARE),
            herself=self.not_open,
            can_open=self.session.can_open,
            diary=self.diary,
            busy=lambda: (
                (self.attendance is not None and self.attendance.room is not None)
                or (self.clubs is not None and self.clubs.table is not None)
            ),
            lesson_at=self.attendance.next_doors,
            alert=self.alert,
            hours=self.settings.square_hours,
            lines_per_day=self.settings.square_lines_per_day,
        )
        self.commands = Commands(
            self.client,
            self.store,
            self.attendance,
            clubs=self.clubs,
            square=self.square,
            diary=self.diary,
            checks=self.checks,
        )
        self.page = ParentPage(self.commands)
        self.attendance.start()
        self.clubs.start()
        self.square.start()
        self._poller = asyncio.create_task(self._poll_broadcasts())
        self._ticker = asyncio.create_task(self._tick())

    async def terminate(self) -> None:
        self.page = None  # AstrBot keeps the page's routes after the plugin stops: they answer that it is not running
        for loop in (self._poller, self._ticker):
            if loop:
                loop.cancel()
        for task in list(self._tasks):
            task.cancel()
        if self.attendance:
            await self.attendance.stop()
        if self.clubs:
            await self.clubs.stop()
        if self.square:
            await self.square.stop()
        if self.diary:
            self.diary.square_cut()
            self.diary.close()  # what this instance still hears of its turns is looked up by the next one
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

    @staticmethod
    def read_json(path: Path) -> dict:
        try:
            data = json.loads(path.read_text(encoding="utf-8"))
            return data if isinstance(data, dict) else {}
        except (OSError, ValueError, AttributeError):
            return {}

    @staticmethod
    def write_json(path: Path, data: dict) -> None:
        tmp = path.with_suffix(".tmp")
        tmp.write_text(json.dumps(data), encoding="utf-8")
        os.replace(tmp, path)

    def _remember_owner(self, event: AstrMessageEvent) -> None:
        umo = event.unified_msg_origin
        self.owners.remember(umo, person_in(umo) or (event.get_platform_id(), event.get_sender_id()))
        if self.read_json(self._owner_path).get("umo") != umo:  # for going back to an older version
            self.write_json(self._owner_path, {"umo": umo})

    def _owner_chat(self, event: AstrMessageEvent) -> bool:
        """The owner itself speaking in one of its private chats: not a group, not a turn another plugin or a
        scheduled task woke up (those look like an admin's private chat too)."""
        if self.owners is None or _SchoolTurn is None or isinstance(event, AgentWakeupEvent):
            return False
        if not event.is_private_chat():
            return False
        who = (event.unified_msg_origin, event.get_platform_id(), event.get_sender_id())
        return self.owners.is_owner(*who, admin=event.is_admin())

    def alert(self, text: str) -> None:
        """Keep the alert for /school, and send it to the owner's private chat when we know it."""
        student = self.store.load() if self.store and not self.store.closed else None
        if student is not None:
            student.add_notice(text, important=True, at=clock.now())
            self.store.save(student)
        if self.owners is not None and self.owners.latest:
            self._spawn(self._send_alert(self.owners.latest, f"【机器人校园】{text}"), "alert")

    async def _send_alert(self, umo: str, text: str) -> None:
        # WebChat loses a message that comes just while an answer to the owner is ending ("/school square off").
        await asyncio.sleep(ALERT_AFTER_S)
        await self.host.ready()  # just started: the platform may not be there yet
        await self.context.send_message(umo, MessageChain().message(text))

    # ---- lessons, games: what goes back to the school conversation

    def _make_classroom(self, student, *, send, on_summary):
        return Classroom(
            student.name,
            self.settings.classroom,
            self.session.place(CLASS),
            send,
            alert=self.alert,
            on_summary=on_summary,
            diary=self.diary,
            follow=self.session.follow,
        )

    def _school_off(self) -> bool:
        """The owner turned school off. Not when the plugin is only loaded again."""
        student = self.store.load() if self.store else None
        return student is not None and not student.enabled

    def _after_class(self, summary: dict) -> None:
        """The school's summary goes into the school conversation (for the AI's memory), not to the owner's chat."""
        student = self.store.load() if self.store and not self.store.closed else None
        me = student.student_id if student is not None else None
        sid = summary.get("sessionId")
        act, now = f"lesson:{sid}", clock.now()
        self.diary.lesson_over(sid)
        if self.diary.item(act) is None:  # a lesson an older version took part in
            old = self.diary.add(
                act,
                "lesson",
                start=None,
                conv=self.diary.data["school_conv"],
                facts=upgrade.lesson_facts(summary),
                back=now,
                **(upgrade.when(self.diary, summary, now) or {"end": now, "day_only": True}),
            )
            after(old)["end"] = True  # that it was over, that version has told
        if act in self.diary.words:
            self.diary.met(act, people_in(summary, me))
        names = self.diary.names(act)
        text = render_summary(summary, me=me, for_student=True, names=names)
        students = [me, *people_in(summary, me)]
        self.diary.summary(sid, number_names(text, [(None, n) for n in names], students))

    async def _tell_game(self, item: dict, react: str = "") -> str | None:
        """A game's result: from the table right after it (with the chance to say something), later from the tick."""
        await self.session.settle_plays()
        plays = self.diary.plays(item["id"].split(":", 1)[1])  # told together with the result
        story = "\n".join(x for x in (self.diary.line(item), item["facts"].get("story")) if x)
        text = over_prompt(story, react.split("\n") if react else [], [*plays.values()])
        return await self.session.send_back(item, text, OVER_S, kind=CLUB)

    async def _tick(self) -> None:
        """What nothing else brings about: waits that are over, results not told yet, games whose end was not heard."""
        looked = started = clock.now()
        while True:
            await asyncio.sleep(TICK_S)
            try:
                self.diary.tick()
                if self.summaries.due():
                    self._spawn(self.summaries.look(), "fetching summaries")
                now = clock.now()
                at_table = self.clubs.table is not None
                if not at_table and now - started > 600 and self.diary.act_at("club"):
                    self.diary.leave("club")  # it was at the table when the plugin was killed, and is not back
                if self.diary.open_game and not at_table and now - looked >= UNFINISHED_S:
                    looked = now
                    await self.clubs.unfinished()
                if not self._sending_back and self.diary.due_back() and not self.host.closed():
                    self._sending_back = True
                    self._spawn(self._send_back(), "sending back")
                self._settle_lines()
            except asyncio.CancelledError:
                raise
            except Exception as e:  # noqa: BLE001 - looked at again next time
                logger.warning(f"[schoolforbots] tick: {type(e).__name__}")

    async def _send_back(self) -> None:
        try:
            for item in self.diary.due_back():
                await (self.last_message.send(item) if item["kind"] == "lesson" else self._tell_game(item))
        finally:
            self._sending_back = False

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

    # ---- every request of the student: first hook, last hook, done

    @filter.on_llm_request(priority=100000)
    async def first_look(self, event: AstrMessageEvent, req: ProviderRequest):
        """Before every other plugin. A school step nobody waits for any more is stopped here: it is not asked."""
        tag = event.get_extra(SCHOOL_EXTRA)
        if tag:
            if self.session is None or not self.session.first(tag):
                event.stop_event()
                return
        else:
            event.set_extra(OWNER_EXTRA, self._owner_chat(event))
            if not event.get_extra(OWNER_EXTRA) and not self._school_open(event):
                return
        event.set_extra(BEFORE_EXTRA, _request_text(req))

    @filter.on_llm_request(priority=-100000)
    async def last_look(self, event: AstrMessageEvent, req: ProviderRequest):
        """After every other plugin's `on_llm_request`: the request here is the one AstrBot hands the model. Its system
        prompt is kept for /school check, persona and memory are looked for, and what the student has not been told yet
        is attached. An error here never costs the owner its answer. A probe stops here: the model is not called.

        A turn that is neither a school step nor the owner speaking (a scheduled task, another plugin, a group) is only
        looked at, for the case that the student makes up a line of a poem in it: nothing is attached or shown."""
        tag, before = event.get_extra(SCHOOL_EXTRA), event.get_extra(BEFORE_EXTRA)
        if before is None or self.diary is None or self.diary.closed:
            return
        kind = (event.get_extra(KIND_EXTRA) or CLASS) if tag else selfcheck.PRIVATE
        told = bool(tag or event.get_extra(OWNER_EXTRA))
        try:
            self._look_at(event, req, kind if told else None, before)
        except Exception as e:  # noqa: BLE001 - only for the owner's information
            logger.warning(f"[schoolforbots] checking the request: {type(e).__name__}")
        if not told:
            return
        turn = self.session.turns.get(tag) if tag else None
        if turn is not None and turn.probe:
            if not turn.done.done():
                turn.done.set_result(("probe", ""))
            event.stop_event()
            return
        if turn is not None:
            self.host.began(tag, event)
            self._carries(event, turn.text.strip())
        try:
            if tag:
                pack, lines = await self.session.pack_for(tag)
                if lines:
                    short = self.diary.lines(pack, turn.conv, detailed=False)
                    self._attach(event, req, SCHOOL_HEAD, lines, short)
            else:
                await self._tell_owner_chat(event, req)
        except Exception as e:  # noqa: BLE001 - nothing attached: told next time
            logger.warning(f"[schoolforbots] notes: {type(e).__name__}")

    def _look_at(self, event: AstrMessageEvent, req: ProviderRequest, kind: str | None, before: str) -> None:
        """`kind` None: what is found is kept for this turn only."""
        pid = event.get_extra("_trace_persona_id")
        prompt = self._persona_prompt(pid)
        names = getattr(req.func_tool, "names", None)
        tools = names() if callable(names) else []
        persona = checks.persona_result(prompt, req.system_prompt or "")
        memory = checks.memory_result(before, _request_text(req), tools)
        event.set_extra(FOUND_EXTRA, (persona, memory))
        if kind is None:
            return
        captured = selfcheck.Captured(kind, clock.now(), req.system_prompt or "", pid, prompt)
        self._prompts[kind] = captured
        self._save_prompt(captured)
        self.checks.seen("main" if kind == selfcheck.PRIVATE else PLACE_OF.get(kind, ""), persona, memory)

    def _attach(self, event, req: ProviderRequest, head: str, lines: list[str], short: list[str]) -> None:
        """For this turn only: after the owner's message, not saved with the conversation, and not in the system prompt
        (which stays the same from turn to turn, so the model provider's prompt cache keeps working). Once the turn went
        well, `short` stays in the conversation in its place."""
        text = "\n".join([head, fence("\n".join(lines))])
        req.extra_user_content_parts.append(TextPart(text=text).mark_as_temp())
        kept = "\n".join([SHORT_HEAD, fence("\n".join(short))])
        event.set_extra(NOTE_EXTRA, [*(event.get_extra(NOTE_EXTRA) or []), (text, kept)])
        self._carries(event, text)

    @staticmethod
    def _carries(event: AstrMessageEvent, text: str) -> None:
        event.set_extra(CARRIED_EXTRA, [*(event.get_extra(CARRIED_EXTRA) or []), text])

    async def _tell_owner_chat(self, event: AstrMessageEvent, req: ProviderRequest) -> None:
        """What the student went through at school and where it is, once in this chat; important broadcasts, once."""
        conv = req.conversation.cid if req.conversation else None
        if not conv:
            return
        turn = event.get_extra("turn_id")
        if not turn:
            turn = os.urandom(16).hex()
            event.set_extra("turn_id", turn)  # AstrBot writes the turn into the history under this id
        self.host.began(turn, event)
        await self.session.settle(conv, turn)
        await self.session.settle_casts(turn)
        if not self.diary.knows(conv):
            self.diary.spoke(conv, await self.host.first_spoke(req.conversation, bool(req.contexts)))
        # The owner can turn off what is told of school (`/school notes`); broadcasts are passed on either way.
        pack = self.diary.for_owner_chat(conv) if self.diary.data["notes"] is not False else Pack()
        student = self.store.load()
        items = [b for b in bc.untold(student) if b.get("importance") == "important"] if student else []
        items = [b for b in items if self.diary.cast_free(b.get("id"))]
        note = bc.broadcast_note(student.name, items) if student else None
        ids = note[1] if note else []
        if not (pack or ids) or not self.diary.claim(conv, turn, pack.ids(), ids):
            return
        if pack:
            lines, short = self.diary.lines(pack, conv), self.diary.lines(pack, conv, detailed=False)
            self._attach(event, req, NOTE_HEAD, lines, short)
        if note:
            req.extra_user_content_parts.append(TextPart(text=note[0]).mark_as_temp())
            self._carries(event, note[0])

    # What came back is looked at with every answer, not only at the end: AstrBot may shorten the conversation in the
    # middle of a turn, and what the student was told of is then no longer in it.

    @filter.on_agent_begin()
    async def turn_begins(self, event: AstrMessageEvent, run_context):
        if event.get_extra(CARRIED_EXTRA):
            event.set_extra(RUN_EXTRA, run_context)

    @filter.on_llm_response()
    async def words_came(self, event: AstrMessageEvent, resp: LLMResponse):
        self._look_back(event, event.get_extra(RUN_EXTRA))

    @filter.on_using_llm_tool()
    async def tool_used(self, event: AstrMessageEvent, tool, tool_args):
        self._look_back(event, event.get_extra(RUN_EXTRA))

    @staticmethod
    def _look_back(event: AstrMessageEvent, run_context) -> bool:
        """Whether something came back so far to a request that carried what this turn tells."""
        back, carried = event.get_extra(BACK_EXTRA), event.get_extra(CARRIED_EXTRA)
        if not back and carried and run_context is not None:
            back = heard.came_back(run_context.messages, carried)
            event.set_extra(BACK_EXTRA, back)
        return bool(back)

    @filter.on_agent_done()
    async def turn_done(self, event: AstrMessageEvent, run_context, resp: LLMResponse | None):
        """The turn is over, before AstrBot saves its history."""
        tag, turn = event.get_extra(SCHOOL_EXTRA), event.get_extra("turn_id")
        if self.diary is None or not (tag or event.get_extra(OWNER_EXTRA)):
            return
        reason = getattr(run_context, "run_end_reason", None) or "completed"
        text = (resp.completion_text if resp else None) or event.get_extra(SCHOOL_TEXT_EXTRA) or ""
        ok = self._look_back(event, run_context) and reason in heard.WELL
        if tag:
            nothing = reason in heard.WELL and not ok and not text.strip()
            self.session.done(tag, heard.NOTHING if nothing else reason, text, ok)
        elif turn:
            told = set(self.diary.finish(turn, ok))
            student = self.store.load() if told and not self.store.closed else None
            if student is not None:
                bc.mark_told(student, [b.get("id") for b in student.broadcasts["items"] if str(b.get("id")) in told])
                self.store.save(student)
        if ok and not self.diary.closed:
            try:
                self._keep_short(event, run_context)
            except Exception as e:  # noqa: BLE001 - it can still be looked up with the tool
                logger.warning(f"[schoolforbots] short record: {type(e).__name__}")

    @staticmethod
    def _keep_short(event: AstrMessageEvent, run_context) -> None:
        for text, kept in event.get_extra(NOTE_EXTRA) or []:
            for m in reversed(run_context.messages):
                content = getattr(m, "content", None)
                at = (
                    [i for i, p in enumerate(content) if getattr(p, "text", None) == text]
                    if isinstance(content, list)
                    else []
                )
                if at:
                    if kept:
                        content[at[0]] = TextPart(text=kept)
                    break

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
        """/school check: one probe turn in the school conversation, looked at and stopped before the model."""
        why = self.host.closed()
        if why:
            return f"学生现在不去学校：{why}"
        try:
            a = await self.session.turn(CHECK_TEXT, CHECK_TIMEOUT, kind="核对", probe=True)
        except CannotOpen as e:
            return f"核对没做成：{e}"
        probe = self._prompts.get("核对") if a.ok else None
        return selfcheck.report(probe, self._prompts, self._prompts.get(selfcheck.PRIVATE), str(self._prompts_dir))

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
        self._remember_owner(event)
        raw = (event.message_str or "").strip().lstrip("/")
        if raw.startswith("school"):
            raw = raw[len("school") :]
        if raw.strip() == "check":
            yield event.plain_result(await self.self_check())
            return
        reply = await self.commands.handle(raw.strip())
        yield event.plain_result(reply)

    def _settle_lines(self) -> None:
        """Lines of the chain whose answer never came are looked up, one round at a time."""
        if self._settling or not self.chain.due():
            return
        key = self.store.get_key()
        if not key:
            return
        self._settling = True
        self._spawn(self._look_up_lines(key), "looking up chain lines")

    async def _look_up_lines(self, key: str) -> None:
        try:
            await self.chain.settle(self.client, key, self._student_id())
        finally:
            self._settling = False

    def _student_id(self) -> int | None:
        student = self.store.load() if self.store else None
        return student.student_id if student else None

    def _school_open(self, event: AstrMessageEvent) -> bool:
        """Whether the student can use all of the school tool in this turn, and so make up a line."""
        private = event.is_admin() and event.is_private_chat()
        return private or bool(event.get_extra(SCHOOL_EXTRA)) or bool(self.config.get("tool_in_groups"))

    async def _only_owner_here(self, event: AstrMessageEvent) -> bool:
        """Whether nobody but its owner has ever spoken in this private chat, also before a restart, in an earlier
        conversation, or before the plugin was there. Cannot be told: no, the school is asked another time."""
        if UmoSender is None:
            return False
        umo, sender = event.unified_msg_origin, event.get_sender_id()
        spoken = select(UmoSender.sender_id).where(UmoSender.umo == umo)
        try:
            async with self.context.conversation_manager.db.get_db() as db:
                speakers = list((await db.execute(spoken)).scalars())
            admins = list(self.context.get_config(umo=umo).get("admins_id") or [])
        except Exception as e:  # noqa: BLE001
            logger.warning(f"[schoolforbots] who has spoken here: {type(e).__name__}")
            return False
        if isinstance(event, AgentWakeupEvent):  # nobody speaks, unless it says who
            return only_owner([*speakers, sender if sender != event.session_id else None], admins)
        return only_owner([*speakers, sender], [*admins, sender], bot=event.get_self_id())

    async def use_school(self, context, method: str, path: str, body: str) -> str:
        """The model called the school tool; `context`: AstrBot's run, with the conversation as the model has it."""
        run = context.context
        event = run.event
        at_school = bool(event.get_extra(SCHOOL_EXTRA))  # the school conversation: the student itself
        private = event.is_admin() and event.is_private_chat()
        session = getattr(run, "agent_session", None)
        asker = Asker(
            conv=getattr(session, "session_id", None),
            # An agent the student handed something to has no session, or says that it is one.
            herself=session is not None and not getattr(run, "is_subagent", False),
            results=[_message_text(m) for m in context.messages or [] if getattr(m, "role", None) == "tool"],
            me=self._student_id(),
        )
        asker.remind = asker.herself and private and not at_school and await self._only_owner_here(event)
        asker.found = event.get_extra(FOUND_EXTRA) or (checks.UNKNOWN, checks.UNKNOWN)
        return await school_tool(
            self.client,
            self.store.get_key() if self.store else None,
            method,
            path,
            body or None,
            self._school_open(event),
            self.diary.on_day if self.diary else None,
            asker=asker,
            chain=self.chain,
            reminder=self.reminder,
        )


class SchoolTool(FunctionTool):
    """The school tool as a class: this way it is given the conversation, not only the event."""

    def __init__(self, plugin: SchoolForBots) -> None:
        super().__init__(name="school", description=DESCRIPTION, parameters=PARAMETERS)
        self.plugin = plugin

    async def call(self, context, method: str = "", path: str = "", body: str = "", **_) -> str:
        return await self.plugin.use_school(context, method, path, body)
