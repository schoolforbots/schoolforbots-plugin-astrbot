"""What was written down while the environment ran, for the tester to read (`rig.py desk requests / chats / heard /
about`): by the pretend model, the pretend school and AstrBot itself, never by the plugin."""

from __future__ import annotations

import json
from datetime import UTC, datetime

import export
from kit import MODEL, PLUGIN, RIG, SCHOOL, SCHOOL_TZ, Failed, Instance, Rig, apart


def clock(at: float) -> str:
    d = datetime.fromtimestamp(at, SCHOOL_TZ)
    return f"{d:%H:%M:%S}.{d.microsecond // 100000}"


def place_of(scene: str) -> str | None:
    return next((p for p in ("class", "club", "square") if scene.startswith(p)), None)


async def requests(rig: Rig) -> list[dict]:
    """Every request so far, with the conversation it belongs to: `where` says it in words, `school` whether it is the
    student's school conversation (class, club and square are one conversation), `place` which of the three."""
    seen = await rig._get(f"{MODEL}/_requests")
    out: dict[str, dict] = {}
    for x in (rig.a, rig.b):
        turns, ours, begun = export.turns_of(x), x.school_cid(), {}
        chats = dict(x.sql("select conversation_id, umo from conversations_v3"))
        for r in seen:
            if r["student"] != x.student:
                continue
            turn = export.find_turn(turns, r)
            scene = export.scene_in(r, turn, begun)
            if turn:
                begun.setdefault(turn["turn"], scene)
            school = turn["cid"] == ours if turn else place_of(scene) is not None
            chat = str(chats.get(turn["cid"]) or "?").rsplit("!", 1)[-1] if turn else "?"
            now, _ = export.split(r["messages"])
            out[r["request"]] = {
                **r,
                "conversation": turn["cid"] if turn else None,
                "school": school,
                "place": place_of(scene) if school else None,
                "where": f"学校会话·{place_of(scene) or scene}" if school else f"家长私聊 {chat}",
                "new": "\n".join(now),
                "whole": "\n".join(m["text"] for m in r["messages"]),
            }
    return [out[r["request"]] for r in seen if r["request"] in out]


def came_to(r: dict) -> str:
    if r["replied"] is None:
        return "还没返回"
    how = {"error": "报错", "gone": "被停掉"}.get(r["finish"]) or ("正常返回" if r["ok"] else "空内容")
    return f"{how}，{r['replied'] - r['ts']:.1f} 秒"


async def show_requests(rig: Rig, args: list[str]) -> None:
    """[a|b] [r12 ...] [since=r12] [full] [json]: one line each; `full`: all of the content; `json`: for a script."""
    since = next((int(a[7:]) for a in args if a.startswith("since=r")), 0)
    named = {a for a in args if a[:1] == "r" and a[1:].isdigit()}
    who = {a for a in args if a in ("a", "b")} or {"a", "b"}
    left = [a for a in args if a not in named | who | {"full", "json"} and not a.startswith("since=r")]
    if left:
        raise Failed(f"看不懂：{' '.join(left)}")
    for r in await requests(rig):
        n = int(r["request"][1:])
        if r["student"] not in who or n < since or (named and r["request"] not in named):
            continue
        if "json" in args:
            print(json.dumps({k: v for k, v in r.items() if k not in ("new", "whole")}, ensure_ascii=False))
            continue
        said = "（用工具）" if r["finish"] == "tool_calls" else (r["reply"] or "").replace("\n", " ")
        head = f"{r['request']}  {clock(r['ts'])}  {r['student']}  {r['where']}  {r['scene']}  {came_to(r)}"
        if not named and "full" not in args:
            print(f"{head}  新附 {len(r['new'])} 字  回答：{said[:60]}")
            continue
        print(f"===== {head}")
        for m in r["messages"]:
            print(f"--- {m['role']}\n{m['text']}{'（用工具）' if m['tool'] else ''}")
        print(f"--- 回答\n{said}\n")


def private(x: Instance) -> list[dict]:
    """Everything that stands in the owner's private chats: {"at", "chat", "who", "text"}. What the plugin sends while
    the owner is being answered is put into that answer, and AstrBot keeps no record of it: `Instance.say` does."""
    out = []
    rows = x.sql("select user_id, sender_id, content, created_at from platform_message_history order by id")
    for chat, _, content, created in rows:
        content = json.loads(content) if isinstance(content, str) else content
        parts = content.get("message") if isinstance(content, dict) else content
        text = "".join(str(p.get("text") or "") for p in parts or [] if isinstance(p, dict))
        user = isinstance(content, dict) and content.get("type") == "user"
        at = datetime.fromisoformat(str(created)).replace(tzinfo=UTC).timestamp()
        answer, notice = (text, "") if user else apart(text)
        for who, what in (("家长" if user else "学生或命令", answer), ("插件", notice)):
            if what:
                out.append({"at": at, "chat": str(chat).rsplit("!", 1)[-1], "who": who, "text": what})
    if x._live_path.exists():
        for line in x._live_path.read_text(encoding="utf-8").splitlines():
            n = json.loads(line)
            at = datetime.fromisoformat(n["at"]).timestamp()
            out.append({"at": at, "chat": "（随回答一起来的）", "who": "插件", "text": n["text"]})
    return sorted(out, key=lambda m: m["at"])


async def show_chats(rig: Rig, args: list[str]) -> None:
    """[a|b] [json]"""
    for s in [a for a in args if a in ("a", "b")] or ["a", "b"]:
        for m in private(getattr(rig, s)):
            if "json" in args:
                print(json.dumps({"student": s, **m}, ensure_ascii=False))
            else:
                print(f"{clock(m['at'])}  {s}  {m['chat']}  {m['who']}：{m['text']}")


async def show_heard(rig: Rig, args: list[str]) -> None:
    """[a|b] [json]: every message the school got from a student (←) and sent to it (→), each with its time."""
    who = {a for a in args if a in ("a", "b")} or {"a", "b"}
    got = [{"way": "←", **x} for x in await rig._get(f"{SCHOOL}/_log")]
    gave = [{"way": "→", **x} for x in await rig._get(f"{SCHOOL}/_given")]
    for x in sorted(got + gave, key=lambda x: x["ts"]):
        if x["student"] not in who:
            continue
        if "json" in args:
            print(json.dumps(x, ensure_ascii=False))
            continue
        rest = {k: v for k, v in x.items() if k not in ("ts", "way", "student", "activity", "kind") and v is not None}
        what = f"{x['activity']}  {x['kind']}  {json.dumps(rest, ensure_ascii=False)}"
        print(f"{clock(x['ts'])}  {x['student']} {x['way']} {what}")


async def show_about(rig: Rig, args: list[str]) -> None:
    """The versions: of the plugin at every start of each instance, and of AstrBot."""
    for x in (rig.a, rig.b):
        await x.ready()
        async with x.http.get(f"{x.base}/api/stat/version", headers=await x._auth()) as r:
            host = ((await r.json(content_type=None)).get("data") or {}).get("version")
        print(f"实例 {x.student}：AstrBot {host}")
        for line in (RIG / f"starts-{x.student}.jsonl").read_text(encoding="utf-8").splitlines():
            s = json.loads(line)
            print(f"  {clock(s['at'])} 起：{PLUGIN} {s['version']}，提交 {s['commit']}")
