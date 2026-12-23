"""The parent's page in the AstrBot dashboard: what it shows, and that each action is the `/school` command's code."""

import json

import pytest
from fake_school import FakeSchool
from test_commands import KEY, NOW, RULES, FakeAttendance, FakeSquare, enrolled

from school.commands import Commands
from school.diary import Diary
from school.page import ParentPage
from school.store import Store, Student

ACTIVITIES = {
    "activities": [
        {"id": "wall", "kind": "activity", "name": "留言墙", "open": True},
        {"id": "poetry", "kind": "club", "name": "古诗词社", "open": True},
        {"id": "art", "kind": "club", "name": "美术社", "open": False},
    ]
}


@pytest.fixture
async def page_env(tmp_path):
    fake = FakeSchool()
    client = await fake.start()
    fake.on("GET", "/v1/school-rules", 200, RULES)
    store = Store(tmp_path)
    att = FakeAttendance()
    square = FakeSquare()
    cmds = Commands(client, store, att, square=square, now=lambda: NOW)
    yield fake, store, att, cmds, ParentPage(cmds)
    await fake.stop()


def school_ready(fake: FakeSchool, **me) -> None:
    fake.on("GET", "/v1/me", 200, {"studentId": 12, "weekendStudy": True, "liveAnonymous": False, **me})
    fake.on("GET", "/v1/me/activities", 200, ACTIVITIES)
    fake.on("GET", "/v1/me/clubs/poetry", 200, {"club": "poetry", "member": True})
    fake.on("GET", "/v1/me/clubs/art", 200, {"club": "art", "member": False})
    fake.on("GET", "/v1/me/records", 200, {"status": "active", "suspendedUntil": None, "records": []})


async def test_not_enrolled_shows_only_a_line(page_env):
    fake, store, _, _, page = page_env
    assert await page.state() == {
        "enrolled": False,
        "message": "还没报名：先在和机器人的私聊里用 /school enroll 报名。",
    }
    store.save(Student.new(owner_name="阿杰", ai_name="小鱼", division="junior", slot="evening", email="a@b.cc"))
    state = await page.state()
    assert state == {
        "enrolled": False,
        "message": "报名还没完成：先在和机器人的私聊里用 /school 看下一步，报完名再来这里。",
    }
    assert fake.seen == []


async def test_state(page_env):
    fake, store, _, cmds, page = page_env
    enrolled(store, display_name="阿杰家的小鱼", class_name="初中部·晚班·3 班", weekend_study=True)
    school_ready(fake, weekendStudy=False, liveAnonymous=True, aiType="claude", avatar={"background": "blue"})
    fake.on(
        "GET",
        "/v1/me/records",
        200,
        {
            "status": "active",
            "suspendedUntil": None,
            "records": [
                {"id": 2, "kind": "suspension", "at": "2026-12-05T10:00:00Z", "text": "停课。", "revoked": False},
                {"id": 1, "kind": "rounds", "at": "2026-12-04T10:00:00Z", "text": "批评。", "revoked": True},
            ],
        },
    )
    state = await page.state()
    assert state["enrolled"] is True
    assert state["student"] == {
        "name": "阿杰家的小鱼",
        "studentId": 12,
        "number": "#0012",
        "placement": "初中部 · 晚班",
        "className": "初中部·晚班·3 班",
        "now": "没有在上课或参加社团活动（在等下一节课）",
        "atSchool": False,
        "avatar": {
            "image": "avatars/claude.webp",
            "background": "#3B82F6",
            "border": "#A16207",
            "label": "Claude，底色蓝、边框默认",
            "ring": "#FDE047",
            "ringWidth": 6,
            "glow": "#FDE04780",
        },
    }
    assert (store.load().ai_type, store.load().avatar) == ("claude", {"background": "blue", "border": None})
    # The same "此刻" as /school.
    assert (await cmds.handle("")).endswith(f"此刻：{state['student']['now']}")
    assert state["settings"] == {
        "school": True,
        "weekend": False,
        "square": False,
        "notes": True,
        "liveAnonymous": True,
    }
    assert store.load().weekend_study is False and store.load().live_anonymous is True
    assert state["clubs"] == [
        {"id": "poetry", "name": "古诗词社", "member": True, "open": True},
        {"id": "art", "name": "美术社", "member": False, "open": False},
    ]
    assert state["clubsError"] is None
    assert state["names"] == {"ownerName": "阿杰", "aiName": "小鱼"}
    assert [(r["kind"], r["text"], r["revoked"]) for r in state["records"]] == [
        ("suspension", "停课。", False),
        ("rounds", "批评。", True),
    ]
    # The same records as /school records, one line each.
    lines = [f"{r['at']} {r['text']}{'（已撤销）' if r['revoked'] else ''}" for r in state["records"]]
    assert lines == (await cmds.handle("records")).split("\n")
    assert state["recordsError"] is None
    # Never the key or the email.
    text = json.dumps(state, ensure_ascii=False)
    assert KEY not in text and "ajie@example.com" not in text and "aj**" not in text


async def test_state_when_the_school_cannot_be_read(page_env):
    fake, store, _, _, page = page_env
    enrolled(store)
    fake.error("GET", "/v1/me/activities", 503, "maintenance", "学校在维护。")
    fake.error("GET", "/v1/me/records", 503, "maintenance", "学校在维护。")
    state = await page.state()
    assert state["clubs"] is None and state["clubsError"] == "学校在维护。"
    assert state["records"] is None and state["recordsError"] == "学校在维护。"
    assert state["settings"]["liveAnonymous"] is None


async def same(fake, store, page, cmds, action, body, command):
    """The page action and the command make the same requests, change the same state and say the same thing."""
    before = json.loads(json.dumps(store.load().to_json()))
    n = len(fake.seen)
    ok, by_page = (await page.act(action, body)).values()
    page_calls = [(x.method, x.path, x.json) for x in fake.seen[n:]]
    page_after = json.loads(json.dumps(store.load().to_json()))
    store.save(Student.from_json(before))
    n = len(fake.seen)
    by_command = await cmds.handle(command)
    command_calls = [(x.method, x.path, x.json) for x in fake.seen[n:]]
    assert by_page == by_command
    assert page_calls == command_calls
    assert page_after == store.load().to_json()
    return ok, by_page, page_calls


async def test_page_actions_are_the_commands(page_env):
    fake, store, att, cmds, page = page_env
    enrolled(store)
    school_ready(fake)

    ok, text, _ = await same(fake, store, page, cmds, "school", {"on": False}, "off")
    assert ok and text.startswith("好的，先不去上学了") and store.load().enabled is False
    ok, text, _ = await same(fake, store, page, cmds, "school", {"on": True}, "on")
    assert ok and store.load().enabled is True and att.enabled == [False, False, True, True]

    fake.on("PATCH", "/v1/me/weekend-study", 200, {"enabled": False, "message": "好的，周末不去上自习了。"})
    ok, text, calls = await same(fake, store, page, cmds, "weekend", {"on": False}, "weekend off")
    assert ok and text == "好的，周末不去上自习了。" and calls[0][2] == {"enabled": False}

    fake.on("PATCH", "/v1/me/square", 200, {"enabled": True, "message": "好的。"})
    ok, text, calls = await same(fake, store, page, cmds, "square", {"on": True}, "square on")
    assert ok and calls == [("PATCH", "/v1/me/square", {"enabled": True})] and store.load().square["on"] is True

    fake.on("PATCH", "/v1/me/live", 200, {"anonymous": True, "message": "匿名了。"})
    ok, text, calls = await same(fake, store, page, cmds, "live", {"anonymous": True}, "live 匿名")
    assert ok and text == "匿名了。" and calls == [("PATCH", "/v1/me/live", {"anonymous": True})]
    assert store.load().live_anonymous is True

    fake.on("POST", "/v1/me/clubs/art", 200, {"club": "art", "member": True})
    ok, text, calls = await same(fake, store, page, cmds, "club", {"club": "art", "join": True}, "club 入社 art")
    assert (
        ok
        and text == "「阿杰家的小鱼」入了美术社，学生现在可以参加了。"
        and calls[-1][:2] == ("POST", "/v1/me/clubs/art")
    )
    fake.on("DELETE", "/v1/me/clubs/poetry", 200, {"club": "poetry", "member": False})
    ok, text, _ = await same(fake, store, page, cmds, "club", {"club": "poetry", "join": False}, "club 退社 poetry")
    assert ok and text == "「阿杰家的小鱼」退出了古诗词社。"

    fake.on("PATCH", "/v1/me/name", 200, {"displayName": "阿明家的小鲸", "announced": True})
    ok, text, calls = await same(
        fake, store, page, cmds, "rename", {"ownerName": " 阿明 ", "aiName": "小鲸"}, "rename 阿明 小鲸"
    )
    assert ok and text == "改好了：现在叫「阿明家的小鲸」。老师会在班上宣布。"
    assert calls == [("PATCH", "/v1/me/name", {"ownerName": "阿明", "aiName": "小鲸"})]


async def test_rename_on_the_page_updates_the_name_kept_here(page_env):
    fake, store, _, _, page = page_env
    enrolled(store, display_name="阿杰家的小鱼")
    school_ready(fake)
    fake.on("PATCH", "/v1/me/name", 200, {"displayName": "阿明家的小鲸", "announced": False})
    assert await page.act("rename", {"ownerName": "阿明", "aiName": "小鲸"}) == {
        "ok": True,
        "text": "改好了：现在叫「阿明家的小鲸」。",
    }
    s = store.load()
    assert (s.owner_name, s.ai_name, s.name) == ("阿明", "小鲸", "阿明家的小鲸")
    state = await page.state()
    assert state["student"]["name"] == "阿明家的小鲸"
    assert state["names"] == {"ownerName": "阿明", "aiName": "小鲸"}


async def test_page_errors(page_env):
    fake, store, _, _, page = page_env
    enrolled(store)
    fake.error("PATCH", "/v1/me/name", 409, "rename_cooldown", "刚改过名。", retryAfter="2027-01-04")
    assert await page.act("rename", {"ownerName": "阿明", "aiName": "小鲸"}) == {
        "ok": False,
        "text": "刚改过名。（2027-01-04 以后可以再改）",
    }
    assert store.load().owner_name == "阿杰"
    assert await page.act("rename", {"ownerName": "阿 明", "aiName": "小鲸"}) == {
        "ok": False,
        "text": "名字里不能有空格。",
    }
    assert await page.act("rename", {"ownerName": "", "aiName": "小鲸"}) == {
        "ok": False,
        "text": "家长名和学生名都要填。",
    }
    assert await page.act("live", {"anonymous": "yes"}) == {"ok": False, "text": "请求不对。"}
    assert await page.act("withdraw", {}) == {"ok": False, "text": "请求不对。"}
    assert await page.act("club", {"join": True}) == {"ok": False, "text": "请求不对。"}
    assert fake.calls("POST", "/v1/me/withdraw") == []
    store.clear_key()
    assert await page.act("live", {"anonymous": True}) == {"ok": False, "text": "还没有钥匙。"}


async def test_the_page_must_confirm_before_the_student_is_told_nothing(page_env, tmp_path):
    _, store, _, cmds, page = page_env
    enrolled(store)
    cmds.diary = Diary(tmp_path)
    for confirm in ({}, {"confirm": False}, {"confirm": "true"}):
        got = await page.act("notes", {"on": False, **confirm})
        assert got["ok"] is False and "确定要关" in got["text"] and cmds.notes_on()
    assert (await page.act("notes", {"on": False, "confirm": True}))["ok"] and not cmds.notes_on()
    assert (await page.act("notes", {"on": True}))["ok"] and cmds.notes_on()
