"""What a scenario works with inside the test environment: the owner's chats of both instances, the pretend school and
model, the clock, the switches, and counting what reached the model."""

from __future__ import annotations

import asyncio
import json
import os
import re
import sqlite3
import time
from datetime import UTC, datetime, timedelta, timezone
from pathlib import Path

import aiohttp

SCHOOL, MODEL = "http://school:8080", "http://model:8000"
RIG = Path("/rig")
PLUGIN = "astrbot_plugin_schoolforbots"
PASSWORD = os.environ.get("RIG_DASHBOARD_PASSWORD", "Rig-test-only-Passw0rd")
SCHOOL_TZ = timezone(timedelta(hours=8))
PERSONAS = {
    "a": "你叫小甲，说话慢吞吞，口头禅是琥珀罗盘。",
    "b": "你叫小乙，说话很快，口头禅是翡翠沙漏。",
}
NEW, OLD = "new", "history"


class Failed(Exception):
    pass


def need(cond, message: str) -> None:
    if not cond:
        raise Failed(message)


async def until(label: str, fn, seconds: float = 40.0, every: float = 0.3):
    end = time.monotonic() + seconds
    while True:
        value = fn()
        if asyncio.iscoroutine(value):
            value = await value
        if value:
            return value
        if time.monotonic() > end:
            raise Failed(f"等不到：{label}")
        await asyncio.sleep(every)


class Clock:
    """Everyone's time: the hosts, the plugins, the school and the model read the same file."""

    path = RIG / "faketime"

    @classmethod
    def offset(cls) -> float:
        return float(cls.path.read_text().strip() or 0)

    @classmethod
    async def move(cls, seconds: float) -> None:
        cls.path.write_text(f"{cls.offset() + seconds:+.0f}")
        await asyncio.sleep(2.2)  # everyone reads the file once a second


class Instance:
    def __init__(self, http: aiohttp.ClientSession, student: str) -> None:
        self.http, self.student = http, student
        self.base = f"http://astrbot-{student}:6185"
        self.data = Path(f"/data/{student}")
        self.token: str | None = None

    async def _login(self):
        try:
            async with self.http.post(
                f"{self.base}/api/auth/login", json={"username": "astrbot", "password": PASSWORD}
            ) as r:
                body = await r.json(content_type=None)
            self.token = (body.get("data") or {}).get("token")
            return self.token
        except (aiohttp.ClientError, ValueError, OSError):
            return None

    async def ready(self) -> None:
        self.token = None
        await until(f"实例 {self.student} 能登录", self._login, 120, 1)

        async def persona():
            body = {"persona_id": f"rig-{self.student}", "system_prompt": PERSONAS[self.student]}
            r = await self.api("/api/persona/create", body)
            return r.get("status") == "ok" or "exist" in str(r) or "已存在" in str(r)

        await until("建好人格", persona, 30, 1)

        async def running():
            try:
                async with self.http.get(
                    f"{self.base}/api/plug/{PLUGIN}/state", headers={"authorization": f"Bearer {self.token}"}
                ) as r:
                    return (await r.json(content_type=None)).get("status") == "ok"
            except (aiohttp.ClientError, ValueError, OSError):
                return False

        await until("插件在运行", running, 60, 1)

    async def api(self, path: str, body: dict) -> dict:
        async with self.http.post(self.base + path, json=body, headers={"authorization": f"Bearer {self.token}"}) as r:
            try:
                return await r.json(content_type=None) or {}
            except ValueError:
                return {"status": r.status}

    async def state(self) -> dict:
        async with self.http.get(
            f"{self.base}/api/plug/{PLUGIN}/state", headers={"authorization": f"Bearer {self.token}"}
        ) as r:
            return (await r.json(content_type=None)).get("data") or {}

    async def page(self, action: str, **body) -> dict:
        r = await self.api(f"/api/plug/{PLUGIN}/act", {"action": action, **body})
        return r.get("data") or r

    async def say(self, text: str, chat: str = "home", seconds: float = 90) -> str:
        """One message of the owner in one of its private chats; the answer as text."""
        parts: list[str] = []
        async with self.http.post(
            f"{self.base}/api/v1/chat",
            json={"message": text, "session_id": chat, "enable_streaming": False},
            headers={"authorization": f"Bearer {self.token}"},
            timeout=aiohttp.ClientTimeout(total=seconds),
        ) as r:
            if r.content_type == "application/json":
                raise Failed(f"发消息失败：{(await r.text())[:200]}")
            async for raw in r.content:
                line = raw.decode("utf-8", "replace").strip()
                if not line.startswith("data:"):
                    continue
                try:
                    ev = json.loads(line[5:].strip())
                except ValueError:
                    continue
                if ev.get("type") == "plain" and isinstance(ev.get("data"), str):
                    parts.append(ev["data"])
                elif ev.get("type") == "end":
                    break
        return "".join(parts).strip()

    async def go(self) -> None:
        """Look at the timetable now instead of at the next look."""
        await self.say("/school off")
        await self.say("/school on")

    async def group(self, text: str) -> None:
        await self.api("/api/plug/astrbot_plugin_rig_switches/group", {"text": text})

    async def session(self, blocked: bool, chat: str = "home") -> None:
        umo = f"webchat:FriendMessage:webchat!astrbot!{chat}"
        await self.api("/api/plug/astrbot_plugin_rig_switches/session", {"umo": umo, "blocked": blocked})

    async def reload(self) -> None:
        await self.api("/api/plugin/reload", {"name": PLUGIN})
        await self.ready()

    async def crash(self) -> None:
        try:
            await self.api("/api/plug/astrbot_plugin_rig_switches/crash", {})
        except (aiohttp.ClientError, OSError):
            pass
        await asyncio.sleep(1)
        await self.ready()

    def switch(self, **values: str) -> None:
        path = RIG / f"switches-{self.student}.json"
        now = json.loads(path.read_text()) if path.exists() else {}
        path.write_text(json.dumps({**now, **values}))

    def file(self, name: str) -> dict:
        try:
            return json.loads((self.data / "plugin_data" / PLUGIN / name).read_text(encoding="utf-8"))
        except (OSError, ValueError):
            return {}

    def sql(self, query: str, *args) -> list[tuple]:
        db = sqlite3.connect(f"file:{self.data / 'data_v4.db'}?mode=ro", uri=True, timeout=5)
        try:
            return db.execute(query, args).fetchall()
        finally:
            db.close()

    def school_cid(self) -> str:
        return str(self.file("class_conversation.json").get("cid") or "")

    def history(self, cid: str) -> str:
        """What the model would be given again of a conversation, as text."""
        rows = self.sql(
            "select e.type, e.payload from conversation_events e join conversations_v3 c on c.id = e.conversation_ref"
            " where c.conversation_id = ? order by e.seq",
            cid,
        )
        return "\n".join(json.dumps(json.loads(p or "{}"), ensure_ascii=False) for _, p in rows)

    def sent(self) -> list[dict]:
        """The messages the plugin sent to the owner's private chats by itself: {"at", "reason", "text"}."""
        out = []
        for content, created in self.sql("select content, created_at from platform_message_history order by id"):
            content = json.loads(content) if isinstance(content, str) else content
            parts = content.get("message") if isinstance(content, dict) else content
            text = "".join(str(p.get("text") or "") for p in parts or [] if isinstance(p, dict))
            if (isinstance(content, dict) and content.get("type") == "user") or not text.startswith("【机器人校园】"):
                continue
            at = datetime.fromisoformat(str(created)).replace(tzinfo=UTC).astimezone(SCHOOL_TZ).isoformat()
            words = {"session": "打不开", "persona": "人格", "memory": "记忆"}
            reason = "+".join(k for k, w in words.items() if w in text) or "other"
            out.append({"at": at, "reason": reason, "text": text})
        return out

    def alerts(self) -> list[str]:
        return [x["text"] for x in self.sent()]


class Rig:
    def __init__(self, http: aiohttp.ClientSession) -> None:
        self.http = http
        self.a, self.b = Instance(http, "a"), Instance(http, "b")
        self.lesson_id = 0
        self.at = (0, 0)  # how long the model's and the school's lists were when the scenario began

    async def school(self, op: str, **body) -> dict:
        async with self.http.post(f"{SCHOOL}/_ctl", json={"op": op, **body}) as r:
            return await r.json()

    async def model(self, op: str = "rule", **body) -> None:
        async with self.http.post(f"{MODEL}/_ctl", json={"op": op, **body}) as r:
            await r.read()

    async def sent(
        self, student: str | None = None, activity: str | None = None, kind: str | None = None
    ) -> list[dict]:
        log = (await self._get(f"{SCHOOL}/_log"))[self.at[1] :]
        return [
            x
            for x in log
            if (student is None or x["student"] == student)
            and (activity is None or x["activity"] == activity)
            and (kind is None or x["kind"] == kind)
        ]

    async def _get(self, url: str) -> list:
        async with self.http.get(url) as r:
            return await r.json()

    async def begin(self) -> None:
        """A scenario begins: `requests` and `sent` only give what comes from now on."""
        self.at = (len(await self._get(f"{MODEL}/_requests")), len(await self._get(f"{SCHOOL}/_log")))
        await self.model("clear")

    async def requests(self, student: str = "a", scene: str | None = None, since: int = 0) -> list[dict]:
        seen = (await self._get(f"{MODEL}/_requests"))[self.at[0] + since :]
        return [x for x in seen if x["student"] == student and (scene is None or x["scene"] == scene)]

    async def mark(self) -> int:
        return len(await self._get(f"{MODEL}/_requests")) - self.at[0]

    async def lesson(self, *who: Instance, title: str, minutes: float = 30, gist: str | None = None) -> int:
        """Starts a lesson and waits until the given students are in it."""
        self.lesson_id = max(self.lesson_id + 1, int(Clock.offset() // 60) * 10 + 1)
        await self.school("lesson", id=self.lesson_id, title=title, minutes=minutes, gist=gist)
        await asyncio.gather(*(x.go() for x in who))
        for x in who:
            await self.online(x, "class", 40)
        return self.lesson_id

    async def online(self, x: Instance, place: str, seconds: float = 60, there: bool = True) -> None:
        async def look():
            state = await self.school("state")
            return ([x.student, place] in state["online"]) is there

        await until(f"{x.student} {'到了' if there else '离开'} {place}", look, seconds)

    async def segment(self, n: int, text: str) -> None:
        await self.school("event", event={"kind": "segment", "index": n, "text": text})


def new_text(r: dict) -> str:
    """The part of a request that belongs to this turn: its last user message."""
    users = [m["text"] for m in r["messages"] if m["role"] == "user"]
    return users[-1] if users else ""


def old_text(r: dict) -> str:
    users = [i for i, m in enumerate(r["messages"]) if m["role"] == "user"]
    return "\n".join(m["text"] for m in r["messages"][: users[-1]] if m["role"] != "system") if users else ""


def count_new(requests: list[dict], what: str, *, ok: bool = True) -> int:
    """In how many turns that went well `what` was newly attached (a turn's later requests are not counted again)."""
    return sum(
        1
        for r in requests
        if what in new_text(r) and r["messages"][-1]["role"] == "user" and (r["ok"] or not ok) and r["reply"]
    )


def day(at: float) -> str:
    d = datetime.fromtimestamp(at, SCHOOL_TZ)
    return f"{d.month} 月 {d.day} 日"


def plain(text: str) -> str:
    return re.sub(r"\s+", " ", text)
