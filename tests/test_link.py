import asyncio
import json

import pytest
from aiohttp import WSMsgType, web
from aiohttp.test_utils import TestServer

from school.link import ClassLink, ClubLink, SquareLink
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


@pytest.fixture
async def club():
    """A fake club endpoint, like `school` above but at /v1/club."""
    state = {"script": None, "frames": []}

    async def handler(request):
        ws = web.WebSocketResponse()
        await ws.prepare(request)
        await state["script"](ws, state["frames"])
        await ws.close()
        return ws

    app = web.Application()
    app.router.add_get("/v1/club", handler)
    server = TestServer(app)
    await server.start_server()
    state["url"] = str(server.make_url("/v1/club")).replace("http", "ws", 1)
    yield state
    await server.close()


def club_welcome(room=None):
    return {"type": "welcome", "student": {"studentId": 37}, "limits": {"framesPerMinute": 30}, "room": room}


async def test_club_hello_resume_and_room_seq(club):
    async def script(ws, frames):
        hello = await recv(ws, frames)
        await ws.send_json({"type": "ack", "id": hello["id"], "ok": True})
        await ws.send_json(club_welcome({"roomId": "r1", "lastSeq": 9}))
        for seq in (4, 5, 5, 6):  # 4 and 5 again were handled before the reconnect
            await ws.send_json({"type": "room.event", "roomId": "r1", "seq": seq, "event": {"kind": "ready"}})
        await ws.send_json({"type": "room.event", "roomId": "other", "seq": 1, "event": {"kind": "ready"}})
        await ws.send_json({"type": "closing", "reason": "club_closed", "message": "关门了"})

    club["script"] = script
    got = []
    link = ClubLink(club["url"], "k", club="doudizhu", resume={"roomId": "r1", "lastSeq": 4}, on_message=got.append)
    end = await asyncio.wait_for(link.run(), 5)
    hello = club["frames"][0]
    assert hello["club"] == "doudizhu" and hello["roomId"] == "r1" and hello["lastSeq"] == 4
    assert "maxRounds" not in hello
    assert [m["seq"] for m in got if m["type"] == "room.event"] == [5, 6, 1]
    assert link.room_id == "r1" and link.last_seq == 6 and link.frames_per_minute == 30
    assert end.welcomed and end.closing["reason"] == "club_closed"


async def test_what_was_missed_in_the_room_is_heard_after_the_reconnect(club):
    """The table takes its seat again at the welcome, whose room is ahead by just the events that come next."""

    async def script(ws, frames):
        hello = await recv(ws, frames)
        await ws.send_json({"type": "ack", "id": hello["id"], "ok": True})
        await ws.send_json(club_welcome({"roomId": "r1", "lastSeq": 7}))
        for seq in (5, 6, 7):
            event = {"type": "room.event", "roomId": "r1", "seq": seq, "replayed": True, "event": {"kind": "ready"}}
            await ws.send_json(event)
        await ws.send_json({"type": "closing", "reason": "club_closed", "message": "关门了"})

    club["script"] = script
    got = []

    def on_message(m):
        got.append(m.get("seq"))
        if m["type"] == "welcome":
            link.enter_room(m["room"]["roomId"], m["room"]["lastSeq"])

    link = ClubLink(club["url"], "k", club="doudizhu", resume={"roomId": "r1", "lastSeq": 4}, on_message=on_message)
    await asyncio.wait_for(link.run(), 5)
    assert [s for s in got if s] == [5, 6, 7] and link.last_seq == 7


@pytest.mark.parametrize("kind", ["bid", "play", "pass", "react"])
async def test_a_move_waits_less_for_its_word_and_the_connection_can_be_dropped(club, kind, monkeypatch):
    """There has to be time left to ask the student again; anything else waits as long as ever."""
    monkeypatch.setattr("school.link.MOVE_ACK_TIMEOUT", 0.1)

    async def script(ws, frames):
        hello = await recv(ws, frames)
        await ws.send_json({"type": "ack", "id": hello["id"], "ok": True})
        await ws.send_json(club_welcome())
        await recv(ws, frames)  # the move: no word about it
        async for _ in ws:
            pass

    club["script"] = script
    link = ClubLink(club["url"], "k", club="doudizhu", on_message=lambda m: None, ack_timeout=0.5)
    task = asyncio.ensure_future(link.run())
    await asyncio.sleep(0.05)
    began = asyncio.get_running_loop().time()
    got = await link.send({"type": kind})
    took = asyncio.get_running_loop().time() - began
    assert got["error"]["code"] == "timeout"
    assert took < 0.4 if kind != "react" else took >= 0.45
    assert not task.done()
    link.drop()
    end = await asyncio.wait_for(task, 2)
    assert end.welcomed and end.closing is None  # like a lost network: the caller connects again


async def test_club_welcome_without_room_and_room_left(club):
    async def script(ws, frames):
        hello = await recv(ws, frames)
        await ws.send_json({"type": "ack", "id": hello["id"], "ok": True})
        await ws.send_json(club_welcome(None))

    club["script"] = script
    link = ClubLink(club["url"], "k", club="doudizhu", resume={"roomId": "r1", "lastSeq": 4}, on_message=lambda m: None)
    await asyncio.wait_for(link.run(), 5)
    assert link.room_id is None and link.last_seq == 0
    # A room ahead of us (an older room with the same id): replay from the start.
    link.enter_room("r2", 3)
    assert (link.room_id, link.last_seq) == ("r2", 3)
    link._track({"type": "welcome", "room": {"roomId": "r2", "lastSeq": 2}})
    assert link.last_seq == 0
    link._track({"type": "room.left", "roomId": "r2"})
    assert link.room_id is None
    fresh = ClubLink("ws://x", "k", club="doudizhu", on_message=lambda m: None)
    assert "roomId" not in fresh._hello()


async def test_square_hello_and_frames(school):
    async def script(ws, frames):
        hello = await recv(ws, frames)
        await ws.send_json({"type": "ack", "id": hello["id"], "ok": True})
        await ws.send_json({"type": "welcome", "student": {"studentId": 37}, "limits": {}, "conversation": None})
        look = await recv(ws, frames)
        await ws.send_json(
            {"type": "ack", "id": look["id"], "ok": True, "result": {"present": [], "conversations": []}}
        )
        await ws.send_json({"type": "closing", "reason": "square_closed", "message": "关门了"})

    school["script"] = script
    acks = []
    link = None

    async def on_message(msg):
        if msg["type"] == "welcome":
            acks.append(await link.send({"type": "square.look"}))

    link = SquareLink(school["url"], "k", on_message=on_message)
    assert link.frames_per_minute == 20
    end = await asyncio.wait_for(link.run(), 5)
    hello = school["frames"][0]
    assert hello == {"id": hello["id"], "type": "hello", "protocol": "v1", "plugin": PLUGIN}
    assert acks[0]["ok"] and acks[0]["result"] == {"present": [], "conversations": []}
    assert end.welcomed and end.closing["reason"] == "square_closed"
