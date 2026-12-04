import re
from datetime import UTC, datetime

import pytest

from school.calendar import (
    backoff_ms,
    break_text,
    fmt_time,
    is_school_day,
    maintenance_text,
    next_lesson,
    parse_time,
    school_midnight,
)

IN_TERM = {"state": "in_term", "openingDay": "2026-09-01", "breaks": [], "maintenance": None}


def utc(*a: int) -> datetime:
    return datetime(*a, tzinfo=UTC)


def test_next_lesson_defaults_today():
    # 19:00 in Beijing; the evening lesson is 20:00-20:30 Beijing = 12:00-12:30 UTC, doors 15 minutes before.
    w = next_lesson(utc(2026, 12, 5, 11, 0), "evening", IN_TERM)
    assert w is not None
    assert w.date == "2026-12-05"
    assert w.starts_at == utc(2026, 12, 5, 12, 0)
    assert w.ends_at == utc(2026, 12, 5, 12, 30)
    assert w.opens_at == utc(2026, 12, 5, 11, 45)


def test_next_lesson_includes_the_one_going_on_and_skips_finished():
    w = next_lesson(utc(2026, 12, 5, 12, 10), "evening", IN_TERM)
    assert w is not None and w.date == "2026-12-05"
    w = next_lesson(utc(2026, 12, 5, 12, 30), "evening", IN_TERM)
    assert w is not None and w.date == "2026-12-06"


def test_next_lesson_uses_calendar_slots_doors_and_weekend():
    cal = {
        **IN_TERM,
        "timezone": "Asia/Shanghai",
        "slots": {"morning": {"start": "09:00", "end": "09:40"}},
        "doorsOpenMinutesBefore": 5,
        "weekendStudy": False,
    }
    # 2026-12-05 is a Saturday: no school on the weekend, so Monday.
    w = next_lesson(utc(2026, 12, 4, 23, 0), "morning", cal)
    assert w is not None
    assert w.date == "2026-12-07"
    assert w.starts_at == utc(2026, 12, 7, 1, 0)
    assert w.opens_at == utc(2026, 12, 7, 0, 55)
    assert w.ends_at == utc(2026, 12, 7, 1, 40)


def test_end_before_start_means_next_day():
    cal = {**IN_TERM, "slots": {"evening": {"start": "23:50", "end": "00:20"}}}
    w = next_lesson(utc(2026, 12, 5, 0, 0), "evening", cal)
    assert w is not None
    assert w.ends_at.timestamp() - w.starts_at.timestamp() == 30 * 60


def test_unknown_timezone_falls_back_to_beijing():
    cal = {**IN_TERM, "timezone": "Not/AZone"}
    w = next_lesson(utc(2026, 12, 5, 11, 0), "evening", cal)
    assert w is not None and w.starts_at == utc(2026, 12, 5, 12, 0)


def test_breaks_and_not_started():
    cal = {**IN_TERM, "breaks": [{"from": "2026-12-05", "reopensOn": "2026-12-08", "name": "寒假"}]}
    assert not is_school_day("2026-12-05", cal)
    assert not is_school_day("2026-12-07", cal)
    assert is_school_day("2026-12-08", cal)
    w = next_lesson(utc(2026, 12, 5, 0, 0), "evening", cal)
    assert w is not None and w.date == "2026-12-08"

    open_ended = {**IN_TERM, "breaks": [{"from": "2026-12-05", "reopensOn": None, "name": "寒假"}]}
    assert next_lesson(utc(2026, 12, 5, 0, 0), "evening", open_ended) is None

    not_started = {"state": "not_started", "openingDay": None, "breaks": []}
    assert next_lesson(utc(2026, 12, 5, 0, 0), "evening", not_started) is None
    soon = {"state": "not_started", "openingDay": "2026-12-10", "breaks": []}
    w = next_lesson(utc(2026, 12, 5, 0, 0), "morning", soon)
    assert w is not None and w.date == "2026-12-10"


def test_break_text():
    assert break_text({"state": "not_started", "openingDay": "2027-03-01"}) == "还没开学，2027-03-01 开学。"
    assert break_text({"state": "not_started", "openingDay": None}) == "还没开学，开学时间另行通知。"
    assert (
        break_text({"state": "on_break", "breakName": "寒假", "reopensOn": "2027-02-20"})
        == "放寒假中，2027-02-20 开学。"
    )
    assert break_text({"state": "on_break", "breakName": None, "reopensOn": None}) == "放假中，开学时间另行通知。"
    assert break_text({"state": "in_term"}) == "近期没有课。"


def test_maintenance_text():
    now = utc(2026, 12, 5, 12, 0)
    assert maintenance_text({"message": "升级", "expectedBackAt": None}, now) == "学校在维护：升级"
    past = {"message": "升级", "expectedBackAt": "2026-12-05T11:00:00Z"}
    assert maintenance_text(past, now) == "学校在维护：升级（维护比预计的久，请稍候）"
    future = {"message": "升级", "expectedBackAt": "2026-12-05T13:00:00.000Z"}
    text = maintenance_text(future, now)
    assert text.startswith("学校在维护：升级（预计 ") and text.endswith(" 恢复）")
    assert fmt_time(utc(2026, 12, 5, 13, 0)) in text


def test_fmt_time_and_parse_time():
    assert re.fullmatch(r"\d{4}/\d{1,2}/\d{1,2} \d{2}:\d{2}:\d{2}", fmt_time(0))
    assert parse_time("2026-12-05T12:00:00Z") == utc(2026, 12, 5, 12).timestamp()
    assert parse_time("2026-12-05T20:00:00+08:00") == utc(2026, 12, 5, 12).timestamp()
    assert parse_time(None) is None
    assert parse_time("nonsense") is None


def test_school_midnight():
    assert school_midnight("2027-02-20", "Asia/Shanghai") == utc(2027, 2, 19, 16).timestamp()
    assert school_midnight("2027-02-20", None) == utc(2027, 2, 19, 16).timestamp()


@pytest.mark.parametrize(
    ("n", "rand", "expected"),
    [
        (1, 0.5, 2000),
        (2, 0.5, 4000),
        (3, 0.5, 8000),
        (10, 0.5, 60000),
        (1, 0.0, 1000),
        (10, 1.0, 90000),
        (0, 0.5, 2000),
    ],
)
def test_backoff_ms(n, rand, expected):
    assert backoff_ms(n, lambda: rand) == expected
