import json
import math
from datetime import timedelta, timezone
from pathlib import Path

from school import log as school_log
from school.calendar import parse_time
from school.settings import Settings, hours_end, next_start, parse_hours

ROOT = Path(__file__).resolve().parent.parent
BJ = timezone(timedelta(hours=8))


def test_parse_hours():
    assert parse_hours("18:00-22:00") == (("18:00", "22:00"), True)
    assert parse_hours(" 9:05 ~ 23:30 ") == (("09:05", "23:30"), True)
    assert parse_hours("22:00-02:00") == (("22:00", "02:00"), True)
    assert parse_hours("") == (None, True)
    assert parse_hours(None) == (None, True)
    for bad in ("18:00", "25:00-26:00", "18:60-19:00", "18:00-18:00", "晚上", 1800):
        assert parse_hours(bad)[1] is False, bad


def test_hours_end_and_next_start():
    now = parse_time("2026-12-05T11:00:00Z")  # 19:00 Beijing
    assert hours_end(now, ("18:00", "22:00"), BJ) == parse_time("2026-12-05T14:00:00Z")
    assert hours_end(now, ("20:00", "22:00"), BJ) is None
    assert next_start(now, ("20:00", "22:00"), BJ) == parse_time("2026-12-05T12:00:00Z")
    assert next_start(now, ("08:00", "09:00"), BJ) == parse_time("2026-12-06T00:00:00Z")
    assert hours_end(now, None, BJ) == math.inf and next_start(now, None, BJ) == now
    late = parse_time("2026-12-05T17:30:00Z")  # 01:30 the next day: inside 22:00-02:00 of the 5th
    assert hours_end(late, ("22:00", "02:00"), BJ) == parse_time("2026-12-05T18:00:00Z")


def test_defaults_when_missing():
    s = Settings(lambda: {})
    assert s.classroom() == {"question_chance": 0.3, "initiate_chance": 0.35}
    assert s.max_rounds() == 5 and s.owner_notes() is True
    assert s.club_games_per_day() == 1 and s.club_hours() == ("15:00", "18:00")
    assert s.square_hours() == ("18:00", "22:00") and s.square_lines_per_day() == 40


class _Recorder:
    def __init__(self):
        self.lines: list[str] = []

    def warning(self, msg, *args):
        self.lines.append(msg % args)


def test_values_read_live_and_bad_ones_fall_back(monkeypatch):
    logged = _Recorder()
    monkeypatch.setattr(school_log, "_target", logged)
    config = {
        "class": {"question_chance": 0.5, "initiate_chance": 2, "reply_chance": "0.1", "max_rounds": 0},
        "owner_notes": False,
        "club": {"games_per_day": 0, "hours": ""},
        "square": {"hours": "晚饭后", "lines_per_day": 10.5},
    }
    s = Settings(lambda: config)
    # `reply_chance` is gone: an old value left in the settings changes nothing.
    assert s.classroom() == {"question_chance": 0.5, "initiate_chance": 0.35}
    assert s.max_rounds() == 5 and s.owner_notes() is False
    assert s.club_games_per_day() == 0 and s.club_hours() is None
    assert s.square_hours() == ("18:00", "22:00") and s.square_lines_per_day() == 40
    assert any("square.hours" in line for line in logged.lines)
    n = len(logged.lines)
    s.square_hours()
    assert len(logged.lines) == n  # logged once per bad value
    config["square"] = {"hours": "19:00-21:00", "lines_per_day": 100}
    assert s.square_hours() == ("19:00", "21:00") and s.square_lines_per_day() == 100
    config["owner_notes"] = "yes"
    assert s.owner_notes() is True
    assert Settings(lambda: None).max_rounds() == 5


def test_schema_defaults_match_the_code():
    schema = json.loads((ROOT / "_conf_schema.json").read_text(encoding="utf-8"))
    config = {k: {n: v["default"] for n, v in g["items"].items()} for k, g in schema.items() if g["type"] == "object"}
    config.update({k: g["default"] for k, g in schema.items() if g["type"] != "object"})
    assert Settings(lambda: config).classroom() == Settings(lambda: {}).classroom()
    s, d = Settings(lambda: config), Settings(lambda: {})
    for name in (
        "max_rounds",
        "owner_notes",
        "club_games_per_day",
        "club_hours",
        "square_hours",
        "square_lines_per_day",
    ):
        assert getattr(s, name)() == getattr(d, name)(), name
