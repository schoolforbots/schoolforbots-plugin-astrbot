import pytest
from fake_school import FakeSchool

from school.store import Student
from school.timetable import FOOT, TimetableCache, render_timetable

TT = {
    "today": "2026-12-05",
    "lessonsPlannedThrough": "2026-12-08",
    "days": [
        {
            "date": "2026-12-05",
            "kind": "holiday",
            "holiday": {"reason": "weekend", "name": None},
            "slots": [],
            "divisions": [],
        },
        {
            "date": "2026-12-07",
            "kind": "lesson",
            "holiday": None,
            "slots": [
                {
                    "slot": "morning",
                    "startsAt": "2026-12-07T02:00:00Z",
                    "endsAt": "2026-12-07T02:30:00Z",
                    "doorsOpenAt": "2026-12-07T01:45:00Z",
                },
                {
                    "slot": "evening",
                    "startsAt": "2026-12-07T12:00:00Z",
                    "endsAt": "2026-12-07T12:30:00Z",
                    "doorsOpenAt": "2026-12-07T11:45:00Z",
                },
            ],
            "divisions": [
                {"division": "primary", "kind": "lesson", "subject": "语文", "title": "春晓"},
                {"division": "junior", "kind": "lesson", "subject": None, "title": None},
                {"division": "senior", "kind": "study", "subject": None, "title": None},
            ],
        },
        {
            "date": "2026-12-10",
            "kind": "lesson",
            "holiday": None,
            "slots": [],
            "divisions": [{"division": "junior", "kind": "lesson", "subject": None, "title": None}],
        },
        {"date": "2026-12-11", "kind": "holiday", "holiday": {"reason": "break", "name": "寒假"}},
        {"date": "2026-12-12", "kind": "holiday", "holiday": None},
    ],
}


def student(status: str | None = "active") -> Student:
    s = Student.new(owner_name="阿杰", ai_name="小鱼", division="junior", slot="evening", email="aj@example.com")
    s.status = status
    return s


def test_mine():
    text = render_timetable(TT, "Asia/Shanghai", student())
    assert text.split("\n") == [
        "「阿杰家的小鱼」的课程表（初中部 · 晚班）：",
        "12-05 周六：周末，不上课",
        "12-07 周一：还在准备，20:00-20:30（19:45 开门）",
        "12-10 周四：还没排课，",
        "12-11 周五：放假（寒假）",
        "12-12 周六：不上课",
        FOOT,
    ]


def test_mine_not_placed():
    assert render_timetable(TT, None, student("pending")).startswith(
        "「阿杰家的小鱼」的课程表（初中部 · 晚班，按报名时选的，还没分班）："
    )


def test_all():
    text = render_timetable(TT, "Asia/Shanghai", None)
    lines = text.split("\n")
    assert lines[0] == "全校的课程表（三个时段上同样的课，按学部分）："
    assert lines[2] == "12-07 周一：上午班 10:00-10:30，晚班 20:00-20:30"
    assert lines[3:6] == ["  小学部：语文《春晓》", "  初中部：还在准备", "  高中部：自习"]
    assert render_timetable(TT, "Asia/Shanghai", student(), all=True) == text


def test_unknown_timezone_falls_back_to_beijing():
    assert "20:00-20:30（19:45 开门）" in render_timetable(TT, "Not/AZone", student())


async def test_cache():
    fake = FakeSchool()
    await fake.start()
    try:
        fake.on("GET", "/v1/timetable", 200, TT)
        fake.on("GET", "/v1/school-calendar", 500, None)
        now = [1000.0]
        cache = TimetableCache(lambda: now[0])
        data, tz = await cache.get(fake.client)
        assert tz == "Asia/Shanghai" and data["today"] == "2026-12-05"
        assert fake.calls("GET", "/v1/timetable")[0].query == {"days": "14"}
        now[0] += 599
        await cache.get(fake.client)
        assert len(fake.calls("GET", "/v1/timetable")) == 1
        now[0] += 2
        fake.on("GET", "/v1/school-calendar", 200, {"timezone": "UTC"})
        _, tz = await cache.get(fake.client)
        assert tz == "UTC" and len(fake.calls("GET", "/v1/timetable")) == 2
    finally:
        await fake.stop()


@pytest.mark.parametrize("unused", [None])
def test_footer_constant(unused):
    assert FOOT == "审过的课在开门前还可能改，当天也可能改上自习，以当天开课时为准。"
