"""What was told where: `school/diary.py`. Samples with a number are the ones both plugins share."""

import json
from datetime import datetime, timedelta, timezone

import pytest

from school import diary as d
from school.diary import Diary

TZ = timezone(timedelta(hours=8))


def at(text):
    return datetime.fromisoformat(f"2026-12-{text}:00").replace(tzinfo=TZ).timestamp()


class Clock:
    def __init__(self, t):
        self.t = t

    def __call__(self):
        return self.t


@pytest.fixture
def book(tmp_path):
    clock = Clock(at("23T12:00"))
    b = Diary(tmp_path, clock=clock, tz=lambda: TZ)
    b.clock = clock
    b.data["school_conv"] = "school"
    return b


def again(b, tmp_path):
    """The same files after a restart."""
    n = Diary(tmp_path, clock=b.clock, tz=lambda: TZ)
    n.clock = b.clock
    return n


def lesson(b, n, end, conv="school"):
    return b.add(f"lesson:{n}", "lesson", start=end - 1800, end=end, conv=conv, facts={"what": f"语文课《第{n}课》"})


def game(b, n, end, result, conv="school"):
    line = {"win": "你当农民，赢了，+3 分。", "lose": "你当农民，输了，-3 分。", "void": "这局作废。"}[result]
    facts = {"result": result, "line": line, "mates": ["「豆豆 #0052」"]}
    return b.add(f"game:{n}", "game", start=None, end=end, conv=conv, facts=facts)


def tell(b, conv, turn="t1", ok=True):
    pack = b.for_owner_chat(conv)
    lines = b.lines(pack, conv)
    assert b.claim(conv, turn, pack.ids())
    b.finish(turn, ok)
    return lines


def test_each_thing_is_told_once_in_each_conversation(book, tmp_path):
    book.spoke("home", at("01T08:00"))
    book.spoke("other", at("01T08:00"))
    lesson(book, 1, at("22T19:30"))
    assert len(tell(book, "home")) == 1
    assert tell(book, "home", "t2") == []
    assert len(tell(book, "other", "t3")) == 1
    b = again(book, tmp_path)
    assert not b.for_owner_chat("home") and not b.for_owner_chat("other")


def test_a_failed_turn_releases_and_a_claim_keeps_others_away(book):
    book.spoke("home", at("01T08:00"))
    lesson(book, 1, at("22T19:30"))
    pack = book.for_owner_chat("home")
    assert book.claim("home", "t1", pack.ids())
    assert not book.for_owner_chat("home")  # taken by t1
    assert book.claimed_turns("home") == {"t1"}
    book.finish("t1", False)
    assert book.for_owner_chat("home").ids() == ["lesson:1"]


def test_nothing_is_attached_when_the_claim_cannot_be_written(book, monkeypatch):
    book.spoke("home", at("01T08:00"))
    lesson(book, 1, at("22T19:30"))

    def full(*a):
        raise OSError("disk full")

    monkeypatch.setattr(d, "_write_atomic", full)
    pack = book.for_owner_chat("home")
    assert book.claim("home", "t1", pack.ids(), [5]) is False
    assert book.for_owner_chat("home").ids() == ["lesson:1"] and book.cast_free(5)


def test_the_latest_five_in_detail_and_all_told(book):
    # 告知-1: 3 lessons, 12 games, 1 visit within 7 days
    book.spoke("home", at("01T08:00"))
    for n, end in ((1, "18T19:30"), (2, "19T19:30"), (3, "22T19:30")):
        lesson(book, n, at(end))["body"] = "讲了春天"
    for n in range(12):
        game(book, n, at("20T15:00") + n * 600 + (86400 if n > 7 else 0), "win" if n % 2 else "lose")
    facts = {"said": 2, "mates": []}
    book.add("square:1", "square", start=at("18T20:00"), end=at("18T20:30"), conv="school", facts=facts)
    pack = book.for_owner_chat("home")
    assert len(pack.items) == 16
    lines = book.lines(pack, "home")
    assert sum("讲了春天" in x for x in lines) == 1  # only the latest lesson is among the latest five
    joined = [x for x in lines if "局斗地主（" in x]
    assert len(joined) == 1 and "12 月 20 日打了 8 局斗地主（赢 4、输 4）" in joined[0]
    assert sum("打完一局斗地主" in x for x in lines) == 4
    book.claim("home", "t1", pack.ids())
    book.finish("t1", True)
    assert not book.for_owner_chat("home")
    assert sum(1 for v in book.data["told"]["home"].values() if v["s"] == d.TOLD) == 16


def test_older_games_of_a_day_in_one_line(book):
    # 告知-2
    book.spoke("home", at("01T08:00"))
    for n, (end, r) in enumerate((("19:02", "win"), ("19:20", "lose"), ("19:41", "win"), ("20:05", "void"))):
        game(book, n, at(f"20T{end}"), r)
    for n in range(5):
        lesson(book, n, at("21T10:00") + n * 3600)
    lines = tell(book, "home")
    line = "- 12 月 20 日打了 4 局斗地主（赢 2、输 1、作废 1）：19:02 赢、19:20 输、19:41 赢、20:05 作废"
    assert lines[0] == line
    # Only the games told now; more of the same day later: "played again".
    game(book, 9, at("20T21:00"), "win")
    for n in range(5):
        lesson(book, 10 + n, at("22T10:00") + n * 3600)
    assert tell(book, "home", "t2")[0] == "- 12 月 20 日又打了 1 局斗地主（赢 1）：21:00 赢"


def test_games_of_one_day_told_in_the_same_turn_are_not_played_again(book):
    book.spoke("home", at("01T08:00"))
    for n in range(7):
        game(book, n, at("20T15:00") + n * 600, "win")
    pack = book.for_owner_chat("home")
    book.claim("home", "t1", pack.ids())  # as it is done: claimed first, then put in words
    assert book.lines(pack, "home")[0] == "- 12 月 20 日打了 2 局斗地主（赢 2）：15:00 赢、15:10 赢"


def test_told_for_exactly_seven_days(book):
    # 告知-3
    book.spoke("home", at("01T08:00"))
    lesson(book, 1, at("16T12:00"))
    assert book.for_owner_chat("home").ids() == ["lesson:1"]
    book.clock.t += 1
    assert not book.for_owner_chat("home")
    assert "第1课" in book.on_day("2026-12-16")  # still there when asked
    assert book.on_day("2026-12-15") == "没有记录"


def test_a_chat_opened_after_it_was_told_does_not_hear_it(book):
    # 告知-4: told first at 10:00; the owner's first sentence in the other chat at 10:05
    book.spoke("home", at("01T08:00"))
    lesson(book, 1, at("23T09:30"))
    book.clock.t = at("23T10:00")
    tell(book, "home")
    book.clock.t = at("23T10:05")
    book.spoke("new", book.clock())
    assert not book.for_owner_chat("new") and book.status("new", "lesson:1") == d.SKIP
    # What comes later is told there too, and an old chat still hears the old one.
    lesson(book, 2, at("23T10:06"))
    book.clock.t = at("23T10:07")
    assert book.for_owner_chat("new").ids() == ["lesson:2"]
    book.spoke("old", at("20T08:00"))
    assert book.for_owner_chat("old").ids() == ["lesson:1", "lesson:2"]


def test_a_state_is_told_once_and_left_only_where_it_was_told(book):
    book.spoke("home", at("01T08:00"))
    book.spoke("other", at("01T08:00"))
    book.enter("class", 7, "正在上语文课《春》")
    book.enter("class", 7, "正在上语文课《春》")
    assert "【你此刻在教室】（12:00）" in tell(book, "home")[0]
    assert tell(book, "home", "t2") == []
    book.leave("class")
    assert "【你已经离开教室】（12:00）" in tell(book, "home", "t3")[0]
    assert tell(book, "home", "t4") == []
    assert tell(book, "other", "t5") == []  # never heard it was in class


@pytest.mark.parametrize(("away", "visits"), [(9 * 60, 1), (11 * 60, 2)])
def test_a_short_cut_does_not_make_two_visits(book, away, visits):
    # 广场-1, 广场-2
    book.square_enter()
    book.square_cut()
    left = book.clock.t
    book.clock.t += away
    book.tick()
    book.square_enter()
    book.clock.t += 60
    book.square_over()
    items = [i for i in book.data["items"] if i["kind"] == "square"]
    assert len(items) == visits
    assert items[0]["end"] == (left if visits == 2 else book.clock.t)


def test_going_to_class_ends_the_wait_at_once(book):
    # 广场-3
    book.square_enter()
    book.square_cut()
    book.clock.t += 180
    book.settle_square()
    book.lesson_begins(7, what="语文课《春》", teacher="王", start=book.clock.t, ends=book.clock.t + 1800)
    assert [i["kind"] for i in book.data["items"]] == ["square"]
    # The square was in the same conversation: it need not hear of it, another one does.
    assert not book.for_school("school") and book.for_school("new school").items[0]["kind"] == "square"
    book.square_enter()
    book.square_over()
    assert sum(i["kind"] == "square" for i in book.data["items"]) == 2


def test_the_visit_in_words(book):
    # 学号-6
    book.square_enter()
    for _ in range(3):
        book.square_line(42, "甲同学 #0042")
    for _ in range(2):
        book.square_line(77, "乙同学")
    book.square_line(None, None, me=True)
    line = book.line(book.square_over())
    assert "和甲同学 #0042（说了 3 句）、乙同学 #0077（说了 2 句）聊天，你说了 1 句" in line


def test_a_recap_names_classmates_with_their_numbers(book):
    book.square_enter()
    book.square_line(42, "甲同学 #0042")
    book.square_line(77, "乙同学")
    act = book.square_over()["id"]
    book.heard(act, "蓝色灯塔在第七个雨夜忽然唱起了歌谣", name="甲同学 #0042")
    book.write(act, "碰到了甲同学和乙同学。甲同学很会讲故事。")
    text = "\n".join(book.lines(book.for_owner_chat("home"), "home"))
    assert "碰到了甲同学 #0042和乙同学 #0077。甲同学 #0042很会讲故事。" in text


def test_two_classmates_with_the_same_name(book):
    # 学号-5
    book.square_enter()
    book.square_line(42, "示例同学")
    book.square_line(77, "示例同学")
    book.square_line(42, "示例同学")
    line = book.line(book.square_over())
    assert "示例同学 #0042（说了 2 句）、示例同学 #0077（说了 1 句）" in line


def test_a_lesson_is_an_experience_at_once_and_the_summary_is_not_told_again(book):
    book.spoke("home", at("01T08:00"))
    book.lesson_begins(7, what="语文课《春》", teacher="王", start=book.clock(), ends=book.clock() + 1800)
    book.heard("lesson:7", "蓝色灯塔在第七个雨夜忽然唱起了歌谣", name="豆豆 #0052")
    book.clock.t += 1700
    book.lesson_over(7, book.clock())
    assert tell(book, "home")
    assert book.due_back() == []  # waits a little for the summary
    book.summary(7, "讲了春天。豆豆说蓝色灯塔在第七个雨夜忽然唱起了歌谣。")
    assert book.item("lesson:7")["body"] == "讲了春天。" and "lesson:7" not in book.words
    assert [i["id"] for i in book.due_back()] == ["lesson:7"]
    assert not book.for_owner_chat("home") and "讲了春天" in book.on_day("2026-12-23")


def test_a_summary_after_the_words_were_deleted_is_not_kept(book):
    book.lesson_begins(7, what="语文课《春》", teacher="王", start=book.clock(), ends=book.clock() + 1800)
    book.heard("lesson:7", "蓝色灯塔在第七个雨夜忽然唱起了歌谣")
    book.lesson_over(7, book.clock())
    book.clock.t += 7 * 86400 + 1
    book.heard("lesson:8", "别的话")
    book.summary(7, "蓝色灯塔在第七个雨夜忽然唱起了歌谣")
    assert book.item("lesson:7")["body"] == ""


def test_a_lesson_nobody_heard_the_end_of(book, tmp_path):
    ends = book.clock() + 1800
    book.lesson_begins(7, what="语文课《春》", teacher="王", start=book.clock(), ends=ends)
    b = again(book, tmp_path)
    b.clock.t = ends + 3600
    b.tick()
    assert b.item("lesson:7")["end"] == ends


def test_sending_back_tries_again_and_then_waits_for_the_next_use(book):
    game(book, 1, book.clock(), "win")
    book.game_over(2, end=book.clock(), facts={"result": "win", "line": "赢了", "mates": []})
    for wait in (60, 300, 900):
        assert [i["id"] for i in book.due_back()] == ["game:2"]
        book.back_done("game:2", False)
        assert book.due_back() == [] and not book.for_school("school")
        book.clock.t += wait
    book.back_done("game:2", False)
    book.clock.t += 86400
    assert book.due_back() == [] and book.for_school("school").ids() == ["game:2"]
    book.claim("school", "t9", ["game:2"])
    book.finish("t9", True, owner_chat=False)
    assert not book.for_school("school") and book.item("game:2")["first_told"] is None


def test_a_new_school_conversation_hears_the_last_seven_days(book):
    lesson(book, 1, at("22T19:30"), conv="old")
    assert not book.for_school("old") and book.for_school("new").ids() == ["lesson:1"]


def test_a_broadcast_is_told_once_to_the_student(book):
    assert book.cast_free(5)
    book.claim("home", "t1", [], [5])
    assert not book.cast_free(5) and book.cast_claims() == [("home", "t1", book.clock())]
    book.finish("t1", False)
    assert book.cast_free(5)
    book.claim("home", "t2", [], [5])
    assert book.finish("t2", True) == ["5"] and not book.cast_free(5)


def test_experiences_are_kept_for_two_weeks_by_time_not_by_number(book):
    for n in range(60):
        game(book, n, at("10T12:00") + n * 60, "win")
    assert len(book.data["items"]) == 60
    book.clock.t = at("10T12:00") + 14 * 86400 + 90
    book.save()
    assert len(book.data["items"]) == 58


def test_moves_made_for_the_student_are_told_once(book, tmp_path):
    """Every way they come about: `test_played_for.py`."""
    book.play_sent(1, 1, "不叫")
    book.play_result(1, 1, "不叫", True)
    b = again(book, tmp_path)
    given = b.plays(1)
    assert list(given.values()) == ["这一手由插件代出：不叫"]
    b.play_seen(1, 4, "3", by_school=True)
    b.plays_told(given)
    assert list(b.plays(1).values()) == ["这一手由学校代出：3"]


def test_only_the_day_when_nobody_wrote_down_the_time(book):
    """Told, looked up and joined in a line of older games alike; how long it is told does not change."""
    b = book
    for n in range(7):
        facts = {"result": "win", "line": "你当农民，赢了。"}
        b.add(f"game:{n}", "game", start=None, end=at("17T23:58"), conv="x", facts=facts, day_only=True)
    b.add("lesson:1", "lesson", start=None, end=at("17T23:59"), conv="x", facts={"what": "自习课"}, day_only=True)
    lines = "\n".join([*b.lines(b.for_owner_chat("home"), "home"), b.on_day("2026-12-17")])
    assert "12 月 17 日 上了自习课" in lines and "12 月 17 日 打完一局斗地主" in lines and "赢、赢、赢" in lines
    assert "23:5" not in lines and "12:00" not in lines
    b.clock.t = at("24T23:58")
    assert len(b.for_owner_chat("home").items) == 8
    b.clock.t = at("24T23:59") + 60
    assert not b.for_owner_chat("home")


def test_a_damaged_file_is_moved_aside(tmp_path):
    (tmp_path / "diary.json").write_text("{", encoding="utf-8")
    b = Diary(tmp_path)
    assert b.damaged and b.data["items"] == []
    assert len(list(tmp_path.glob("diary.json.bad-*"))) == 1
    assert b.save() and json.loads((tmp_path / "diary.json").read_text(encoding="utf-8"))["v"] == 1
    assert not Diary(tmp_path).damaged


def test_the_owner_is_told_of_a_problem_once_until_it_is_over(book, tmp_path):
    assert book.notice("memory") and not book.notice("memory")
    b = again(book, tmp_path)
    assert not b.notice("memory")
    b.over("memory")
    assert b.notice("memory")


def test_how_far_a_lesson_stands_in_the_conversation(book, tmp_path):
    p = book.position(7)
    p.sending(3)
    p.turn("t1")
    assert (p.seq, p.framed) == (0, False)
    # Killed meanwhile: the turn is known and can be looked up.
    p = again(book, tmp_path).position(7)
    assert p.unsettled == "t1"
    p.settle(True)
    assert (p.seq, p.framed, p.unsettled) == (3, True, None)
    p.sending(5)
    p.turn("t2")
    p.settle(False)
    assert p.seq == 3
    b = again(book, tmp_path)
    assert b.position(7).seq == 3 and b.position(8).seq == 0
    b.position(8)
    b.data["school_conv"] = "a new one"
    assert b.position(8).seq == 0 and not b.position(8).framed


def test_knowing_the_names_does_not_make_a_text_checked(book):
    """Who was there is known from the start; what they said is only known once something was heard."""
    book.lesson_begins(7, what="语文课《春》", teacher="王", start=at("23T10:00"), ends=at("23T10:30"))
    book.met("lesson:7", ["示例同学 #0042"])
    assert book.names("lesson:7") == ["示例同学 #0042"] and book.clean("lesson:7", "示例同学说得好") is None
    book.heard("lesson:7", "")
    assert book.clean("lesson:7", "示例同学说得好") == "示例同学说得好"
    book.met("lesson:8", ["示例同学 #0042"])
    book.lesson_over(7, at("23T10:30"))
    book.forget_words("lesson:7")
    book.met("lesson:7", ["示例同学 #0042"])  # let in again: what was heard before is gone all the same
    assert book.summary(7, "示例同学说得好")["body"] == ""
