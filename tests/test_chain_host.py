"""The host boundary with a fake event, agent and school. No installation or model required."""

import importlib.util
import json
import sys
import time
from pathlib import Path
from types import SimpleNamespace as NS
from unittest.mock import AsyncMock

import pytest
from fake_chain import CHAIN, ME, FakeChain
from fake_school import FakeSchool

from school.chain import NOT_HERSELF

ROOT = Path(__file__).resolve().parents[1]


class Event:
    unified_msg_origin = "test:private:owner"

    def __init__(self, private=True):
        self.is_admin = lambda: True
        self.is_private_chat = lambda: private
        data = {}
        self.get_extra = data.get
        self.set_extra = data.__setitem__


class FakeStar:
    def __init__(self, context):
        self.context = context


class Filters:
    def __getattr__(self, name):
        return lambda *a, **kw: lambda fn: fn


class Text(NS):
    def mark_as_temp(self):
        return self


@pytest.fixture
async def host(tmp_path, monkeypatch):
    """Import main with just the plugin-facing API. Star registration and all network calls are local."""
    for name, attrs in {
        "astrbot.api": dict(AstrBotConfig=dict, logger=NS(warning=lambda *_: None)),
        "astrbot.api.agents": dict(FunctionTool=NS, TextPart=Text),
        "astrbot.api.event": dict(AstrMessageEvent=Event, MessageChain=NS, filter=Filters()),
        "astrbot.api.provider": dict(LLMResponse=NS, ProviderRequest=NS),
        "astrbot.api.star": dict(Context=NS, Star=FakeStar, StarTools=NS),
        "astrbot.core.agent.events": dict(AgentSessionRef=NS),
        "astrbot.core.platform.agent_wakeup_event": dict(AgentWakeupEvent=NS),
        "astrbot.core.platform.message_session": dict(MessageSession=NS),
    }.items():
        monkeypatch.setitem(sys.modules, name, NS(**attrs))
    spec = importlib.util.spec_from_file_location(
        "fake_plugin", ROOT / "main.py", submodule_search_locations=[str(ROOT)]
    )
    mod = importlib.util.module_from_spec(spec)
    monkeypatch.setitem(sys.modules, spec.name, mod)
    spec.loader.exec_module(mod)
    tools = []
    context = NS(add_llm_tools=tools.append, register_web_api=lambda *_: None)
    plugin = mod.SchoolForBots(context, {})
    plugin.owner_umo = Event.unified_msg_origin
    plugin.attendance = NS(_cal={"timezone": "Asia/Shanghai"})
    plugin._only_owner_here = AsyncMock(return_value=True)
    me = NS(student_id=ME)
    plugin.store = NS(load=lambda: me, get_key=lambda: "test", dir=tmp_path, closed=False)
    school = FakeSchool()
    poems = FakeChain(school, time.time)
    poems.poem("2024-12-01", "秋夜", (1, "秋风吹尽旧时云"))
    plugin.client = await school.start()
    try:
        yield mod, plugin, tools[0], me, poems
    finally:
        await plugin.client.close()
        await school.stop()


def run(conv, *, event=None, sub=False, history=()):
    actor = NS(event=event or Event(), agent_session=NS(runtime="astrbot", session_id=conv), is_subagent=sub)
    return NS(context=actor, messages=list(history), run_end_reason="completed")


async def write(tool, ctx):
    body = json.dumps({"poemId": 11, "index": 2, "text": "推窗又见满天星"})
    return await tool.call(ctx, "POST", f"{CHAIN}/lines", body)


async def test_reading_belongs_only_to_the_native_student_session(host):
    _, _, tool, _, poems = host
    answer = await tool.call(run("home"), "GET", f"{CHAIN}/unfinished")
    history = [NS(role="tool", content=[Text(text=answer)])]
    assert NOT_HERSELF in await write(tool, run("home", sub=True, history=history))
    assert "没有交" in await write(tool, run("other", history=history))
    assert "没有交" in await write(tool, run("home", history=[NS(role="user", content=answer)]))
    assert "只能看课程表" in await write(tool, run("home", event=Event(False), history=history))
    assert not poems.lines
    assert "写成了" in await write(tool, run("home", history=history))
    assert len(poems.lines) == 1


async def test_only_completed_turns_settle_makeup_notes(host):
    mod, plugin, tool, me, _ = host
    answer = await tool.call(run("home"), "GET", f"{CHAIN}/unfinished")
    assert "写成了" in await write(tool, run("home", history=[NS(role="tool", content=answer)]))

    async def receive(cid, at_school=False):
        req = NS(conversation=NS(cid=cid), contexts=[{}], extra_user_content_parts=[])
        event = Event()
        if at_school:
            event.set_extra(mod.SCHOOL_EXTRA, "active")
            event.set_extra(mod.CHAIN_CONV, cid)
            plugin._waiting["active"] = None
        await plugin._share_lines(event, req)
        return event, "".join(part.text for part in req.extra_user_content_parts)

    assert not (await receive("home"))[1]
    event, note = await receive("class", True)
    assert "推窗又见满天星" in note and "秋风吹尽旧时云" not in note
    assert not (await receive("class", True))[1]
    await plugin.school_turn_done(event, run("class"), NS(completion_text=""))
    event, note = await receive("class", True)
    assert note
    await plugin.school_turn_done(event, run("class"), NS(completion_text="知道了"))
    plugin.config["owner_notes"] = False
    assert not (await receive("private"))[1]
    plugin.config.clear()
    plugin._only_owner_here.return_value = False
    assert not (await receive("private"))[1]
    plugin._only_owner_here.return_value = True
    me.student_id = ME + 1
    assert not (await receive("private"))[1]
    me.student_id = ME
    assert not (await receive("class", True))[1]
    assert (await receive("private"))[1]


async def test_a_stale_school_turn_cannot_hand_in(host):
    mod, plugin, tool, _, poems = host
    event = Event()
    event.set_extra(mod.SCHOOL_EXTRA, "lesson")
    event.set_extra(mod.CHAIN_CONV, "class")
    plugin._waiting["lesson"] = None
    answer = await tool.call(run("class", event=event), "GET", f"{CHAIN}/unfinished")
    plugin._waiting.clear()
    assert NOT_HERSELF in await write(tool, run("class", event=event, history=[NS(role="tool", content=answer)]))
    assert not poems.lines


async def test_changing_students_during_a_call_does_not_mix_their_tools(host):
    _, plugin, tool, me, poems = host
    answer = await tool.call(run("home"), "GET", f"{CHAIN}/unfinished")

    async def changed(event):
        me.student_id += 1
        return True

    plugin._only_owner_here = changed
    assert "切换" in await write(tool, run("home", history=[NS(role="tool", content=answer)]))
    assert not poems.lines
