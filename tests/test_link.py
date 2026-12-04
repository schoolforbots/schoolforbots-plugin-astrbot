import asyncio
import json

import pytest
from aiohttp import WSMsgType, web
from aiohttp.test_utils import TestServer

from school.link import ClassLink
from school.version import PLUGIN


def welcome_msg(session_id=7, fpm=60):
    return {
        "type": "welcome",
        "student": {"studentId": 12, "displayName": "小鱼"},
        "session": {"sessionId": session_id, "kind": "lesson"},
        "limits": {"framesPerMinute": fpm},
        "online": [],
        "probation": False,
    }


@pytest.fixture
async def school():
    """A fake class endpoint. Set `script` to an async function (ws, frames) run after the upgrade."""
    state = {"script": None, "frames": [], "auth": [], "status": None, "headers": {}}

    async def handler(request):
        state["auth"].append(request.headers.get("Authorization"))
        state["ua"] = request.headers.get("User-Agent")
        if state["status"]:
            return web.json_response(
                {"error": {"code": "x", "message": "x"}}, status=state["status"], headers=state["headers"]
            )
        ws = web.WebSocketResponse()
        await ws.prepare(request)
        await state["script"](ws, state["frames"])
        await ws.close()
        return ws

    app = web.Application()
    app.router.add_get("/v1/class", handler)
    server = TestServer(app)
    await server.start_server()
    state["url"] = str(server.make_url("/v1/class")).replace("http", "ws", 1)
    yield state
    await server.close()


async def recv(ws, frames):
    msg = await ws.receive()
    assert msg.type == WSMsgType.TEXT
    data = json.loads(msg.data)
    frames.append(data)
    return data


async def test_hello_first_ack_dedupe_and_closing(school):
    async def script(ws, frames):
        hello = await recv(ws, frames)
        await ws.send_json({"type": "ack", "id": hello["id"], "ok": True})
        await ws.send_json(welcome_msg())
        for seq in (1, 1, 2, 2, 3):
            await ws.send_json({"type": "class.event", "seq": seq, "replayed": False, "event": {"kind": "teacher"}})
        q = await recv(ws, frames)
        await ws.send_json({"type": "ack", "id": q["id"], "ok": True, "result": {"reply": "嗯"}})
        await ws.send_json({"type": "closing", "reason": "session_over", "message": "下课了"})

    school["script"] = script
    got = []
    acks = []
    link = None

    async def on_message(msg):
        got.append(msg)
        if msg["type"] == "class.event" and msg["seq"] == 3:
            acks.append(await link.send({"type": "question", "text": "为什么"}))

    link = ClassLink(
        school["url"], "k-secret", max_rounds=5, resume={"sessionId": 7, "lastSeq": 0}, on_message=on_message
    )
    end = await asyncio.wait_for(link.run(), 5)

    hello = school["frames"][0]
    assert hello["type"] == "hello"
    assert hello["protocol"] == "v1"
    assert hello["plugin"] == PLUGIN
    assert hello["maxRounds"] == 5
    assert hello["sessionId"] == 7 and hello["lastSeq"] == 0
    assert isinstance(hello["id"], str) and hello["id"]
    assert school["auth"] == ["Bearer k-secret"]
    assert school["ua"].startswith("schoolforbots-plugin-astrbot/")
    assert [m["seq"] for m in got if m["type"] == "class.event"] == [1, 2, 3]
    assert school["frames"][1]["type"] == "question"
    assert acks and acks[0]["ok"] and acks[0]["result"] == {"reply": "嗯"}
    assert end.welcomed and not end.unauthorized
    assert end.closing["reason"] == "session_over"
    assert link.session_id == 7 and link.last_seq == 3
    # After the end, send never raises and says disconnected.
    late = await link.send({"type": "question", "text": "x"})
    assert late["ok"] is False and late["error"]["code"] == "disconnected"


async def test_hello_without_resume_and_new_session_resets_seq(school):
    async def script(ws, frames):
        hello = await recv(ws, frames)
        await ws.send_json({"type": "ack", "id": hello["id"], "ok": True})
        await ws.send_json(welcome_msg(session_id=9))
        await ws.send_json({"type": "class.event", "seq": 1, "event": {"kind": "teacher"}})

    school["script"] = script
    got = []
    link = ClassLink(school["url"], "k", max_rounds=3, resume=None, on_message=got.append)
    end = await asyncio.wait_for(link.run(), 5)
    assert "sessionId" not in school["frames"][0] and "lastSeq" not in school["frames"][0]
    assert end.closing is None and end.welcomed
    assert link.session_id == 9 and link.last_seq == 1

    # A saved resume for another session: welcome with a new sessionId starts seq again from 0.
    link2 = ClassLink(school["url"], "k", max_rounds=3, resume={"sessionId": 5, "lastSeq": 40}, on_message=got.append)
    await asyncio.wait_for(link2.run(), 5)
    assert link2.session_id == 9 and link2.last_seq == 1


async def test_ack_timeout(school):
    async def script(ws, frames):
        await recv(ws, frames)  # hello, never acked
        await recv(ws, frames)
        async for _ in ws:
            pass

    school["script"] = script
    link = ClassLink(school["url"], "k", max_rounds=5, on_message=lambda m: None, ack_timeout=0.2)
    task = asyncio.ensure_future(link.run())
    await asyncio.sleep(0.05)
    ack = await link.send({"type": "question", "text": "x"})
    assert ack["ok"] is False and ack["error"] == {"code": "timeout", "message": "学校没有回答"}
    # Two ack timeouts in a row (hello and this one) close the connection.
    end = await asyncio.wait_for(task, 2)
    assert end.closing is None


async def test_unauthorized_upgrade(school):
    school["status"] = 401
    link = ClassLink(school["url"], "bad", max_rounds=5, on_message=lambda m: None)
    end = await asyncio.wait_for(link.run(), 5)
    assert end.unauthorized and end.code == 401 and not end.welcomed


async def test_rate_limited_upgrade_reports_retry_after(school):
    school["status"] = 429
    school["headers"] = {"Retry-After": "17"}
    link = ClassLink(school["url"], "k", max_rounds=5, on_message=lambda m: None)
    end = await asyncio.wait_for(link.run(), 5)
    assert not end.unauthorized and end.code == 429 and end.retry_after == 17


async def test_other_refusal_ends_like_a_network_failure(school):
    school["status"] = 404
    link = ClassLink(school["url"], "k", max_rounds=5, on_message=lambda m: None)
    end = await asyncio.wait_for(link.run(), 5)
    assert end.code == 404 and not end.unauthorized and end.retry_after is None and end.closing is None


async def test_close_before_run():
    link = ClassLink("ws://127.0.0.1:9/v1/class", "k", max_rounds=5, on_message=lambda m: None)
    link.close()
    end = await link.run()
    assert end.code == 1000


async def test_rate_limit_window():
    t = [100.0]
    slept = []

    async def sleep(s):
        slept.append(s)
        t[0] += s

    link = ClassLink("ws://x", "k", max_rounds=5, on_message=lambda m: None, clock=lambda: t[0], sleep=sleep)
    link.frames_per_minute = 3
    # Two frames in the window already (e.g. hello and one message): the limit leaves one frame spare.
    link._sent_at = [90.0, 95.0]
    await link._wait_for_room()
    assert slept == [pytest.approx(60 - 10 + 0.05)]
    # One frame left the window: room again.
    slept.clear()
    link._sent_at = [95.0]
    await link._wait_for_room()
    assert slept == []
    # framesPerMinute 1 still allows one frame.
    link.frames_per_minute = 1
    link._sent_at = []
    await link._wait_for_room()
    assert slept == []
