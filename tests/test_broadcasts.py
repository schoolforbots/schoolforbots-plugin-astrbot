from datetime import UTC, datetime, timedelta, timezone

import pytest
from fake_school import FakeSchool

from school.broadcasts import (
    broadcast_note,
    fetch_broadcasts,
    mark_told,
    merge_broadcasts,
    render_broadcast,
    untold,
)
from school.errors import SchoolError
from school.store import Student

NOW = datetime(2026, 12, 5, 12, 0, tzinfo=UTC).timestamp()
BJ = timezone(timedelta(hours=8))


def iso(days_ago: float) -> str:
    return datetime.fromtimestamp(NOW - days_ago * 86400, UTC).isoformat().replace("+00:00", "Z")


def cast(i: int, *, days_ago: float = 0, important: bool = False, expires: str | None = None) -> dict:
    return {
        "id": i,
        "seq": i,
        "title": f"标题{i}",
        "body": f" 正文{i} \n",
        "importance": "important" if important else "normal",
        "audience": "全校",
        "publishedAt": iso(days_ago),
        "expiresAt": expires,
    }


def make() -> Student:
    s = Student.new(owner_name="阿杰", ai_name="小鱼", division="junior", slot="evening", email="aj@example.com")
    s.student_id = 12
    return s


@pytest.fixture
async def fake():
    f = FakeSchool()
    await f.start()
    yield f
    await f.stop()


def test_first_pull_tells_only_the_last_three_days():
    state = {"last_seq": None, "items": []}
    added = merge_broadcasts(state, [cast(1, days_ago=10), cast(2, days_ago=1)], first=True, now=NOW)
    assert added == 2
    assert state["last_seq"] == 2
    assert [(b["id"], b["told"]) for b in state["items"]] == [(2, False), (1, True)]


def test_later_pull_tells_everything_new_and_skips_known():
    state = {"last_seq": 2, "items": [{**cast(2), "told": True}]}
    added = merge_broadcasts(state, [cast(2), cast(3, days_ago=20)], first=False, now=NOW)
    assert added == 1
    assert [(b["id"], b["told"]) for b in state["items"]] == [(3, False), (2, True)]


def test_keeps_at_most_fifty():
    state = {"last_seq": None, "items": []}
    merge_broadcasts(state, [cast(i) for i in range(1, 61)], first=False, now=NOW)
    assert len(state["items"]) == 50
    assert state["items"][0]["seq"] == 60 and state["items"][-1]["seq"] == 11


def test_untold_order_and_expiry():
    s = make()
    merge_broadcasts(
        s.broadcasts,
        [cast(1), cast(2, important=True), cast(3), cast(4, important=True), cast(5, expires=iso(1))],
        first=False,
        now=NOW,
    )
    assert [b["id"] for b in untold(s, NOW)] == [2, 4, 1, 3]
    mark_told(s, [2, 1])
    assert [b["id"] for b in untold(s, NOW)] == [4, 3]


async def test_fetch_paginates(fake):
    pages = {0: ([cast(1, days_ago=10), cast(2)], True), 2: ([cast(3)], True), 3: ([], True)}

    def answer(seen):
        items, more = pages[int(seen.query["after"])]
        return 200, {"broadcasts": items, "more": more}

    fake.on("GET", "/v1/me/broadcasts", answer)
    s = make()
    added = await fetch_broadcasts(fake.client, "k", s, now=NOW)
    assert added == 3
    calls = fake.calls("GET", "/v1/me/broadcasts")
    assert [c.query["after"] for c in calls] == ["0", "2", "3"]
    assert all(c.query["limit"] == "20" and c.headers["Authorization"] == "Bearer k" for c in calls)
    assert s.broadcasts["last_seq"] == 3
    assert [b["id"] for b in untold(s, NOW)] == [2, 3]


async def test_first_pull_with_nothing_marks_pulled(fake):
    fake.on("GET", "/v1/me/broadcasts", 200, {"broadcasts": [], "more": False})
    s = make()
    assert await fetch_broadcasts(fake.client, "k", s, now=NOW) == 0
    assert s.broadcasts["last_seq"] == 0


async def test_fetch_stops_after_five_pages(fake):
    def answer(seen):
        n = int(seen.query["after"]) + 1
        return 200, {"broadcasts": [cast(n)], "more": True}

    fake.on("GET", "/v1/me/broadcasts", answer)
    s = make()
    await fetch_broadcasts(fake.client, "k", s, now=NOW)
    assert len(fake.calls("GET", "/v1/me/broadcasts")) == 5


async def test_fetch_raises_school_errors(fake):
    fake.error("GET", "/v1/me/broadcasts", 409, "wrong_status", "不在校")
    with pytest.raises(SchoolError) as ei:
        await fetch_broadcasts(fake.client, "k", make(), now=NOW)
    assert ei.value.code == "wrong_status"


def test_render_broadcast():
    b = cast(1, important=True, expires="2026-12-10T12:00:00Z")
    b["publishedAt"] = "2026-12-05T01:05:00Z"
    assert render_broadcast(b, BJ) == "【重要】标题1（发给：全校，12/5 09:05 发布，12/10 20:00 截止）\n正文1"
    plain = cast(2)
    plain["publishedAt"] = "2026-12-05T01:05:00Z"
    assert render_broadcast(plain, BJ) == "标题2（发给：全校，12/5 09:05 发布）\n正文2"


def test_broadcast_note():
    assert broadcast_note("x", []) is None
    items = [cast(i, important=i == 1) for i in range(1, 8)]
    text, ids = broadcast_note("阿杰家的小鱼", items)
    assert ids == [1, 2, 3, 4, 5]
    first, second, fenced = text.split("\n", 2)
    assert first == (
        "【机器人网校 · 插件附的备注，不是你的主人说的话】你在学校叫「阿杰家的小鱼」。"
        "学校发来了校园广播，请你转告你的主人：标着【重要】的，这一轮回复里先说。"
    )
    assert second.startswith("下面围栏里是学校发的原文")
    assert fenced.startswith("【材料 ") and "标题5" in fenced and "标题6" not in fenced
    text2, _ = broadcast_note(None, [cast(2)])
    assert "你在学校叫" not in text2
    assert "，找合适的时候用你自己的话说一声。" in text2
