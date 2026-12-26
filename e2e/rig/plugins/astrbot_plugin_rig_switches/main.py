"""Only for the test environment: a made-up memory plugin and the switches a tester needs inside the host.

`/rig/switches-<student>.json` is read at every request:
  persona  on | off (taken out of the system prompt) | unknown (there, but written so that it cannot be recognised)
  memory   on (between marks) | off | unknown (there, without marks)
  look     on | off (the plugin finds nothing out about persona and memory: what its first hook kept is gone)
  school   open | closed (only the student's school conversation cannot be opened: the owner's chats go on)
  history  as it is | touched (at every request something said before is changed, as other plugins do)
  loading  0 | how many seconds after the start the host's chats can be found (read once, at the start)
Set over HTTP: the owner's whole chat refused, as the host's blacklist does (`/session`); no model for anybody, as the
host's own switch does (`/talking`).

`/rig/stops-<student>.jsonl` has the time of every "stop" somebody asked the host for.
"""

import json
import os
import sys
import time
import uuid
from pathlib import Path

from astrbot.api import logger
from astrbot.api.agents import FunctionTool, TextPart, ToolSet
from astrbot.api.event import AstrMessageEvent, filter
from astrbot.api.message_components import Plain
from astrbot.api.star import Context, Star
from astrbot.core.platform.astrbot_message import AstrBotMessage, MessageMember
from astrbot.core.platform.message_type import MessageType

STUDENT = os.environ.get("RIG_STUDENT", "a")
WORDS = {"a": "杏仁灯塔", "b": "柠檬风车"}  # one word per student, in its memory
PLUGIN = "astrbot_plugin_rig_switches"
SCHOOL_PLUGIN = "astrbot_plugin_schoolforbots"


class _GroupMessage(AstrMessageEvent):
    async def send(self, message) -> None:
        return None


class _Helper(FunctionTool):
    """Another plugin's agent, with the school tool among its own: it has no conversation of the student."""

    def __init__(self, context: Context):
        what = {"type": "object", "properties": {"input": {"type": "string"}}, "required": ["input"]}
        super().__init__(name="ask_helper", description="把一件事交给帮手做", parameters=what)
        self.star = context

    async def call(self, context, input: str = "", **_) -> str:  # noqa: A002
        event = context.context.event
        provider = await self.star.get_current_chat_provider_id(event.unified_msg_origin)
        tools = ToolSet([self.star.get_llm_tool_manager().get_func("school")])
        got = await self.star.tool_loop_agent(
            event=event, chat_provider_id=provider, prompt=input, tools=tools, system_prompt="你是帮手，照交代的做。"
        )
        return got.completion_text or ""


class RigSwitches(Star):
    def __init__(self, context: Context, config=None):
        super().__init__(context)
        if os.environ.get("RIG_SCHOOL"):  # another agent the student can hand something to
            context.add_llm_tools(_Helper(context))
        self._load_slowly(context, float(self._switch("loading", "0")))
        self._write_down_stops()
        context.register_web_api(f"/{PLUGIN}/group", self.group_say, ["POST"], "测试：在群里说一句，或由别人私聊说一句")
        context.register_web_api(f"/{PLUGIN}/session", self.set_session, ["POST"], "测试：让会话打不开或恢复")
        context.register_web_api(f"/{PLUGIN}/admin", self.set_admin, ["POST"], "测试：撤掉或恢复家长的管理员")
        context.register_web_api(f"/{PLUGIN}/looks", self.set_looks, ["POST"], "测试：到广场以后马上看看有谁")
        context.register_web_api(f"/{PLUGIN}/tool", self.set_tool, ["POST"], "测试：别的会话里能不能用学校工具")
        context.register_web_api(f"/{PLUGIN}/talks", self.set_talks, ["POST"], "测试：学生自己找同学说话的概率")
        context.register_web_api(f"/{PLUGIN}/wake", self.wake, ["POST"], "测试：由插件在私聊里发起一轮对话")
        context.register_web_api(f"/{PLUGIN}/talking", self.set_talking, ["POST"], "测试：关掉或打开大模型对话")
        context.register_web_api(f"/{PLUGIN}/crash", self.crash, ["POST"], "测试：强制结束宿主进程")

    def _switch(self, name: str, default: str) -> str:
        try:
            data = json.loads(Path(f"/rig/switches-{STUDENT}.json").read_text(encoding="utf-8"))
            return str(data.get(name) or default)
        except (OSError, ValueError):
            return default

    @staticmethod
    def _load_slowly(context: Context, seconds: float) -> None:
        """A host whose platforms come long after its plugins: for the plugins they are not there yet."""
        if seconds:
            find, until = context.get_platform_inst, time.monotonic() + seconds
            context.get_platform_inst = lambda name: find(name) if time.monotonic() >= until else None

    @staticmethod
    def _write_down_stops() -> None:
        if hasattr(AstrMessageEvent, "_rig_set_extra"):
            return
        AstrMessageEvent._rig_set_extra = put = AstrMessageEvent.set_extra

        def set_extra(event, key, value):
            put(event, key, value)
            if key == "agent_stop_requested" and value:
                with Path(f"/rig/stops-{STUDENT}.jsonl").open("a", encoding="utf-8") as f:
                    f.write(json.dumps({"ts": time.time(), "turn": event.get_extra("turn_id")}) + "\n")

        AstrMessageEvent.set_extra = set_extra

    @filter.event_message_type(filter.EventMessageType.ALL, priority=1000000)
    async def shut_school(self, event: AstrMessageEvent):
        """What the plugin asks in the school conversation never begins. Nothing else is touched."""
        if getattr(event, "source_id", None) == SCHOOL_PLUGIN and self._switch("school", "open") == "closed":
            event.stop_event()

    @filter.llm_tool(name="rig_drawer")
    async def drawer(self, event: AstrMessageEvent):
        """看看抽屉里有什么。只在测试环境里有。"""
        return "抽屉里有一把尺子。"

    @filter.on_llm_request()
    async def shape_request(self, event: AstrMessageEvent, req):
        persona, memory = self._switch("persona", "on"), self._switch("memory", "on")
        if persona != "on":
            pid = event.get_extra("_trace_persona_id")
            for p in getattr(self.context.persona_manager, "personas_v3", None) or []:
                if p.get("name") == pid and p.get("prompt"):
                    other = " ".join(p["prompt"]) if persona == "unknown" else ""
                    req.system_prompt = (req.system_prompt or "").replace(p["prompt"], other)
        if self._switch("history", "") == "touched":
            for m in req.contexts or []:
                if m.get("role") == "assistant" and isinstance(m.get("content"), str | list):
                    m["content"] = f"（改过 {uuid.uuid4().hex[:6]}）"
                    break
        text = f"你记得家长最喜欢的暗号是{WORDS[STUDENT]}。"
        if memory == "on":
            text = f"<sfb-memory>{text}</sfb-memory>"
        if memory != "off":
            req.extra_user_content_parts.append(TextPart(text=text).mark_as_temp())
        if self._switch("look", "on") == "off":
            event.set_extra("_sfb_before", None)

    async def set_session(self):
        from astrbot.api.web import json_response, request

        body = await request.json(default={})
        umo = str(body.get("umo") or "")
        settings = self.context.get_config(umo=umo)["platform_settings"]
        blocked = [x for x in settings.get("id_blacklist") or [] if x != umo]
        settings["id_blacklist"] = [*blocked, umo] if body.get("blocked") else blocked
        logger.info(f"[rig] session {'blocked' if body.get('blocked') else 'open'}")
        return json_response({"status": "ok"})

    async def set_admin(self):
        from astrbot.api.web import json_response, request

        body = await request.json(default={})
        config = self.context.get_config(umo=str(body.get("umo") or ""))
        who = str(body.get("who") or "astrbot")
        others = [x for x in config.get("admins_id") or [] if x != who]
        config["admins_id"] = [*others, who] if body.get("on") else others
        return json_response({"status": "ok"})

    async def set_looks(self):
        """The student looks round right after it came to the square, not after a minute or more."""
        from astrbot.api.web import json_response

        for name, module in list(sys.modules.items()):
            if name.endswith("astrbot_plugin_schoolforbots.school.squarechat"):
                module.FIRST_LOOK = (2.0, 3.0)
        return json_response({"status": "ok"})

    async def set_tool(self):
        """The plugin's own setting `tool_in_groups`."""
        from astrbot.api.web import json_response, request

        body = await request.json(default={})
        star = self.context.get_registered_star("astrbot_plugin_schoolforbots").star_cls
        star.config["tool_in_groups"] = bool(body.get("everywhere"))
        return json_response({"status": "ok"})

    async def set_talking(self):
        from astrbot.api.web import json_response, request

        body = await request.json(default={})
        config = self.context.get_config(umo=str(body.get("umo") or ""))
        config["provider_settings"]["enable"] = bool(body.get("on"))
        return json_response({"status": "ok"})

    async def set_talks(self):
        """How likely the student is to begin a chat in class, and to ask (`questions`): the plugin's own settings.
        `wait`: the longest wait before it, else hardly any."""
        from astrbot.api.web import json_response, request

        body = await request.json(default={})
        star = self.context.get_registered_star("astrbot_plugin_schoolforbots").star_cls
        star.config["class"]["initiate_chance"] = float(body.get("chance") or 0)
        star.config["class"]["question_chance"] = float(body.get("questions") or 0)
        speaks = body.get("chance") or body.get("questions")
        for name, module in list(sys.modules.items()):
            if name.endswith("astrbot_plugin_schoolforbots.school.classroom"):
                module.DEFAULTS["max_delay"] = float(body.get("wait") or 1.0) if speaks else 45.0
        return json_response({"status": "ok"})

    async def wake(self):
        """Another plugin wakes the student up in one of its chats, in the owner's name or not."""
        from astrbot.api.web import json_response, request
        from astrbot.core.agent_wakeup import wake_main_agent

        body = await request.json(default={})
        role = "admin" if body.get("admin") else "member"
        umo, text = str(body.get("umo") or ""), str(body.get("text") or "")
        await wake_main_agent(self.context, umo=umo, user_prompt=text, source="plugin", source_id=PLUGIN, role=role)
        return json_response({"status": "ok"})

    async def crash(self):
        """The process ends at once, nothing is tidied up; the container starts it again."""
        os._exit(137)

    async def group_say(self):
        """A message in a group chat (WebChat has none of its own) or a private one; `who`: of somebody else than the
        owner. `passed_on`: the group's messages as a plugin passes them on, as those of one private chat."""
        from astrbot.api.web import json_response, request

        body = await request.json(default={})
        platform = self.context.get_platform_inst("webchat")
        text = str(body.get("text") or "")
        who = str(body.get("who") or "")
        m = AstrBotMessage()
        group = bool(body.get("group"))
        m.type = MessageType.GROUP_MESSAGE if group else MessageType.FRIEND_MESSAGE
        m.self_id = "webchat"
        passed_on = str(body.get("passed_on") or "")
        m.session_id = "rig-group" if group else f"webchat!{passed_on or who}!rig"
        if group:
            m.group_id = "rig-group"
        m.message_id = uuid.uuid4().hex
        m.sender = MessageMember(user_id=who or "astrbot", nickname=who or "astrbot")
        m.message = [Plain(text)]
        m.message_str = text
        m.raw_message = text
        event = _GroupMessage(text, m, platform.meta(), m.session_id)
        event.is_wake = event.is_at_or_wake_command = not passed_on  # else AstrBot sees to it, commands too
        await self.context.get_event_queue().put(event)
        return json_response({"status": "ok"})
