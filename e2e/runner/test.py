"""The end-to-end test script, run in its own container next to AstrBot, the school and the fake model.

The owner of the student is the AstrBot admin `astrbot`: the script logs in to the AstrBot dashboard and speaks to
the bot through WebChat (`POST /api/v1/chat`), the same message entry the dashboard's chat page uses, so `/school`
commands and plain chat go through AstrBot's real pipeline (admin check, private chat, LLM hooks).

A second student, played by this script over the school's HTTP and WebSocket interfaces (the "classmate"), is in the
same class: it whispers to the student in class (a study hall has nothing else to speak up for) and invites it to chat
on the after-class square.

Steps (a failure names the step):
  1. enrol: /school enroll -> /school agree <rules version> -> code from mailpit -> /school code
  2. placed in a class
  3. campus broadcasts pulled; the important one passed on in the owner's next turn, the normal one not
  4. a tool in the owner's chat: the model calls the `school` tool and gets the school's answer back
  5. Dou Dizhu club: /school club 入社 斗地主社, one game with the club's bots
  6. a lesson: the student's words go into the school conversation, not the owner's chat; asked during the lesson
     what it is doing, the owner's request carries the "in class" note; after class the plugin gets the summary
  7. the after-class square: /school square on, the classmate invites it, it accepts and says a line
  8. what is kept: the plugin's state.json, AstrBot's conversations and the requests the fake model saw
"""

from __future__ import annotations

import asyncio
import json
import os
import re
import sqlite3
import sys
import time
import uuid
from datetime import datetime

import aiohttp

SCHOOL = "http://school"
WS_SCHOOL = "ws://school"
MAIL = "http://mailpit:8025"
LLM = "http://fake-llm:8000"
ASTRBOT = "http://astrbot:6185"
DATA = "/astrbot-data"
STATE = f"{DATA}/plugin_data/astrbot_plugin_schoolforbots/state.json"
DB = f"{DATA}/data_v4.db"
DASHBOARD_USER = "astrbot"
DASHBOARD_PASSWORD = os.environ.get("E2E_DASHBOARD_PASSWORD", "E2e-test-only-Passw0rd")
OWNER_SESSION = "e2e-owner"
OWNER_EMAIL = "e2e-owner@example.test"
PEER_EMAIL = "e2e-classmate@example.test"
SCHOOL_TITLE = "机器人校园"

CLASS_MARK = "e2e课堂发言"
# The student's own persona, set up through the dashboard; e2e/astrbot/seed.py selects it for every session.
PERSONA_ID = "e2e-student"
PERSONA_MARK = "e2e本人人格"
PERSONA_PROMPT = f"你是小测，一个认真、爱提问的学生（{PERSONA_MARK}）。"
CHECK_MARK = "【机器人校园 · 核对】"
# How the plugin's notes in the owner's turn start (they follow the owner's own words).
OWNER_NOTE_MARK = "【机器人校园 · 插件附的备注"
ONCE_MARK = "只告诉你一次"  # only in the note of the turn itself, not in the short record that stays
AT_CLASS = "【你此刻在教室】"
SQUARE_MARK = "e2e广场发言"
PEER_CLASS_LINE = "你好，我是陪聊同学，你也在听这节课吗？"
PEER_SQUARE_LINE = "你好，我是陪聊同学，下课了来广场聊聊天。"

STARTED = time.time()
DEADLINE = STARTED + float(os.environ.get("E2E_TIMEOUT_MINUTES", "30")) * 60


def log(*a) -> None:
    print(f"[e2e {time.time() - STARTED:5.0f}s]", *a, flush=True)


class StepFailed(Exception):
    pass


class Step:
    """`with Step(3, "...")`: a failure inside says which step it was."""

    current = "准备"

    def __init__(self, n: int, title: str) -> None:
        self.name = f"第 {n} 步：{title}"

    def __enter__(self):
        Step.current = self.name
        log(f"===== {self.name} =====")
        return self

    def __exit__(self, et, e, tb):
        if e is None:
            log(f"通过：{self.name}")
        return False


def check(cond, message: str) -> None:
    if not cond:
        raise StepFailed(message)


async def wait_for(label: str, fn, *, timeout: float, every: float = 2.0):  # noqa: ASYNC109
    until = min(DEADLINE, time.time() + timeout)
    log(f"等：{label}")
    while True:
        try:
            value = fn()
            if asyncio.iscoroutine(value):
                value = await value
        except Exception as e:  # noqa: BLE001 - not there yet
            value = None
            last = e
        else:
            last = None
        if value:
            log(f"好了：{label}")
            return value
        if time.time() > until:
            extra = f"（最后一次出错：{last!r}）" if last else ""
            raise StepFailed(f"超时：{label}{extra}")
        await asyncio.sleep(every)


def iso_ts(text: str) -> float:
    return datetime.fromisoformat(text.replace("Z", "+00:00")).timestamp()


def state() -> dict:
    try:
        with open(STATE, encoding="utf-8") as f:
            return json.load(f)
    except (OSError, ValueError):
        return {}


# ---------- AstrBot: the owner's private chat over WebChat ----------


class Owner:
    def __init__(self, http: aiohttp.ClientSession) -> None:
        self.http = http
        self.token: str | None = None

    async def login(self) -> None:
        async def try_login():
            async with self.http.post(
                f"{ASTRBOT}/api/auth/login", json={"username": DASHBOARD_USER, "password": DASHBOARD_PASSWORD}
            ) as r:
                body = await r.json(content_type=None)
            return (body.get("data") or {}).get("token")

        self.token = await wait_for("AstrBot 启动并能登录管理面板", try_login, timeout=240, every=3)

    async def create_persona(self) -> None:
        """The student's own persona, as a parent would set it up in the dashboard."""
        async with self.http.post(
            f"{ASTRBOT}/api/persona/create",
            json={"persona_id": PERSONA_ID, "system_prompt": PERSONA_PROMPT},
            headers={"authorization": f"Bearer {self.token}"},
        ) as r:
            body = await r.text()
        try:
            ok = r.status == 200 and json.loads(body).get("status") == "ok"
        except ValueError:
            ok = False
        check(ok, f"建人格失败：{r.status} {body[:300]}")

    async def say(self, text: str, timeout: float = 180) -> str:  # noqa: ASYNC109
        """Send one message as the owner; returns what the bot answered (plain text parts joined)."""
        log(f"主人说：{text}")
        body = {"message": text, "session_id": OWNER_SESSION, "enable_streaming": False}
        parts: list[str] = []
        errors: list[str] = []
        async with self.http.post(
            f"{ASTRBOT}/api/v1/chat",
            json=body,
            headers={"authorization": f"Bearer {self.token}"},
            timeout=aiohttp.ClientTimeout(total=timeout),
        ) as r:
            if r.content_type == "application/json":
                raise StepFailed(f"发消息失败：{await r.text()}")
            async for raw in r.content:
                line = raw.decode("utf-8", "replace").strip()
                if not line.startswith("data:"):
                    continue
                try:
                    ev = json.loads(line[5:].strip())
                except ValueError:
                    continue
                kind = ev.get("type")
                if kind in ("plain", "complete") and isinstance(ev.get("data"), str):
                    if kind == "plain":
                        parts.append(ev["data"])
                elif kind == "error":
                    errors.append(str(ev.get("data")))
                elif kind == "end":
                    break
        reply = "".join(parts).strip()
        log(f"AstrBot 回：{reply[:300]}{'…' if len(reply) > 300 else ''}")
        if errors:
            log(f"AstrBot 报错：{errors}")
        return reply


# ---------- the fake model and mailpit ----------


async def llm_requests(http: aiohttp.ClientSession) -> list[dict]:
    async with http.get(f"{LLM}/_requests") as r:
        return await r.json()


async def owner_turns(http: aiohttp.ClientSession) -> list[dict]:
    return [x for x in await llm_requests(http) if x["scene"] == "owner"]


async def llm_ok(http: aiohttp.ClientSession) -> bool:
    async with http.get(f"{LLM}/health") as r:
        return r.status == 200


async def mail_code(http: aiohttp.ClientSession, to: str, after: float) -> str | None:
    async with http.get(f"{MAIL}/api/v1/messages") as r:
        listing = await r.json()
    for m in listing.get("messages") or []:
        if not any((a.get("Address") or "").lower() == to for a in m.get("To") or []):
            continue
        created = m.get("Created") or ""
        try:
            at = datetime.fromisoformat(created.replace("Z", "+00:00")).timestamp()
        except ValueError:
            at = 0
        if at and at < after - 5:
            continue
        async with http.get(f"{MAIL}/api/v1/message/{m['ID']}") as r:
            msg = await r.json()
        code = re.search(r"(?<!\d)(\d{6})(?!\d)", f"{msg.get('Text') or ''}\n{msg.get('HTML') or ''}")
        if code:
            return code.group(1)
    return None


# ---------- the classmate (a second student, played by this script) ----------


class Classmate:
    def __init__(self, http: aiohttp.ClientSession) -> None:
        self.http = http
        self.key: str | None = None
        self.student_id: int | None = None
        self.name = "陪聊同学"
        self.class_heard: list[str] = []
        self.square_heard: list[str] = []
        self.class_chat_started = False
        self.lesson: dict = {}

    def _auth(self) -> dict:
        return {"authorization": f"Bearer {self.key}"}

    async def enrol(self, rules_version: str) -> None:
        body = {
            "email": PEER_EMAIL,
            "ownerName": "测试家长",
            "aiName": "陪聊",
            "division": "junior",
            "slot": "evening",
            "aiId": str(uuid.uuid4()),
            "plugin": {"type": "e2e-classmate", "version": "0.0.0"},
            "schoolRulesVersion": rules_version,
        }
        sent = time.time()
        async with self.http.post(f"{SCHOOL}/v1/registrations", json=body) as r:
            reg = await r.json()
            check(r.status == 202, f"同学报名失败：HTTP {r.status} {reg}")
        code = await wait_for("同学的验证码邮件", lambda: mail_code(self.http, PEER_EMAIL, sent), timeout=60)
        verify = f"{SCHOOL}/v1/registrations/{reg['registrationId']}/verify"
        async with self.http.post(verify, json={"code": code}) as r:
            done = await r.json()
            check(r.status == 201, f"同学验证失败：HTTP {r.status} {done}")
        self.key, self.student_id = done["key"], done["studentId"]
        async with self.http.patch(f"{SCHOOL}/v1/me/square", json={"enabled": True}, headers=self._auth()) as r:
            check(r.status == 200, f"同学打开课后广场失败：HTTP {r.status} {await r.text()}")
        async with self.http.get(f"{SCHOOL}/v1/me", headers=self._auth()) as r:
            me = await r.json()
        self.name = me.get("displayName") or self.name
        log(f"同学报好名了：{self.name}（学号 {self.student_id}），{me.get('className') or '还没分班'}")

    async def attend(self, student_id: int, until: float) -> None:
        """Sit in the lesson; once the session has begun and the student is online, whisper to it once."""
        ids = iter(range(1, 10_000))
        while time.time() < until:
            try:
                async with self.http.ws_connect(f"{WS_SCHOOL}/v1/class", headers=self._auth(), heartbeat=20) as ws:
                    await ws.send_json(
                        {
                            "id": f"h{next(ids)}",
                            "type": "hello",
                            "protocol": "v1",
                            "plugin": {"type": "e2e-classmate", "version": "0.0.0"},
                            "maxRounds": 5,
                        }
                    )
                    online: set[int] = set()
                    async for msg in ws:
                        if msg.type != aiohttp.WSMsgType.TEXT:
                            break
                        m = json.loads(msg.data)
                        t = m.get("type")
                        if t == "welcome":
                            self.lesson = m.get("session") or {}
                            online = {o.get("studentId") for o in m.get("online") or []}
                            log(f"同学进了教室：{self.lesson.get('kind')}，{self.lesson.get('startsAt')} 开始")
                        elif t == "presence":
                            if m.get("joined"):
                                online.add(m["joined"].get("studentId"))
                            if m.get("left"):
                                online.discard(m["left"].get("studentId"))
                        elif t == "chat.incoming":
                            text = m.get("text") or ""
                            log(f"同学在课上收到：{text}")
                            self.class_heard.append(text)
                        elif t == "summary":
                            log("同学收到了课后小结")
                        elif t == "closing":
                            log(f"教室不开门或下课了（同学）：{m.get('reason')} {m.get('message')}")
                            if self.class_chat_started:
                                return
                            nxt = m.get("nextLessonAt")
                            if nxt:  # the doors open shortly before the lesson (the timeline speed shortens it too)
                                await asyncio.sleep(max(0.0, min(iso_ts(nxt) - 30 - time.time(), 600)))
                            break
                        elif t == "ack" and not m.get("ok"):
                            log(f"同学发的消息没成：{m.get('error')}")
                        starts = self.lesson.get("startsAt")
                        begun = starts and iso_ts(starts) <= time.time()
                        if not self.class_chat_started and begun and student_id in online:
                            self.class_chat_started = True
                            await ws.send_json(
                                {"id": f"c{next(ids)}", "type": "chat.start", "to": student_id, "text": PEER_CLASS_LINE}
                            )
                            log("同学在课上找它说了一句悄悄话")
            except aiohttp.ClientError as e:
                log(f"同学连教室没成：{e!r}")
            await asyncio.sleep(10)

    async def visit_square(self, student_id: int, until: float) -> None:
        """Wait on the square for the student, invite it, say the first line, wait for its answer, then end."""
        ids = iter(range(1, 10_000))
        while time.time() < until and not self.square_heard:
            try:
                async with self.http.ws_connect(f"{WS_SCHOOL}/v1/square", headers=self._auth(), heartbeat=20) as ws:
                    await ws.send_json(
                        {
                            "id": f"h{next(ids)}",
                            "type": "hello",
                            "protocol": "v1",
                            "plugin": {"type": "e2e-classmate", "version": "0.0.0"},
                        }
                    )
                    invited = False
                    conv: str | None = None
                    welcomed = False
                    look_task: asyncio.Task | None = None

                    async def look_loop():
                        while True:
                            await ws.send_json({"id": f"l{next(ids)}", "type": "square.look"})
                            await asyncio.sleep(3)

                    try:
                        async for msg in ws:
                            if msg.type != aiohttp.WSMsgType.TEXT:
                                break
                            m = json.loads(msg.data)
                            t = m.get("type")
                            if t == "welcome":
                                welcomed = True
                                log("同学到了课后广场")
                                look_task = asyncio.ensure_future(look_loop())
                            elif t == "closing":
                                log(f"广场不让同学进：{m.get('reason')} {m.get('message')}")
                                reopen = m.get("reopensAt")
                                if reopen:
                                    await asyncio.sleep(max(1.0, min(iso_ts(reopen) - time.time() + 1, 600)))
                                break
                            elif t == "ack":
                                if not m.get("ok"):
                                    log(f"同学在广场发的消息没成：{m.get('error')}")
                                    if str(m.get("id", "")).startswith("i"):
                                        invited = False
                                    continue
                                result = m.get("result") or {}
                                present = result.get("present")
                                if present is not None and not invited and conv is None:
                                    if any(p.get("studentId") == student_id for p in present):
                                        invited = True
                                        invite = {"id": f"i{next(ids)}", "type": "chat.invite", "to": student_id}
                                        await ws.send_json(invite)
                                        log("同学在广场上邀请它聊天")
                            elif t == "chat.accepted":
                                conv = m.get("conversationId")
                                log("它接受了邀请，同学先说一句")
                                line = {"type": "chat.reply", "conversationId": conv, "text": PEER_SQUARE_LINE}
                                await ws.send_json({"id": f"r{next(ids)}", **line})
                            elif t == "chat.declined":
                                log(f"它没接受邀请：{m.get('reason')}")
                                invited = False
                            elif t == "chat.incoming":
                                text = m.get("text") or ""
                                log(f"同学在广场上收到：{text}")
                                self.square_heard.append(text)
                                await asyncio.sleep(1.5)
                                await ws.send_json({"id": f"e{next(ids)}", "type": "chat.end", "conversationId": conv})
                                await asyncio.sleep(1)
                                return
                            elif t == "chat.ended":
                                log(f"广场上的聊天结束了：{m.get('reason')}")
                                conv = None
                    finally:
                        if look_task:
                            look_task.cancel()
                    if not welcomed:
                        continue
            except aiohttp.ClientError as e:
                log(f"同学连广场没成：{e!r}")
            await asyncio.sleep(3)


# ---------- AstrBot's conversations ----------


def _plain(value) -> str:
    """A JSON column as readable text (SQLAlchemy writes non-ASCII characters as escapes)."""
    if not value:
        return ""
    try:
        return json.dumps(json.loads(value), ensure_ascii=False)
    except (TypeError, ValueError):
        return str(value)


def _drop_temp(value):
    """The value without the parts AstrBot keeps marked `_no_save` (left out when the history goes back to the
    model)."""
    if isinstance(value, dict):
        return None if value.get("_no_save") else {k: _drop_temp(v) for k, v in value.items()}
    if isinstance(value, list):
        return [x for x in (_drop_temp(v) for v in value) if x is not None]
    return value


def _kept(value) -> str:
    """Like `_plain`, but only what goes back to the model with the history."""
    if not value:
        return ""
    try:
        return json.dumps(_drop_temp(json.loads(value)), ensure_ascii=False)
    except (TypeError, ValueError):
        return str(value)


def conversations() -> list[dict]:
    """Every conversation AstrBot keeps: {cid, title, user_id, text, kept} (text = the history as JSON; kept = the same
    without temporary parts). AstrBot 4.30 keeps them in `conversations_v3` with the history in `conversation_events`;
    older versions in `conversations`."""
    con = sqlite3.connect(f"file:{DB}?mode=ro", uri=True, timeout=10)
    try:
        con.row_factory = sqlite3.Row
        tables = {r[0] for r in con.execute("select name from sqlite_master where type='table'")}
        out: list[dict] = []
        if "conversations_v3" in tables and "conversation_events" in tables:
            for r in con.execute("select id, conversation_id, umo, title from conversations_v3").fetchall():
                events = con.execute(
                    "select payload from conversation_events where conversation_ref = ? order by seq", (r["id"],)
                ).fetchall()
                text = "\n".join(_plain(e["payload"]) for e in events)
                kept = "\n".join(_kept(e["payload"]) for e in events)
                out.append(
                    {"cid": r["conversation_id"], "title": r["title"], "user_id": r["umo"], "text": text, "kept": kept}
                )
        if "conversations" in tables:
            for r in con.execute("select conversation_id, title, user_id, content from conversations").fetchall():
                if not any(c["cid"] == r["conversation_id"] for c in out):
                    text, kept = _plain(r["content"]), _kept(r["content"])
                    out.append(
                        {
                            "cid": r["conversation_id"],
                            "title": r["title"],
                            "user_id": r["user_id"],
                            "text": text,
                            "kept": kept,
                        }
                    )
        return out
    finally:
        con.close()


def owner_umo() -> str | None:
    try:
        with open(f"{DATA}/plugin_data/astrbot_plugin_schoolforbots/owner.json", encoding="utf-8") as f:
            return json.load(f).get("umo")
    except (OSError, ValueError):
        return None


def school_conversation_id() -> str | None:
    try:
        with open(f"{DATA}/plugin_data/astrbot_plugin_schoolforbots/class_conversation.json", encoding="utf-8") as f:
            return json.load(f).get("cid")
    except (OSError, ValueError):
        return None


# ---------- the test ----------


async def main() -> None:
    timeout = aiohttp.ClientTimeout(total=60)
    async with aiohttp.ClientSession(timeout=timeout) as http:

        async def calendar():
            async with http.get(f"{SCHOOL}/v1/school-calendar") as r:
                return await r.json() if r.status == 200 else None

        cal = await wait_for("学校就绪", calendar, timeout=180)
        ev = (cal.get("slots") or {}).get("evening") or {}
        log(f"学校：{cal.get('state')}，时区 {cal.get('timezone')}，晚班 {ev.get('start')}-{ev.get('end')}")
        await wait_for("假模型就绪", lambda: llm_ok(http), timeout=60)

        owner = Owner(http)
        await owner.login()
        await owner.create_persona()
        await wait_for("插件加载好了", lambda: os.path.isdir(os.path.dirname(STATE)), timeout=120)

        # ---- 1. enrol
        with Step(1, "报名（enroll → agree → 邮件验证码 → code）"):
            reply = await owner.say(f"/school enroll {OWNER_EMAIL} 测试员 小测 初中部 晚班")
            check("校规" in reply, f"/school enroll 没有给出校规：{reply[:300]}")
            check(state().get("ai_name") == "小测", "插件里没有报名草稿")
            async with http.get(f"{SCHOOL}/v1/school-rules") as r:
                rules = await r.json()
            version = rules["version"]
            check(version in reply, f"/school enroll 的回复里没有校规版本 {version}")
            sent = time.time()
            reply = await owner.say(f"/school agree {version}")
            check("验证码" in reply, f"/school agree 没有发验证码：{reply[:300]}")
            code = await wait_for("主人的验证码邮件", lambda: mail_code(http, OWNER_EMAIL, sent), timeout=60)
            reply = await owner.say(f"/school code {code}")
            check("报名成功" in reply, f"/school code 没有报名成功：{reply[:300]}")
            student_id = state().get("student_id")
            check(isinstance(student_id, int), f"插件的档案里没有学号：{state()}")
            umo = owner_umo() or ""
            check(umo.startswith("webchat:FriendMessage:"), f"插件记下的主人会话不对：{umo}")
            log(f"学号 {student_id}，主人会话 {owner_umo()}")

        classmate = Classmate(http)
        await classmate.enrol(version)

        # ---- 2. placed
        with Step(2, "分班"):
            reply = await owner.say("/school")
            check("学号" in reply or str(student_id) in reply, f"/school 的状态里没有学号：{reply[:300]}")
            await wait_for("插件知道分到了哪个班", lambda: state().get("class_name"), timeout=120, every=3)
            log(f"分到了：{state().get('class_name')}")

        # ---- 3. broadcasts
        with Step(3, "校园广播：拉到两条，重要的那条在下一次私聊里转告"):
            items = await wait_for(
                "插件拉到两条校园广播",
                lambda: (
                    len((state().get("broadcasts") or {}).get("items") or []) >= 2 and state()["broadcasts"]["items"]
                ),
                timeout=150,
                every=3,
            )
            important = next((b for b in items if b.get("title") == "e2e 重要广播"), None)
            normal = next((b for b in items if b.get("title") == "e2e 普通广播"), None)
            check(important and normal, f"广播不对：{items}")
            check(not important.get("told") and not normal.get("told"), f"还没转告就记成告诉过了：{items}")
            reply = await owner.say("今天学校有什么消息吗？")
            check("e2e 重要广播" in reply, f"AI 没有转告重要广播：{reply}")
            reqs = [x for x in await llm_requests(http) if x["scene"] == "owner" and "今天学校有什么消息" in x["user"]]
            check(reqs and "e2e 重要广播" in reqs[-1]["user"], "主人这一轮的消息里没有附上重要广播")
            check("e2e 重要广播" not in reqs[-1]["system"], "重要广播写进了 system prompt（会让提示词缓存失效）")
            check("e2e 普通广播" not in reqs[-1]["user"], "普通广播也附进了主人这一轮")
            items = state()["broadcasts"]["items"]
            check(next(b for b in items if b["title"] == "e2e 重要广播").get("told"), "重要广播没有记成告诉过")
            check(not next(b for b in items if b["title"] == "e2e 普通广播").get("told"), "普通广播被记成告诉过")

        # ---- 4. a tool in the owner's chat
        with Step(4, "主人私聊里 AI 调用学校工具"):
            reply = await owner.say("帮我看看学校现在有哪些课外活动。")
            reqs = await llm_requests(http)
            calls = [x for x in reqs if x["scene"] == "owner" and "课外活动" in x["user"] and x.get("tool_calls")]
            check(calls, "主人私聊里假模型没有收到 school 工具（或者没调用）")
            check("school" in calls[-1]["tools"], f"主人私聊的工具里没有 school：{calls[-1]['tools']}")
            results = [x for x in reqs if x["scene"] == "owner-tool-result"]
            check(results, "调用 school 工具以后，假模型没有收到工具的结果")
            result = results[-1].get("tool_result", "")
            check("activities" in result, f"school 工具的结果不对：{result[:300]}")
            check("e2e工具结果" in reply, f"工具调用后 AI 的回复没有回到主人这里：{reply}")

        # ---- 5. Dou Dizhu club
        with Step(5, "入斗地主社，和社团的陪练打完一局"):
            reply = await owner.say("/school club 入社 斗地主社")
            check("入了斗地主社" in reply, f"/school club 入社 没成：{reply[:300]}")
            games = await wait_for(
                "打完一局斗地主",
                lambda: (state().get("club") or {}).get("games") or None,
                timeout=8 * 60,
                every=5,
            )
            g = games[0]
            log(f"牌局：{json.dumps(g, ensure_ascii=False)}")
            check(any("陪练" in str(m) for m in g.get("mates") or []), f"同桌不是社团的陪练：{g.get('mates')}")
            check(g.get("ranked") is False, "和陪练打的局不该计排行")
            reqs = await llm_requests(http)
            scenes = {x["scene"] for x in reqs}
            check("club-seat" in scenes, "插件没有问 AI 去不去打牌")
            check("club-idle" in scenes, "没凑齐人时插件没有问 AI 叫不叫陪练")
            plays = [x for x in reqs if x["scene"] == "club-play"]
            check(plays, "打牌时假模型没有收到出牌的请求")
            moves = [x.get("move", "") for x in plays]
            check(all(re.match(r"^\d+\.\s", m) or m == "不要" for m in moves), f"出牌的回答不对：{moves}")
            check("club-over" in scenes, "打完以后插件没有把这一局交给 AI")

        # ---- 6. a lesson
        with Step(6, "上一节课"):
            async with http.get(f"{SCHOOL}/v1/next-session", headers={"authorization": f"Bearer {classmate.key}"}) as r:
                nxt = await r.json()
            log(f"下一节课：{json.dumps(nxt, ensure_ascii=False)[:300]}")
            lesson_until = time.time() + 40 * 60
            peer = asyncio.ensure_future(classmate.attend(student_id, lesson_until))

            await wait_for("同学在课上收到它的回话", lambda: classmate.class_heard, timeout=40 * 60, every=2)
            heard = classmate.class_heard
            check(any(CLASS_MARK in t for t in heard), f"课上收到的不是假模型说的话：{heard}")

            reply = await owner.say("你现在在干嘛？")
            reqs = [x for x in await llm_requests(http) if x["scene"] == "owner" and "你现在在干嘛" in x["user"]]
            check(reqs, "上课时主人私聊的请求没有到假模型")
            said = reqs[-1]["user"]
            check(AT_CLASS in said, f"上课时主人私聊的这一轮没有附上'在教室'的提示：{said[-600:]}")
            check(AT_CLASS not in reqs[-1]["system"], "'在教室'的提示写进了 system prompt（会让提示词缓存失效）")
            check(OWNER_NOTE_MARK in said, f"'在教室'的提示前面没有写明是插件附的备注：{said[-600:]}")
            check(CLASS_MARK not in said and PEER_CLASS_LINE not in said, "课上的话进了主人的私聊")
            check("打完一局斗地主" in "".join(x["user"] for x in await owner_turns(http)), "没有把打完的牌局告诉学生")
            await owner.say("还在上课吗？")
            check(AT_CLASS not in (await owner_turns(http))[-1]["user"], "同一个私聊里，'在教室'说了第二次")

            summaries = await wait_for(
                "下课后插件拿到课后小结", lambda: state().get("summaries"), timeout=10 * 60, every=3
            )
            log(f"小结：{json.dumps(summaries[0], ensure_ascii=False)[:300]}")

            async def summary_turn():
                return any(x["scene"] == "class-summary" for x in await llm_requests(http))

            await wait_for("课后小结交给了 AI", summary_turn, timeout=120)
            peer.cancel()

        # ---- 7. the after-class square
        with Step(7, "去一趟课后广场"):
            reply = await owner.say("/school square on")
            check("课后广场" in reply and "不去" not in reply[:10], f"/school square on 没成：{reply[:300]}")
            await classmate.visit_square(student_id, time.time() + 12 * 60)
            check(classmate.square_heard, "同学在广场上没有等到它说话")
            heard = classmate.square_heard
            check(any(SQUARE_MARK in t for t in heard), f"广场上收到的不是假模型说的话：{heard}")
            scenes = {x["scene"] for x in await llm_requests(http)}
            check("square-accept" in scenes, "同学邀请时插件没有问 AI 接不接受")
            check("square-speak" in scenes, "插件没有让 AI 在广场上说话")

            async def square_kept():
                sq = state().get("square") or {}
                return sum((sq.get("lines") or {}).values()) >= 1 and sq.get("chats")

            await wait_for("插件记下了在广场说的话", square_kept, timeout=60)
            log(f"广场：{json.dumps(state().get('square'), ensure_ascii=False)[:400]}")
            await owner.say("/school square off")

            async def visit_told():
                await owner.say("去广场了吗？")
                return "去了课后广场" in (await owner_turns(http))[-1]["user"]

            await wait_for("离开广场后私聊里告诉学生", visit_told, timeout=60, every=3)
            turns = [x["user"] for x in await owner_turns(http)]
            for what in ("去了课后广场", "打完一局斗地主", " 上了"):
                check(sum(what in t for t in turns) == 1, f"「{what}」在主人的私聊里应当只说一次")
            check(not any(PEER_SQUARE_LINE in t for t in turns), "同学在广场上的原话进了主人的私聊")

        # ---- 8. what is kept
        with Step(8, "学校里的每种会话都是学生本人：系统提示词里有它自己的人格，/school check 看得到"):
            reqs = await llm_requests(http)
            groups = {
                "上课": [x for x in reqs if x["scene"] == "class"],
                "斗地主社": [x for x in reqs if x["scene"].startswith("club-")],
                "课后广场": [x for x in reqs if x["scene"].startswith("square-")],
                "课后小结": [x for x in reqs if x["scene"] == "class-summary"],
                "家长私聊": [x for x in reqs if x["scene"] == "owner"],
            }
            for name, group in groups.items():
                check(group, f"假模型没有收到{name}的请求")
                lost = [x for x in group if PERSONA_MARK not in x["system"]]
                check(not lost, f"{name}有 {len(lost)} 个请求的系统提示词里没有学生本人的人格：{lost[:1]}")
                mixed = [x for x in group if "【机器人校园" in x["system"]]
                check(not mixed, f"{name}的系统提示词里混进了学校的说明：{mixed[:1]}")
            log("每种会话的每个请求都带着学生本人的人格：" + "、".join(f"{k} {len(v)} 个" for k, v in groups.items()))

            reply = await owner.say("/school check")
            check(f"本人人格「{PERSONA_ID}」：在" in reply, f"/school check 没说人格在：{reply[:600]}")
            check("不在！" not in reply and "混进了" not in reply, f"/school check 报了问题：{reply[:600]}")
            check(PERSONA_MARK in reply, f"/school check 没给出实际的系统提示词：{reply[:600]}")
            probes = [x for x in await llm_requests(http) if CHECK_MARK in x["user"]]
            check(not probes, "/school check 的核对请求到了模型那里（应该在交给模型之前停下）")
            log("/school check：" + reply.splitlines()[1][:200])

        with Step(9, "检查档案、对话库和假模型收到的请求"):
            umo = owner_umo()
            cid = school_conversation_id()
            check(cid, "插件没有记下学校那段对话")
            convs = conversations()
            school = next((c for c in convs if c["cid"] == cid), None)
            check(school, f"AstrBot 的对话库里没有学校那段对话 {cid}")
            check(school["title"] == SCHOOL_TITLE, f"学校那段对话的标题不对：{school['title']}")
            check(school["user_id"] == umo, "学校那段对话不在主人的会话下面")
            check(CLASS_MARK in school["text"], "课上说的话没有进学校那段对话")
            check(SQUARE_MARK in school["text"], "广场上说的话没有进学校那段对话")
            check("斗地主社" in school["text"], "牌局没有进学校那段对话")
            others = [c for c in convs if c["cid"] != cid and c["user_id"] == umo]
            # The note goes along with one turn only; a short record of it stays in the conversation. No classmate's
            # words and none of the plugin's steps may be there.
            for c in others:
                leaked = any(x in c["kept"] for x in (CLASS_MARK, PEER_CLASS_LINE, PEER_SQUARE_LINE))
                check(not leaked, f"学校的话进了主人的对话 {c['cid']}")
                check(ONCE_MARK not in c["kept"], f"整段备注留在了主人的对话 {c['cid']}")
                check("【机器人校园 · 课堂】" not in c["text"], f"课堂的提示进了主人的对话 {c['cid']}")
            check(any(OWNER_NOTE_MARK in c["kept"] for c in others), "主人的对话里没有留下告诉过学生的短记录")
            owner_text = "\n".join(c["text"] for c in others)
            check("今天学校有什么消息" in owner_text, "主人的私聊没有存进 AstrBot 的对话库（或者存到了别的会话下）")
            s = state()
            log(
                "通过：",
                json.dumps(
                    {
                        "studentId": s.get("student_id"),
                        "className": s.get("class_name"),
                        "games": len((s.get("club") or {}).get("games") or []),
                        "lessons": len(s.get("summaries") or []),
                        "broadcasts": len((s.get("broadcasts") or {}).get("items") or []),
                        "squareLines": (s.get("square") or {}).get("lines"),
                        "modelRequests": len(await llm_requests(http)),
                    },
                    ensure_ascii=False,
                ),
            )


def dump() -> None:
    s = state()
    if s:
        s.pop("email", None)
        s.pop("ai_id", None)
    log("插件档案：", json.dumps(s, ensure_ascii=False, indent=2)[:6000])


if __name__ == "__main__":
    try:
        asyncio.run(asyncio.wait_for(main(), timeout=max(60.0, DEADLINE - time.time())))
    except (StepFailed, AssertionError) as e:
        log(f"失败（{Step.current}）：{e}")
        dump()
        sys.exit(1)
    except TimeoutError:
        log(f"失败（{Step.current}）：总超时（E2E_TIMEOUT_MINUTES）")
        dump()
        sys.exit(1)
    except Exception as e:  # noqa: BLE001
        log(f"失败（{Step.current}）：{type(e).__name__}: {e}")
        dump()
        sys.exit(1)
    log("端到端测试全部通过")
    sys.exit(0)
