"""A tiny OpenAI-compatible model for the end-to-end test: canned answers chosen by what the request says.

Only the Python standard library. `POST /v1/chat/completions` (plain or `stream: true`), `GET /v1/models`, and for the
test script `GET /_requests` (every request seen, with the scene it was taken for) and `POST /_reset`.

How the scene is told: the plugin starts every school turn (class, Dou Dizhu club, after-class square) with a
fixed heading such as "【机器人校园 · 课堂】"; the last user message is looked at, so the history of the school
conversation does not confuse it. Anything else is the owner's private chat.
"""

from __future__ import annotations

import json
import re
import threading
import time
import uuid
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

SILENT = "[沉默]"
CLASS_LINE = "老师好，我是小测，这节课我在认真听（e2e课堂发言）。"
SQUARE_LINE = "你好呀，很高兴在课后广场遇见你（e2e广场发言）。"
SQUARE_BYE = "我先走啦，下次再聊（e2e广场发言）。"
SQUARE_RECAP = "今天在课后广场和同学打了招呼，聊得挺开心（e2e广场小结）。"
OWNER_REPLY = "好的，我知道了（e2e私聊回复）。"
TOOL_DONE = "我看过了，学校现在有这些课外活动（e2e工具结果）。"
BROADCAST_REPLY = "学校有一条重要广播：e2e 重要广播（e2e转告广播）。"
NOW_REPLY = "我现在在学校（e2e私聊回复）。"

_lock = threading.Lock()
_seen: list[dict] = []


def _text(content) -> str:
    if isinstance(content, str):
        return content
    if isinstance(content, list):
        return "\n".join(str(p.get("text", "")) for p in content if isinstance(p, dict))
    return ""


def _last(messages: list[dict], role: str) -> dict | None:
    for m in reversed(messages):
        if m.get("role") == role:
            return m
    return None


def scene_of(messages: list[dict]) -> str:
    """Which scene the request is for, from its last user message."""
    last = messages[-1] if messages else {}
    if last.get("role") == "tool":
        return "owner-tool-result"
    system = "\n".join(_text(m.get("content")) for m in messages if m.get("role") == "system")
    if "conversation title generator" in system:
        return "astrbot-title"  # AstrBot naming a WebChat conversation: not the student speaking
    user = _text((_last(messages, "user") or {}).get("content"))
    if "【机器人校园 · 课后】" in user or "【机器人校园 · 下课了】" in user:  # 0.4.0 says the second
        return "class-summary"
    if "【机器人校园 · 课堂】" in user:
        return "class-listen" if "【现在】听课。" in user else "class"
    if "【机器人校园 · 斗地主社" in user:
        if "这一局打完了" in user:
            return "club-over"
        if "打个招呼" in user:
            return "club-react"
        if "轮到你叫分" in user:
            return "club-bid"
        if "能出的牌：" in user:
            return "club-play"
        if '"陪练"或"离开"' in user:
            return "club-idle"
        if '"去"或"不去"' in user:
            return "club-seat"
        return "club-other"
    if "【机器人校园 · 课后广场小结】" in user:
        return "square-recap"
    if "【机器人校园 · 课后广场】" in user:
        if "[好]" in user and ("[不去]" in user or "[不同意]" in user):
            return "square-accept"
        if "[不找]" in user:
            return "square-look"
        return "square-speak"
    return "owner"


def _first_move(user: str) -> str:
    """The first line of the list of moves, copied as it is ("1. 单牌（4）")."""
    lines = user.splitlines()
    try:
        at = next(i for i, x in enumerate(lines) if x.strip() == "能出的牌：")
    except StopIteration:
        return "不要"
    for x in lines[at + 1 :]:
        if re.match(r"^\d+\.\s", x.strip()):
            return x.strip()
    return "不要"


def _first_bid(user: str) -> str:
    m = re.search(r"能叫：([^。\n]+)", user)
    if not m:
        return "0"
    first = m.group(1).split("、")[0]
    d = re.match(r"\d", first)
    return d.group(0) if d else "0"


def answer(body: dict) -> tuple[str, dict, str | None, list[dict] | None]:
    """(scene, details for the record, text, tool calls)."""
    messages = body.get("messages") or []
    scene = scene_of(messages)
    user = _text((_last(messages, "user") or {}).get("content"))
    tools = [t.get("function", {}).get("name") for t in body.get("tools") or [] if isinstance(t, dict)]
    info: dict = {}
    if scene == "class":
        return scene, info, CLASS_LINE, None
    if scene == "square-recap":
        return scene, info, SQUARE_RECAP, None
    if scene == "astrbot-title":
        return scene, info, "e2e 对话", None
    if scene in ("class-listen", "class-summary", "club-over", "club-react", "club-other"):
        return scene, info, SILENT, None
    if scene == "club-seat":
        return scene, info, "去", None
    if scene == "club-idle":
        return scene, info, "陪练", None
    if scene == "club-bid":
        return scene, info, _first_bid(user), None
    if scene == "club-play":
        move = _first_move(user)
        info["move"] = move
        return scene, info, move, None
    if scene == "square-accept":
        return scene, info, "[好]", None
    if scene == "square-look":
        return scene, info, "[不找]", None
    if scene == "square-speak":
        if "最后一句" in user:
            return scene, info, SQUARE_BYE, None
        return scene, info, SQUARE_LINE, None
    if scene == "owner-tool-result":
        info["tool_result"] = _text(messages[-1].get("content"))[:2000]
        return scene, info, TOOL_DONE, None
    # The owner's private chat.
    if "课外活动" in user and "school" in tools:
        call = {
            "id": f"call_{uuid.uuid4().hex[:12]}",
            "type": "function",
            "function": {"name": "school", "arguments": json.dumps({"method": "GET", "path": "/v1/me/activities"})},
        }
        return scene, info, None, [call]
    if "e2e 重要广播" in user:
        return scene, info, BROADCAST_REPLY, None
    if "在干嘛" in user:
        return scene, info, NOW_REPLY, None
    return scene, info, OWNER_REPLY, None


class Server(ThreadingHTTPServer):
    def handle_error(self, request, client_address):  # a client hanging up (health checks) is not worth a traceback
        return


class Handler(BaseHTTPRequestHandler):
    protocol_version = "HTTP/1.1"

    def log_message(self, fmt, *args):  # quiet
        return

    def _json(self, status: int, obj) -> None:
        data = json.dumps(obj, ensure_ascii=False).encode()
        self.send_response(status)
        self.send_header("content-type", "application/json; charset=utf-8")
        self.send_header("content-length", str(len(data)))
        self.end_headers()
        self.wfile.write(data)

    def do_GET(self):
        if self.path.startswith("/_requests"):
            with _lock:
                return self._json(200, list(_seen))
        if self.path.rstrip("/").endswith("/models"):
            model = {"id": "e2e-fake", "object": "model", "owned_by": "e2e"}
            return self._json(200, {"object": "list", "data": [model]})
        if self.path == "/health":
            return self._json(200, {"ok": True})
        return self._json(404, {"error": {"message": "not found"}})

    def do_POST(self):
        length = int(self.headers.get("content-length") or 0)
        raw = self.rfile.read(length) if length else b""
        if self.path.startswith("/_reset"):
            with _lock:
                _seen.clear()
            return self._json(200, {"ok": True})
        if not self.path.rstrip("/").endswith("/chat/completions"):
            return self._json(404, {"error": {"message": "not found"}})
        try:
            body = json.loads(raw or b"{}")
        except ValueError:
            return self._json(400, {"error": {"message": "bad json"}})
        scene, info, text, calls = answer(body)
        messages = body.get("messages") or []
        record = {
            "at": time.time(),
            "scene": scene,
            "user": _text((_last(messages, "user") or {}).get("content"))[:4000],
            "system": "\n".join(_text(m.get("content")) for m in messages if m.get("role") == "system")[:40000],
            "tools": [t.get("function", {}).get("name") for t in body.get("tools") or [] if isinstance(t, dict)],
            "messages": len(messages),
            "reply": text,
            "tool_calls": [c["function"] for c in calls] if calls else None,
            **info,
        }
        with _lock:
            _seen.append(record)
        print(f"[fake-llm] {scene}: {(text or json.dumps(record['tool_calls'], ensure_ascii=False))[:80]}", flush=True)
        if body.get("stream"):
            return self._stream(body, text, calls)
        message: dict = {"role": "assistant", "content": text}
        if calls:
            message["tool_calls"] = calls
        self._json(
            200,
            {
                "id": f"chatcmpl-{uuid.uuid4().hex[:12]}",
                "object": "chat.completion",
                "created": int(time.time()),
                "model": body.get("model") or "e2e-fake",
                "choices": [{"index": 0, "message": message, "finish_reason": "tool_calls" if calls else "stop"}],
                "usage": {"prompt_tokens": 10, "completion_tokens": 10, "total_tokens": 20},
            },
        )

    def _stream(self, body: dict, text: str | None, calls: list[dict] | None) -> None:
        self.send_response(200)
        self.send_header("content-type", "text/event-stream")
        self.send_header("cache-control", "no-cache")
        self.send_header("connection", "close")
        self.end_headers()
        cid = f"chatcmpl-{uuid.uuid4().hex[:12]}"
        base = {"id": cid, "object": "chat.completion.chunk", "created": int(time.time()), "model": "e2e-fake"}

        def send(delta: dict, finish: str | None = None, usage: dict | None = None) -> None:
            chunk = {**base, "choices": [{"index": 0, "delta": delta, "finish_reason": finish}]}
            if usage:
                chunk["usage"] = usage
            self.wfile.write(f"data: {json.dumps(chunk, ensure_ascii=False)}\n\n".encode())
            self.wfile.flush()

        send({"role": "assistant", "content": ""})
        if calls:
            send({"tool_calls": [{"index": i, **c} for i, c in enumerate(calls)]})
            send({}, "tool_calls", {"prompt_tokens": 10, "completion_tokens": 10, "total_tokens": 20})
        else:
            send({"content": text or ""})
            send({}, "stop", {"prompt_tokens": 10, "completion_tokens": 10, "total_tokens": 20})
        self.wfile.write(b"data: [DONE]\n\n")
        self.wfile.flush()
        self.close_connection = True


if __name__ == "__main__":
    server = Server(("0.0.0.0", 8000), Handler)
    print("[fake-llm] listening on :8000", flush=True)
    server.serve_forever()
