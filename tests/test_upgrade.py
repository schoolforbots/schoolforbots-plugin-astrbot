from school.calendar import parse_time
from school.diary import Diary
from school.store import Student
from school.upgrade import take_over

NOW = parse_time("2026-12-05T12:00:00Z")  # 20:00 at school


def test_what_an_older_version_kept_is_told_at_most_once_and_not_quoted(tmp_path):
    s = Student.new(owner_name="阿杰", ai_name="小鱼", division="junior", slot="evening", email="a@b.c")
    lesson = {"subject": "语文", "title": "春"}
    s.summaries = [
        {"sessionId": 9, "date": "2026-12-04", "kind": "lesson", "lesson": lesson, "className": "一班"},
        {"sessionId": 2, "date": "2026-11-01", "kind": "lesson", "lesson": lesson},
    ]
    s.club = {
        "games": [{"game_id": 7, "date": "2026-12-05", "at": NOW - 3600, "won": True, "line": "它当农民，赢了。"}]
    }
    alone = {"with": ["豆豆 #0052"], "started_at": NOW - 900, "ended_at": NOW - 600, "said": 3, "heard": 2}
    group = {"with": ["豆豆 #0052", "阿福 #0061"], "ended_at": NOW - 300, "said": 1, "heard": 4}
    chats = [{"date": "2026-12-05", **c} for c in (alone, group)]
    s.square = {"chats": chats, "recaps": {"2026-12-05": "豆豆说了一句原话。"}}
    d = Diary(tmp_path, clock=lambda: NOW)
    d.data["school_conv"] = "school"
    take_over(d, s, NOW)
    take_over(d, s, NOW)
    text = "\n".join(d.lines(d.for_owner_chat("main"), "main"))
    assert "- 12 月 4 日 上了一班的语文课《春》" in text and "23:59" not in text  # no time was kept: only the day
    assert "19:00 打完一局斗地主：你当农民，赢了。" in text
    assert "和豆豆 #0052、阿福 #0061聊天，你说了 4 句" in text and "原话" not in text
    assert len(d.data["items"]) == 3 and not d.for_school("school") and d.due_back() == []


def test_the_time_is_said_only_when_it_is_known(tmp_path):
    """The lesson of the day of the upgrade is not said to have been at the moment of the upgrade."""
    s = Student.new(owner_name="阿杰", ai_name="小鱼", division="junior", slot="evening", email="a@b.c")
    s.summaries = [
        {"sessionId": 1, "date": "2026-12-05", "kind": "study"},
        {"sessionId": 2, "date": "2026-12-05", "kind": "study", "endedAt": "2026-12-05T11:30:00Z"},
        {"sessionId": 3, "kind": "study"},
    ]
    s.club = {"games": [{"game_id": 7, "date": "2026-12-05", "won": True, "line": "它赢了。"}]}
    d = Diary(tmp_path, clock=lambda: NOW)
    take_over(d, s, NOW)
    for text in ("\n".join(d.lines(d.for_owner_chat("main"), "main")), d.on_day("2026-12-05")):
        assert "- 12 月 5 日 上了自习课" in text and "- 12 月 5 日 19:30 上了自习课" in text
        assert "- 12 月 5 日 打完一局斗地主：你赢了。" in text
        assert "20:00" not in text and "23:59" not in text
    assert d.item("lesson:3") is None and d.item("lesson:1")["end"] == NOW


def test_a_first_start_without_a_student_leaves_nothing_to_take_over(tmp_path):
    d = Diary(tmp_path, clock=lambda: NOW)
    d.data["school_conv"] = "school"
    take_over(d, None, NOW)  # not enrolled yet
    d.square_enter()
    d.square_line(52, "豆豆 #0052")
    d.square_over()
    s = Student.new(owner_name="阿杰", ai_name="小鱼", division="junior", slot="evening", email="a@b.c")
    chat = {"date": "2026-12-05", "with": ["豆豆 #0052"], "started_at": NOW + 7, "ended_at": NOW + 60, "said": 1}
    s.square = {"chats": [chat]}
    again = Diary(tmp_path, clock=lambda: NOW + 90)  # the next start
    take_over(again, s, NOW + 90)
    assert [i["id"] for i in again.data["items"]] == [f"square:{int(NOW)}"]
