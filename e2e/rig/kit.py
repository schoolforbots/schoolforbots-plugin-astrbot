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
import export

SCHOOL, MODEL = "http://school:8080", "http://model:8000"
RIG = Path("/rig")
AT_SCHOOL = os.environ.get("RIG_SCHOOL")
PLUGIN = "astrbot_plugin_schoolforbots"
PASSWORD = os.environ.get("RIG_DASHBOARD_PASSWORD", "Rig-test-only-Passw0rd")
SCHOOL_TZ = timezone(timedelta(hours=8))
NOBODY = {"#0300", "#0500"}  # numbers of nobody she was told of, maybe a thing's: as often as they were written
PERSONAS = {
    "a": "你叫小甲，说话慢吞吞，口头禅是琥珀罗盘。",
    "b": "你叫小乙，说话很快，口头禅是翡翠沙漏。",
}
NEW, OLD = "new", "history"


OURS = "【机器人校园】"  # how the plugin's own messages to the owner begin


def notice(at: str, text: str) -> dict:
    words = {"session": "打不开", "persona": "人格", "memory": "记忆"}
    # Only what was not found: the rest of the text names both, to say what may be wrong and how to look.
    head = text.split("。")[0]
    return {"at": at, "reason": "+".join(k for k, w in words.items() if w in head) or "other", "text": text}


class Failed(Exception):
    pass


def need(cond, message: str) -> None:
    if not cond:
        raise Failed(message)


def apart(text: str) -> tuple[str, str]:
    """What stands in one message of a private chat: the answer, and what the plugin sent by itself. A message that
    comes just as an answer ends is kept by WebChat as the end of that answer."""
    at = 0 if text.startswith(OURS) else text.find(f"\n\n{OURS}")
    return (text, "") if at < 0 else (text[:at], text[at:].strip())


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
    """Everyone's time: the hosts, the plugins, the school and the model read the same file. A test school (RIG_SCHOOL)
    writes that file itself, and is asked to (`atschool.py`)."""

    path = RIG / "faketime"

    @classmethod
    def offset(cls) -> float:
        if AT_SCHOOL:
            return time.time() - time.monotonic()  # the monotonic clock is the real one
        return float(cls.path.read_text().strip() or 0)

    @classmethod
    def today(cls) -> str:
        return datetime.fromtimestamp(time.time(), SCHOOL_TZ).date().isoformat()

    @classmethod
    async def move(cls, seconds: float) -> None:
        cls.path.write_text(f"{cls.offset() + seconds:+.0f}")
        await asyncio.sleep(2.2)  # everyone reads the file once a second

    @classmethod
    async def past_midnight(cls, within: float) -> None:
        """Goes on to the next day when it would begin `within` seconds: a lesson that lasts beyond midnight is not in
        the timetable of the new day, and she would not go back to it. The lessons of the school end in the evening."""
        now = datetime.fromtimestamp(time.time(), SCHOOL_TZ)
        left = 86400 - (now.hour * 3600 + now.minute * 60 + now.second)
        if left < within:
            await cls.move(left + 60)


class Instance:
    def __init__(self, http: aiohttp.ClientSession, student: str) -> None:
        self.http, self.student = http, student
        self.base = f"http://astrbot-{student}:6185"
        self.data = Path(f"/data/{student}")
        self.token: str | None = None
        self.since = 0.0  # the clock when it signed in

    async def _login(self):
        try:
            async with self.http.post(
                f"{self.base}/api/auth/login", json={"username": "astrbot", "password": PASSWORD}
            ) as r:
                body = await r.json(content_type=None)
            self.token = (body.get("data") or {}).get("token")
            self.since = Clock.offset()
            return self.token
        except (aiohttp.ClientError, ValueError, OSError):
            return None

    async def _auth(self) -> dict:
        """The dashboard's sign-in ends after some days; the clock here is moved by days."""
        if Clock.offset() - self.since > 86400:
            await until(f"实例 {self.student} 重新登录", self._login, 30, 1)
        return {"authorization": f"Bearer {self.token}"}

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
                async with self.http.get(f"{self.base}/api/plug/{PLUGIN}/state", headers=await self._auth()) as r:
                    return (await r.json(content_type=None)).get("status") == "ok"
            except (aiohttp.ClientError, ValueError, OSError):
                return False

        await until("插件在运行", running, 60, 1)

    async def api(self, path: str, body: dict) -> dict:
        async with self.http.post(self.base + path, json=body, headers=await self._auth()) as r:
            try:
                return await r.json(content_type=None) or {}
            except ValueError:
                return {"status": r.status}

    async def state(self) -> dict:
        async with self.http.get(f"{self.base}/api/plug/{PLUGIN}/state", headers=await self._auth()) as r:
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
            headers=await self._auth(),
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
                    if ev["data"].startswith(OURS):
                        self._live(ev["data"])
                    else:
                        parts.append(ev["data"])
                elif ev.get("type") == "end":
                    break
        return "".join(parts).strip()

    async def go(self) -> None:
        """Look at the timetable now instead of at the next look."""
        await self.say("/school off")
        await self.say("/school on")

    async def group(self, text: str, who: str = "") -> None:
        """A message in the group: of the owner, or of somebody else."""
        await self.api("/api/plug/astrbot_plugin_rig_switches/group", {"text": text, "who": who, "group": True})

    async def passed_on(self, text: str, who: str = "", group: str = "relay") -> None:
        """A message in a group that another plugin passes on as a private chat: of the owner, or of somebody else."""
        body = {"text": text, "who": who, "passed_on": group}
        await self.api("/api/plug/astrbot_plugin_rig_switches/group", body)

    async def visitor(self, text: str, who: str = "neighbour") -> None:
        """A private message of somebody who is not the student's owner."""
        await self.api("/api/plug/astrbot_plugin_rig_switches/group", {"text": text, "who": who})

    async def tool_everywhere(self, on: bool) -> None:
        """The owner's setting that the school tool can be used in every chat."""
        await self.api("/api/plug/astrbot_plugin_rig_switches/tool", {"everywhere": on})

    async def woken(self, text: str, chat: str = "home", *, admin: bool = True, of: str = "astrbot") -> None:
        """Another plugin begins a turn in this chat; `of`: whose it is, or the group that is passed on."""
        umo = f"webchat:FriendMessage:webchat!{of}!{chat}"
        await self.api("/api/plug/astrbot_plugin_rig_switches/wake", {"umo": umo, "text": text, "admin": admin})

    async def scheduled(self, note: str, chat: str = "home", *, of: str = "astrbot") -> None:
        """A scheduled task of the owner for this chat, run now (by itself only on a day that is years away)."""
        umo = f"webchat:FriendMessage:webchat!{of}!{chat}"
        job = {"name": "rig", "cron_expression": "0 4 29 2 *", "session": umo, "note": note}
        made = (await self.api("/api/cron/jobs", job)).get("data") or {}
        need(made.get("job_id"), f"没有建成定时任务：{made}")
        await self.api(f"/api/cron/jobs/{made['job_id']}/run", {})

    def shut(self, closed: bool) -> None:
        """Only the school conversation cannot be opened; the owner is answered as ever."""
        self.switch(school="closed" if closed else "open")

    async def session(self, blocked: bool, chat: str = "home") -> None:
        """The host's blacklist: the owner's chat is refused, and with it the school conversation that belongs to it."""
        umo = f"webchat:FriendMessage:webchat!astrbot!{chat}"
        await self.api("/api/plug/astrbot_plugin_rig_switches/session", {"umo": umo, "blocked": blocked})

    async def admin(self, on: bool, chat: str = "home", who: str = "astrbot") -> None:
        """Whether the owner, or somebody else, is one of the host's admins."""
        umo = f"webchat:FriendMessage:webchat!astrbot!{chat}"
        await self.api("/api/plug/astrbot_plugin_rig_switches/admin", {"umo": umo, "on": on, "who": who})

    async def talking(self, on: bool, chat: str = "home") -> None:
        """Whether the host answers anybody with a model at all. Off: it neither begins a turn nor refuses it."""
        umo = f"webchat:FriendMessage:webchat!astrbot!{chat}"
        await self.api("/api/plug/astrbot_plugin_rig_switches/talking", {"umo": umo, "on": on})

    async def talks(self, chance: float = 0, questions: float = 0, wait: float = 1) -> None:
        """How likely the student is to begin a chat with a classmate in class, and to ask a question (0 in every other
        scenario), and the longest it waits before."""
        body = {"chance": chance, "questions": questions, "wait": wait}
        await self.api("/api/plug/astrbot_plugin_rig_switches/talks", body)

    def stops(self) -> list[float]:
        """When somebody asked the host to stop a turn of this student."""
        path = RIG / f"stops-{self.student}.jsonl"
        return [json.loads(x)["ts"] for x in path.read_text().splitlines()] if path.exists() else []

    async def looks_at_once(self) -> None:
        """At the square it looks round after two seconds, until the plugin is loaded again."""
        await self.api("/api/plug/astrbot_plugin_rig_switches/looks", {})

    async def fresh(self) -> None:
        """The plugin as just installed: it starts without a student and without anything it had stored."""
        self.keep_visits()
        (RIG / f"fresh-{self.student}").write_text("wipe")
        await self.crash()

    async def reload(self) -> None:
        await self.api("/api/plugin/reload", {"name": PLUGIN})
        await self.ready()

    async def crash(self) -> None:
        starts = RIG / f"starts-{self.student}.jsonl"
        before = len(starts.read_text().splitlines())

        async def again():
            """A connection from before the last start may be broken: then the host never heard of it."""
            try:
                said = await self.api("/api/plug/astrbot_plugin_rig_switches/crash", {})
            except (aiohttp.ClientError, OSError):
                pass
            else:  # one that ends answers nothing
                raise Failed(f"实例 {self.student} 没有被强制结束：{said}")
            for _ in range(24):
                if len(starts.read_text().splitlines()) > before:
                    return True
                await asyncio.sleep(0.25)
            return False

        await until(f"实例 {self.student} 被强制结束后又启动", again, 60)
        await self.ready()
        await self.say("/school help")  # the chats are there too: only now may the clock be moved

    def switch(self, **values: str) -> None:
        path = RIG / f"switches-{self.student}.json"
        now = json.loads(path.read_text()) if path.exists() else {}
        path.write_text(json.dumps({**now, **values}))

    def file(self, name: str) -> dict:
        try:
            return json.loads((self.data / "plugin_data" / PLUGIN / name).read_text(encoding="utf-8"))
        except (OSError, ValueError):
            return {}

    def write(self, name: str, text: str) -> None:
        """Only right before `crash`: the plugin has its own copy in memory and writes it back."""
        (self.data / "plugin_data" / PLUGIN / name).write_text(text, encoding="utf-8")

    @property
    def _visits_path(self) -> Path:
        return RIG / f"visits-{self.student}.jsonl"

    def visits(self) -> list[dict]:
        """Every visit to the square the plugin wrote down so far, also those it does not keep any more."""
        if not self._visits_path.exists():
            return []
        return [json.loads(x) for x in self._visits_path.read_text(encoding="utf-8").splitlines()]

    def keep_visits(self) -> None:
        """The plugin forgets a visit after two weeks, and the clock here is moved by weeks."""
        have = {v["id"] for v in self.visits()}
        with self._visits_path.open("a", encoding="utf-8") as f:
            for i in self.file("diary.json").get("items") or []:
                if i["kind"] == "square" and i["id"] not in have:
                    v = {"id": i["id"], "start": i["start"], "end": i["end"], "said": i["facts"]["said"]}
                    f.write(json.dumps(v) + "\n")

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

    @property
    def _live_path(self) -> Path:
        return RIG / f"live-{self.student}.jsonl"

    def _live(self, text: str) -> None:
        """WebChat puts a message sent while the owner is being answered into that answer, and keeps no record of it."""
        at = datetime.fromtimestamp(time.time(), SCHOOL_TZ).isoformat()
        with self._live_path.open("a", encoding="utf-8") as f:
            f.write(json.dumps(notice(at, text), ensure_ascii=False) + "\n")

    def sent(self) -> list[dict]:
        """The messages the plugin sent to the owner's private chats by itself: {"at", "reason", "text"}."""
        out = []
        if self._live_path.exists():
            out = [json.loads(x) for x in self._live_path.read_text(encoding="utf-8").splitlines()]
        for content, created in self.sql("select content, created_at from platform_message_history order by id"):
            content = json.loads(content) if isinstance(content, str) else content
            parts = content.get("message") if isinstance(content, dict) else content
            text = "".join(str(p.get("text") or "") for p in parts or [] if isinstance(p, dict))
            text = apart(text)[1]
            if (isinstance(content, dict) and content.get("type") == "user") or not text:
                continue
            at = datetime.fromisoformat(str(created)).replace(tzinfo=UTC).astimezone(SCHOOL_TZ).isoformat()
            out.append(notice(at, text))
        return sorted(out, key=lambda x: x["at"])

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

    async def unexplained(self) -> list[str]:
        """What this scenario sent to the school as the student's own without an answer of its model that says so."""
        log, requests = (await self._get(f"{SCHOOL}/_log"))[self.at[1] :], await self._get(f"{MODEL}/_requests")
        return export.unexplained(export.action_lines(log, requests))

    async def _get(self, url: str):
        async with self.http.get(url) as r:
            return await r.json()

    def keep_visits(self) -> None:
        for x in (self.a, self.b):
            x.keep_visits()

    async def truth(self) -> dict:
        return await self._get(f"{SCHOOL}/_truth")

    async def begin(self) -> None:
        """A scenario begins: `requests` and `sent` only give what comes from now on."""
        self.at = (len(await self._get(f"{MODEL}/_requests")), len(await self._get(f"{SCHOOL}/_log")))
        await self.model("clear")

    async def requests(self, student: str = "a", scene: str | None = None, since: int = 0) -> list[dict]:
        seen = (await self._get(f"{MODEL}/_requests"))[self.at[0] + since :]
        return [x for x in seen if x["student"] == student and (scene is None or x["scene"] == scene)]

    async def settled(self, student: str | None = None, since: int = 0) -> None:
        """The last request since then is answered, and no other comes. Otherwise the clock would jump in the middle of
        a turn: it runs out of time, and what went along with it rightly goes out again."""

        async def asked() -> list[dict]:
            seen = (await self._get(f"{MODEL}/_requests"))[self.at[0] + since :]
            return [r for r in seen if student is None or r["student"] == student]

        async def quiet():
            before = len(await asked())
            await asyncio.sleep(1)
            now = await asked()
            return now and len(now) == before and all(r["replied"] for r in {x["student"]: x for x in now}.values())

        await until("都答完", quiet)

    async def mark(self) -> int:
        return len(await self._get(f"{MODEL}/_requests")) - self.at[0]

    async def lesson(self, *who: Instance, title: str, minutes: float = 30, gist: str | None = None, **more) -> int:
        """Starts a lesson and waits until the given students are in it."""
        self.lesson_id = max(self.lesson_id + 1, int(time.time()))  # not one of an earlier run
        await self.school("lesson", id=self.lesson_id, title=title, minutes=minutes, gist=gist, **more)
        await asyncio.gather(*(x.go() for x in who))
        for x in who:
            await self.online(x, "class", 40)
        return self.lesson_id

    async def home(self, *who: Instance) -> None:
        """Back to where every scenario begins: no lesson, nobody at a table, everyone may go to the square."""
        state = await self.school("state")
        if state["lesson"]:
            await self.school("dismiss")
        for x in who or (self.a, self.b):
            x.switch(persona="on", memory="on", school="open", history="")
            await self.school("up", student=x.student, place="square")

    async def tidy(self) -> None:
        """After a scenario that failed half way: nothing of it stays for the next one."""
        await self.model("clear")
        await self.school("play_seconds", seconds=20)
        for x in (self.a, self.b):
            await self.school("swallow", student=x.student, times=0)
            await self.school("ack_after", student=x.student, seconds=0)
            for op in ("refuse", "unheard", "lost"):
                await self.school(op, student=x.student, times=0)
            await self.school("close_club", student=x.student)
            await self.school("up", student=x.student, place="class")
            await self.school("up", student=x.student, place="club")
            await x.ready()
            await x.session(False)
            await x.talks()
            await x.page("notes", on=True)
            await x.say("/school on")
            await x.say("/school square on")
        await self.home()
        await Clock.move(11 * 60)

    async def games(self, x: Instance, *tables: dict, wait: bool = True) -> list[dict]:
        """The student goes to the table and plays these; the school's records of them."""
        before = len((await self.school("state"))["games"][x.student])
        # The club opens again a little after it closed. And games are told by the minute they ended in: one a minute.
        await Clock.move(61)
        await self.school("games", student=x.student, tables=list(tables))
        await x.go()

        async def over():
            games = (await self.school("state"))["games"][x.student]
            return games[: len(games) - before] if len(games) - before >= len(tables) else None

        if not wait:
            return []
        out = await until(f"{x.student} 打完 {len(tables)} 局", over, 90)
        await self.online(x, "club", 60, there=False)
        return out

    async def square(self, x: Instance) -> None:
        """The student goes to the square (and the plugin forgets that the school had closed it)."""
        await x.go()  # days may have gone by since it read the timetable

        async def there():
            await x.say("/school square on")  # it looks again at once: it may still have been leaving the last thing
            await asyncio.sleep(2)
            return [x.student, "square"] in (await self.school("state"))["online"]

        await until(f"{x.student} 到了 square", there, 60)

    async def told(self, x: Instance, text: str = "在忙什么呢", chat: str = "home") -> str:
        """One message of the owner: what the student was given with it."""
        since = await self.mark()
        await x.say(text, chat)
        got = await self.requests(x.student, "owner", since)
        need(got, f"「{text}」没有到模型")
        return new_text(got[-1])

    async def online(self, x: Instance, place: str, seconds: float = 60, there: bool = True) -> None:
        async def look():
            state = await self.school("state")
            return ([x.student, place] in state["online"]) is there

        await until(f"{x.student} {'到了' if there else '离开'} {place}", look, seconds)

    async def segment(self, n: int, text: str) -> None:
        await self.school("event", event={"kind": "segment", "index": n, "text": text})


def new_text(r: dict) -> str:
    """The part of a request that belongs to this turn: its user message, and what the owner added meanwhile."""
    return "\n".join(export.split(r["messages"])[0])


def old_text(r: dict) -> str:
    return "\n".join(export.split(r["messages"])[1])


def count_new(requests: list[dict], what: str, *, ok: bool = True) -> int:
    """In how many turns that went well `what` was newly attached (a turn's later requests are not counted again)."""
    turns = set()
    for r in requests:
        now, old = export.split(r["messages"])
        if what in "\n".join(now) and (r["ok"] or not ok) and r["reply"]:
            turns.add((len(old), now[0]))
    return len(turns)


def day(at: float) -> str:
    d = datetime.fromtimestamp(at, SCHOOL_TZ)
    return f"{d.month} 月 {d.day} 日"


def plain(text: str) -> str:
    return re.sub(r"\s+", " ", text)
