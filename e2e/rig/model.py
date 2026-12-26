"""The model of the two-instance test environment: OpenAI compatible, canned answers by scene, and every way of going
wrong on demand (`POST /_ctl`). Each instance has its own key, which is how the student of a request is known.

It keeps the requests as they came (`GET /_requests`) for the record written by `export.py`; they stay inside the test
environment.
"""

from __future__ import annotations

import asyncio
import json
import re
import sys
import time
import uuid

from aiohttp import web

sys.path.insert(0, "/e2e/fake_llm")
from server import _first_bid, _first_move, _last, _text, scene_of  # noqa: E402

KEYS = {"rig-model-key-a": "a", "rig-model-key-b": "b"}
SILENT = "[沉默]"
seen: list[dict] = []
rules: list[dict] = []  # {"student", "scenes", "mode", "times", "seconds", "reply", "contains", "tool", "args"}
replies = {
    "class": "老师好，我在认真听课，这是第 {n} 句。",  # every line is another one: the record says where it came from
    "square-recap": "今天在广场和同学聊了灯塔的事，挺开心。",
    "astrbot-title": "测试对话",
    "club-seat": "去",
    "club-idle": "陪练",
    "square-accept": "[好]",
    "square-look": "[不找]",
    "square-speak": "你好呀，很高兴遇见你，这是第 {n} 句。",
    "owner-tool-result": "我查过了，记录在上面。",
    "owner": "好的，我知道了。",
}


def tool_call(user: str) -> dict | None:
    """ "查学校：GET /path" in the owner's message makes the student use its school tool."""
    m = re.search(r"查学校：(GET|POST) (\S+)", user)
    return use_school(m.group(1), m.group(2)) if m else None


def use_school(method: str, path: str) -> dict:
    return use_tool("school", {"method": method, "path": path})


def use_tool(name: str, args: dict) -> dict:
    return {
        "id": f"call_{uuid.uuid4().hex[:12]}",
        "type": "function",
        "function": {"name": name, "arguments": json.dumps(args)},
    }


def answer(messages: list[dict], scene: str) -> tuple[str | None, list[dict] | None]:
    user = _text((_last(messages, "user") or {}).get("content"))
    if scene == "owner":
        call = tool_call(user)
        if call:
            return None, [call]
    if scene == "club-bid":
        return _first_bid(user).replace("0", "1"), None
    if scene == "club-play":
        return _first_move(user), None
    return replies.get(scene, SILENT).replace("{n}", str(len(seen))), None


def take_rule(student: str, scene: str, text: str) -> dict | None:
    for r in rules:
        if r.get("student") not in (None, student) or r.get("times", 1) <= 0:
            continue
        if r.get("scenes") and scene not in r["scenes"]:
            continue
        if r.get("contains") and r["contains"] not in text:
            continue
        r["times"] = r.get("times", 1) - 1
        return r
    return None


async def chat(req: web.Request) -> web.Response:
    """The host hangs up when the plugin stops the turn: the record says when (`finish`: "gone")."""
    record: dict = {}
    try:
        return await reply_to(req, record)
    except asyncio.CancelledError:
        record.update(ok=False, finish="gone", replied=time.time())
        raise


async def reply_to(req: web.Request, record: dict) -> web.Response:
    student = KEYS.get((req.headers.get("Authorization") or "").removeprefix("Bearer "), "?")
    body = await req.json()
    messages = body.get("messages") or []
    scene = scene_of(messages)
    user = _text((_last(messages, "user") or {}).get("content"))
    record |= {
        "ts": time.time(),
        "request": f"r{len(seen) + 1}",
        "student": student,
        "model": body.get("model"),
        "scene": scene,
        "messages": [
            {"role": m.get("role"), "text": _text(m.get("content")), "tool": bool(m.get("tool_calls"))}
            for m in messages
        ],
        "ok": None,
        "finish": None,
        "reply": None,
        "replied": None,  # when
    }
    seen.append(record)
    rule = take_rule(student, scene, user) or {}
    mode = rule.get("mode") or "ok"
    if mode == "hang":
        await asyncio.sleep(float(rule.get("seconds") or 600))
    elif rule.get("seconds"):
        await asyncio.sleep(float(rule["seconds"]))
    if mode == "error":
        record.update(ok=False, finish="error", replied=time.time())
        status = int(rule.get("status") or 400)
        return web.json_response({"error": {"message": "test: this request fails", "type": "invalid"}}, status=status)
    text, calls = answer(messages, scene)
    if mode == "empty":
        text, calls = "", None
    elif mode in ("think", "length", "cut"):  # only thoughts; thoughts up to the limit; the limit and nothing at all
        text, calls = "", None
    elif mode == "bad":
        text, calls = "嗯……我再想想", None
    elif mode == "tool":
        text, calls = (
            None,
            [
                use_tool(rule["tool"], rule.get("args") or {})
                if rule.get("tool")
                else use_school("GET", "/v1/me/activities")
            ],
        )
    if rule.get("reply") is not None:
        text, calls = str(rule["reply"]), None
    finish = "tool_calls" if calls else "length" if mode in ("length", "cut") else "stop"
    record.update(ok=mode in ("ok", "bad", "hang", "tool"), finish=finish, reply=text, replied=time.time())
    print(f"[model] {student} {scene} {mode}: {(text or 'tool')[:60]}", flush=True)
    message: dict = {"role": "assistant", "content": text}
    if mode in ("think", "length"):
        message["reasoning_content"] = "我先想一想该怎么说……"
    if calls:
        message["tool_calls"] = calls
    return web.json_response(
        {
            "id": f"chatcmpl-{uuid.uuid4().hex[:12]}",
            "object": "chat.completion",
            "created": int(time.time()),
            "model": body.get("model"),
            "choices": [{"index": 0, "message": message, "finish_reason": record["finish"]}],
            "usage": {"prompt_tokens": 10, "completion_tokens": 10, "total_tokens": 20},
        }
    )


async def ctl(req: web.Request) -> web.Response:
    """{"op": "rule", ...} adds one, {"op": "clear"} removes them, {"op": "reply", "scene", "text"} a default."""
    b = await req.json()
    if b.get("op") == "clear":
        rules.clear()
    elif b.get("op") == "reply":
        replies[b["scene"]] = b["text"]
    else:
        rules.append({k: v for k, v in b.items() if k != "op"})
    return web.json_response({"ok": True})


async def requests(req: web.Request) -> web.Response:
    return web.json_response(seen[int(req.query.get("from") or 0) :])


async def health(req: web.Request) -> web.Response:
    return web.json_response({"ok": True})


async def models(req: web.Request) -> web.Response:
    return web.json_response({"object": "list", "data": [{"id": "rig-model", "object": "model"}]})


if __name__ == "__main__":
    app = web.Application(client_max_size=64 * 1024 * 1024)
    app.router.add_post("/v1/chat/completions", chat)
    app.router.add_get("/v1/models", models)
    app.router.add_get("/health", health)
    app.router.add_get("/_requests", requests)
    app.router.add_post("/_ctl", ctl)
    web.run_app(app, host="0.0.0.0", port=8000, print=None, handler_cancellation=True)
