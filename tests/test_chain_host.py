"""The host boundary with a fake event, agent and school. No installation or model required."""

import asyncio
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
    plugin.alerts = []
    plugin.alert = plugin.alerts.append
    plugin.attendance = NS(_cal={"timezone": "Asia/Shanghai"})
    plugin._only_owner_here = AsyncMock(return_value=True)
    me = NS(student_id=ME)
    plugin.store = NS(load=lambda: me, get_key=lambda: "test", dir=tmp_path, closed=False)
    school = FakeSchool()
    poems = FakeChain(school, time.time)
    poems.poem("2024-12-01", "秋夜", (1, "秋风吹尽旧时云"))
    fake = await school.start()
    plugin.client = mod.SchoolClient(fake.base)
    try:
        yield mod, plugin, tools[0], me, poems
    finally:
        await plugin.client.close()
        await fake.close()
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
    blank = run("class", history=[NS(role="user", content=note), NS(role="assistant", content="")])
    await plugin.school_turn_done(event, blank, NS(completion_text=""))
    event, note = await receive("class", True)
    assert note
    history = [NS(role="user", content=note), NS(role="assistant", content="知道了")]
    await plugin.school_turn_done(event, run("class", history=history), NS(completion_text="知道了"))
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


@pytest.mark.parametrize(
    "case",
    [
        "completed",
        "reply-only",
        "tool",
        "rebased",
        "failed",
        "cancelled",
        "empty",
        "unrelated",
        "wrong-turn",
        "missing",
        "unavailable",
    ],
)
async def test_recover_a_finished_turn_when_the_callback_was_lost(host, case):
    mod, plugin, tool, _, _ = host
    answer = await tool.call(run("home"), "GET", f"{CHAIN}/unfinished")
    assert "写成了" in await write(tool, run("home", history=[NS(role="tool", content=answer)]))
    event = Event()
    event.set_extra("turn_id", "original")
    req = NS(conversation=NS(cid="other"), extra_user_content_parts=[])
    await plugin._share_lines(event, req)
    (note,) = req.extra_user_content_parts
    plugin._chain_student = None
    history = [
        NS(
            type="message.appended",
            seq=1,
            payload={"turn_id": "original", "message": {"role": "user", "content": note.text}},
        ),
        NS(
            type="message.appended",
            seq=2,
            payload={"turn_id": "original", "message": {"role": "assistant", "content": "好"}},
        ),
        NS(type="turn.finished", seq=3, payload={"turn_id": "original", "status": "completed"}),
    ]
    if case == "reply-only":
        history.pop()
    elif case == "tool":
        history[1].payload["message"].update(content="", tool_calls=[{"id": "tool"}])
    elif case == "rebased":
        history[0].type = "context.rebased"
        history[0].payload["messages"] = [{"message": history[0].payload.pop("message")}]
    elif case in ("failed", "cancelled"):
        history[-1].payload["status"] = case
    elif case == "empty":
        history[1].payload["message"]["content"] = [{"type": "think", "think": "ignored"}]
    elif case == "unrelated":
        history[0].payload["message"]["content"] = "unrelated note"
    elif case == "wrong-turn":
        history[1].payload["turn_id"] = "another"
    elif case == "missing":
        history.clear()
    if case in ("empty", "unrelated", "wrong-turn"):
        # A full journal, including the original start, proves nothing was delivered.
        history.insert(0, NS(type="turn.started", event_id="original", seq=0, payload={}))
    pages = [list(reversed(history)), []] if history else [[]]
    if case == "unavailable":
        pages.insert(0, OSError("busy"))
    events = AsyncMock(side_effect=pages)
    plugin.context.conversation_manager = NS(db=NS(conversation_store=NS(events=events)))
    req.extra_user_content_parts.clear()
    if case == "unavailable":
        await plugin._share_lines(Event(), req)
        assert not req.extra_user_content_parts and "original" in plugin._record.claims
    await plugin._share_lines(Event(), req)
    assert events.await_args.args == ("other",)
    if case == "missing":
        assert not req.extra_user_content_parts and "original" in plugin._record.claims
        assert not plugin._record.data["items"][0]["told"]
        return
    assert "original" not in plugin._record.claims
    heard = case in ("completed", "reply-only", "tool", "rebased", "unavailable")
    assert len(req.extra_user_content_parts) == (0 if heard else 1)
    assert plugin._record.data["items"][0]["told"] == (["other"] if heard else [])


@pytest.mark.parametrize("problem", ["persona", "memory", "neither", "no-marks", "tool", "no-hook"])
async def test_diagnostics_only_reach_the_parent_on_confirmation(host, problem):
    mod, plugin, tool, _, poems = host
    plugin.context.persona_manager = NS(personas_v3=[{"name": "p", "prompt": "test-persona"}])
    answer = await tool.call(run("home"), "GET", f"{CHAIN}/unfinished")
    event = Event()
    event.set_extra("_trace_persona_id", "p")
    req = NS(
        prompt="fictional",
        system_prompt="test-persona",
        contexts=[{"content": "<sfb-memory>old"}],
        conversation=NS(cid="home"),
        extra_user_content_parts=[],
        func_tool=NS(names=lambda: []),
    )
    if problem != "no-hook":
        await plugin.before_chain_request(event, req)
    if problem == "persona":
        req.system_prompt = "not-selected"
    if problem == "tool":
        req.func_tool.names = lambda: ["memory_search"]
    elif problem == "no-marks":
        req.extra_user_content_parts.append(Text(text="other context"))
    elif problem != "memory":
        req.extra_user_content_parts.append(Text(text="<RAG-Faiss-Memory>new"))
    await plugin.capture_prompt(event, req)
    assert not plugin.alerts
    ctx = run("home", event=event, history=[NS(role="tool", content=answer)])
    reply = await write(tool, ctx)
    assert len(poems.lines) == 1 and "写成了" in reply and "人格" not in reply and "记忆" not in reply
    if problem == "neither":
        assert not plugin.alerts
    else:
        (alert,) = plugin.alerts
        assert "可能" in alert and "照常" in alert
        assert "test-persona" not in alert and "秋风" not in alert
        if problem == "persona":
            assert "人格没有核对到" in alert and "记忆查不出" not in alert
        elif problem == "memory":
            assert "记忆没有核对到" in alert and "人格没有核对到" not in alert
        else:
            assert "记忆查不出" in alert
    assert not any(x in json.dumps(plugin._record.data) for x in ("fictional", "test-persona", "sfb-memory"))


async def test_account_changes_while_reading_host_history(host):
    mod, plugin, tool, me, _ = host
    answer = await tool.call(run("home"), "GET", f"{CHAIN}/unfinished")
    await write(tool, run("home", history=[NS(role="tool", content=answer)]))
    assert plugin._record.claim("other", "pending")
    plugin._chain_student = None

    async def switched(*args, **kwargs):
        me.student_id += 1
        return []

    plugin.context.conversation_manager = NS(db=NS(conversation_store=NS(events=switched)))
    req = NS(conversation=NS(cid="other"), extra_user_content_parts=[])
    await plugin._share_lines(Event(), req)
    assert not req.extra_user_content_parts


async def test_concurrent_claims_and_aborted_note(host):
    mod, plugin, tool, _, _ = host
    answer = await tool.call(run("home"), "GET", f"{CHAIN}/unfinished")
    await write(tool, run("home", history=[NS(role="tool", content=answer)]))

    async def receive():
        event = Event()
        req = NS(conversation=NS(cid="other"), extra_user_content_parts=[])
        await plugin._share_lines(event, req)
        return event, req.extra_user_content_parts

    pairs = await asyncio.gather(receive(), receive())
    ((event, parts),) = [pair for pair in pairs if pair[1]]
    assert event.get_extra("turn_id") in plugin._record.claims
    history = [NS(role="user", content=parts[0].text), NS(role="assistant", content="好")]
    ctx = run("other", history=history)
    ctx.run_end_reason = "cancelled"
    await plugin.school_turn_done(event, ctx, NS(completion_text="好"))
    assert not plugin._record.claims and (await receive())[1]


async def test_changed_student_before_the_post_does_not_submit_or_notify(host):
    _, plugin, tool, me, poems = host
    answer = await tool.call(run("home"), "GET", f"{CHAIN}/unfinished")
    real = plugin.client.request

    async def switch(method, path, **kw):
        data = await real(method, path, **kw)
        if path == CHAIN:
            me.student_id += 1
        return data

    plugin.client.request = switch
    assert NOT_HERSELF in await write(tool, run("home", history=[NS(role="tool", content=answer)]))
    assert not poems.lines and not plugin.alerts


async def test_switch_after_post_never_alerts_the_new_family(host):
    _, plugin, tool, me, poems = host
    answer = await tool.call(run("home"), "GET", f"{CHAIN}/unfinished")
    poems.before = lambda _: setattr(me, "student_id", ME + 1)
    await write(tool, run("home", history=[NS(role="tool", content=answer)]))
    assert not plugin.alerts
    plugin._chain_for(ME + 1).report_checks()
    assert not plugin.alerts and not plugin._record.data["items"]
    me.student_id = ME
    plugin._chain_for(ME).report_checks()
    assert len(plugin.alerts) == 1 and len(poems.lines) == 1


async def test_successful_callback_with_failed_disk_write_is_reconciled(host, monkeypatch):
    mod, plugin, tool, _, _ = host
    answer = await tool.call(run("home"), "GET", f"{CHAIN}/unfinished")
    await write(tool, run("home", history=[NS(role="tool", content=answer)]))
    req = NS(conversation=NS(cid="other"), extra_user_content_parts=[])
    event = Event()
    await plugin._share_lines(event, req)
    (note,) = req.extra_user_content_parts
    turn = event.get_extra("turn_id")
    messages = [
        {"role": "user", "content": [{"type": "text", "text": note.text}]},
        {"role": "assistant", "content": "知道了"},
    ]
    with monkeypatch.context() as m:
        m.setattr(plugin._record, "save", lambda: False)
        await plugin.school_turn_done(event, run("other", history=messages), NS(completion_text="知道了"))
    plugin._chain_student = None
    pages = [
        [NS(type="turn.finished", seq=4, payload={"turn_id": turn, "status": "completed"})],
        [
            NS(type="message.appended", seq=3, payload={"turn_id": turn, "message": messages[1]}),
            NS(type="message.appended", seq=2, payload={"turn_id": turn, "message": messages[0]}),
            NS(type="turn.started", seq=1, event_id=turn, payload={}),
        ],
    ]
    events = AsyncMock(side_effect=pages)
    plugin.context.conversation_manager = NS(db=NS(conversation_store=NS(events=events)))
    req.extra_user_content_parts.clear()
    await plugin._share_lines(Event(), req)
    assert not req.extra_user_content_parts and not plugin._record.claims
    assert events.await_count == 2 and events.await_args.kwargs["before_seq"] == 4
    assert plugin._record.data["items"][0]["told"] == ["other"]


@pytest.mark.parametrize(
    "gap", ["empty", "tail", "wrong-start", "hole", "unfinished", "unknown-status", "reclaimed", "payload-gap"]
)
@pytest.mark.parametrize("outcome", ["completed", "failed"])
async def test_uncertain_delivery_survives_restart_until_evidence_returns(host, gap, outcome):
    _, plugin, tool, _, poems = host
    answer = await tool.call(run("home"), "GET", f"{CHAIN}/unfinished")
    await write(tool, run("home", history=[NS(role="tool", content=answer)]))
    req = NS(conversation=NS(cid="other"), extra_user_content_parts=[])
    first = Event()
    await plugin._share_lines(first, req)
    turn = first.get_extra("turn_id")
    (note,) = req.extra_user_content_parts
    start = NS(type="turn.started", seq=1, event_id=turn, payload={})
    ask = NS(
        type="message.appended", seq=2, payload={"turn_id": turn, "message": {"role": "user", "content": note.text}}
    )
    reply = NS(
        type="message.appended", seq=3, payload={"turn_id": turn, "message": {"role": "assistant", "content": "收到"}}
    )
    end = NS(type="turn.finished", seq=4, payload={"turn_id": turn, "status": "completed"})
    incomplete = {
        "empty": [],
        "tail": [end, reply],
        "wrong-start": [end, reply, NS(type="turn.started", seq=2, event_id="other", payload={})],
        "hole": [end, ask, start],
        "unfinished": [ask, start],
        "unknown-status": [NS(type="turn.finished", seq=2, payload={"turn_id": turn, "status": "unknown"}), start],
        "reclaimed": [end, NS(type="message.appended", seq=3, payload=None), ask, start],
        "payload-gap": [end, NS(type="message.appended", seq=3, payload={"turn_id": turn}), ask, start],
    }[gap]
    for _ in range(2):
        plugin._chain_student = None
        req.extra_user_content_parts.clear()
        events = AsyncMock(side_effect=[incomplete, []])
        plugin.context.conversation_manager = NS(db=NS(conversation_store=NS(events=events)))
        await plugin._share_lines(Event(), req)
        assert not req.extra_user_content_parts
        assert turn in plugin._record.claims and not plugin._record.data["items"][0]["told"]
    end.payload["status"] = outcome
    plugin._chain_student = None
    plugin.context.conversation_manager.db.conversation_store.events = AsyncMock(
        side_effect=[[end, reply], [ask, start]]
    )
    retry = Event()
    await plugin._share_lines(retry, req)
    assert turn not in plugin._record.claims
    assert bool(plugin._record.data["items"][0]["told"]) == (outcome == "completed")
    assert len(req.extra_user_content_parts) == (outcome == "failed")
    await plugin._share_lines(Event(), req)
    assert len(req.extra_user_content_parts) == (outcome == "failed")
    assert len(poems.lines) == 1


@pytest.mark.parametrize("reply", ["好", ""])
async def test_callback_without_the_original_request_defers_to_history(host, reply):
    _, plugin, tool, _, _ = host
    answer = await tool.call(run("home"), "GET", f"{CHAIN}/unfinished")
    await write(tool, run("home", history=[NS(role="tool", content=answer)]))
    req = NS(conversation=NS(cid="other"), extra_user_content_parts=[])
    event = Event()
    await plugin._share_lines(event, req)
    turn = event.get_extra("turn_id")
    await plugin.school_turn_done(
        event, run("other", history=[NS(role="assistant", content=reply)]), NS(completion_text=reply)
    )
    assert turn in plugin._record.claims and not plugin._record.data["items"][0]["told"]
    plugin.context.conversation_manager = NS(db=NS(conversation_store=NS(events=AsyncMock(return_value=[]))))
    req.extra_user_content_parts.clear()
    await plugin._share_lines(Event(), req)
    assert not req.extra_user_content_parts and turn in plugin._record.claims
