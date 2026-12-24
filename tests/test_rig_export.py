"""The record of the test environment (`e2e/rig/export.py`) tells new from old and finds every game of a joined line."""

import importlib.util
from pathlib import Path

spec = importlib.util.spec_from_file_location("rig_export", Path(__file__).parent.parent / "e2e/rig/export.py")
export = importlib.util.module_from_spec(spec)
spec.loader.exec_module(export)


def game(gid, end, score, outcome="landlord_won"):
    return {"gameId": gid, "endedAt": end, "score": score, "outcome": outcome}


GAMES = [
    game(1, "2026-12-20T11:02:10Z", 2),
    game(2, "2026-12-20T11:20:00Z", -2),
    game(3, "2026-12-20T12:05:59Z", 0, "no_landlord"),
]
TRUTH = {
    "lessons": [{"id": 7, "title": "春"}],
    "segments": [{"id": "lesson:7:1", "text": "盼望着，盼望着，东风来了"}],
    "words": ["蓝色灯塔在第七个雨夜忽然唱起了歌谣"],
    "games": {"a": GAMES},
    "casts": [{"id": 5, "title": "放假通知"}],
}


def request(*messages, scene="owner"):
    return {
        "ts": 0,
        "student": "a",
        "scene": scene,
        "model": "m",
        "request": "r1",
        "messages": [{"role": r, "text": t} for r, t in messages],
        "ok": True,
        "finish": "stop",
        "reply": "好",
    }


def test_every_game_of_a_daily_line_is_matched_to_the_school():
    text = "- 12 月 20 日打了 3 局斗地主（赢 1、输 1、作废 1）：19:02 赢、19:20 输、20:05 作废"
    found = export.experiences(text, TRUTH, "a")
    assert [(x["matched"], x["via"]) for x in found] == [(1, "daily"), (2, "daily"), (3, "daily")]
    # A wrong result or time is not matched.
    assert export.experiences("- 12 月 20 日打了 1 局斗地主（输 1）：19:02 输", TRUTH, "a")[0]["matched"] is None


def test_new_in_every_request_of_this_turn_and_old_before_it():
    line = "- 12 月 23 日 19:00 到 19:30 上了初中部晚班一班的语文课《春》"
    first = export.model_line(request(("system", "琥珀罗盘"), ("user", f"在吗\n{line}")), None, TRUTH, "x")
    new, old = ({"id": "lesson:7", "form": form, "full": True} for form in ("new", "history"))
    assert first["experiences"] == [new] and first["sessionKind"] == "main"
    assert first["markers"] == [{"id": "persona:a", "form": "new"}]
    later = export.model_line(request(("user", line), ("assistant", "好"), ("user", "在吗")), None, TRUTH, "x")
    assert later["experiences"] == [old]
    note = f"在吗\n【机器人校园 · 插件附的备注】{export.SHORT}\n{line}"  # what stays of it
    later = export.model_line(request(("user", note), ("assistant", "好"), ("user", "在吗")), None, TRUTH, "x")
    assert later["experiences"] == [{**old, "full": False}]
    after_tool = export.model_line(request(("user", line), ("assistant", ""), ("tool", "ok")), None, TRUTH, "x")
    assert after_tool["experiences"] == [new]
    # The owner says something more before the answer: AstrBot puts it into the same turn.
    more = ("user", f"还有\n<system_reminder>\n{export.STEER} ...\n</system_reminder>")
    merged = export.model_line(request(("user", "早"), ("assistant", "早"), ("user", line), more), None, TRUTH, "x")
    assert merged["experiences"] == [new]


def test_requests_belong_to_the_turn_astrbot_says():
    def turn(n, start, end, text, status="completed"):
        return {"cid": "c1", "turn": n, "start": start, "end": end, "text": text, "status": status}

    turns = [turn("t1", 0, 10, "在吗"), turn("t2", 20, 30, "在吗", "failed"), turn("t3", 40, float("inf"), "好了吗")]
    steer = ("user", f"在吗\n{export.STEER}")

    def of(ts, *messages):
        return (export.find_turn(turns, {**request(*messages), "ts": ts}) or {}).get("turn")

    first = [("user", "在吗"), ("assistant", "在")]
    assert of(5, first[0]) == "t1" and of(6, first[0], steer) == "t1" and of(25, *first, first[0]) == "t2"
    assert of(45, *first, ("user", "好了吗"), steer) == "t3" and of(15, first[0]) is None


def test_a_request_after_a_tool_is_in_the_conversation_its_turn_began_in():
    begun = {"t1": "club-play", "t2": "owner"}
    tool = {**request(("user", "在吗"), ("tool", "ok")), "scene": export.AFTER_TOOL}
    for turn, kind in (("t1", "school"), ("t2", "main")):
        conv = {"cid": "c", "turn": turn}
        line = export.model_line({**tool, "scene": export.scene_in(tool, conv, begun)}, conv, TRUTH, "x")
        assert line["sessionKind"] == kind and (line["activity"] is None) is (kind == "main")
    assert export.model_line(tool, None, TRUTH, "x")["sessionKind"] == "main"


def test_told_when_a_request_with_it_came_back_and_the_turn_ended_well():
    def asked(n, turn, ok, *forms, status="completed", full=True):
        e = [{"id": "lesson:7", "form": f, "full": full} for f in forms]
        more = {"type": "model_request", "ts": "", "sessionKind": "main", "student": "a", "session": "c"}
        return {**more, "turn": turn, "request": n, "ok": ok, "turnStatus": status, "experiences": e}

    def told(*lines):
        export.number([*lines, {"type": "session"}, {"type": "notice"}])
        return [
            (x["turn"], x["told"], [(r["ok"], r["carried"]) for r in x["requests"]]) for x in export.tellings(lines)
        ]

    # One turn: the first request failed, the second came back with it. Also with the message in between.
    both = [asked("r1", "t1", False, "new"), asked("r2", "t1", True, "new")]
    assert told(*both) == [("t1", True, [(False, True), (True, True)])] and both[1]["requestInTurn"] == 2
    # It came back, but without the experience, or only with the short note.
    lost = [asked("r1", "t1", False, "new"), asked("r2", "t1", True)]
    assert told(*lost) == [("t1", False, [(False, True), (True, False)])]
    assert not told(asked("r1", "t1", True, "new", full=False))[0][1]
    # The turn failed in the end, or never ended: the next one tells it.
    for status in ("failed", None):
        again = [asked("r1", "t1", True, "new", status=status), asked("r2", "t2", True, "new")]
        assert [x[:2] for x in told(*again)] == [("t1", False), ("t2", True)] and export.told_again(again) == []
    assert export.told_again([*both, asked("r3", "t2", True, "history")]) == []
    assert export.told_again([*both, asked("r3", "t2", True, "new")]) == ["a c lesson:7"]


def test_a_classmates_words_and_the_plugins_checks_are_counted():
    r = request(("user", "她说：第七个雨夜，忽然唱起了歌。记忆：没有核对到"))
    line = export.model_line(r, None, TRUTH, "x")
    assert line["quoteHits"] == 1 and line["parentOnlyHits"] == 1
    # In the school conversation classmates speak to the student; only what is told of other times counts there.
    live = request(("user", "「某某」说：蓝色灯塔在第七个雨夜忽然唱起了歌谣"), scene="square-line")
    assert export.model_line(live, None, TRUTH, "x")["quoteHits"] == 0


def test_games_a_minute_apart_and_visits_have_an_id_each():
    games = {"a": [game(1, "2026-12-20T11:02:58Z", 2), game(2, "2026-12-20T11:03:59Z", 2)]}
    text = "- 12 月 20 日打了 2 局斗地主（赢 2）：19:02 赢、19:03 赢"
    assert [x["matched"] for x in export.experiences(text, {**TRUTH, "games": games}, "a")] == [1, 2]
    # Heard of just after the minute was over.
    late = "- 12 月 20 日 19:04 打完一局斗地主：你当地主，赢了。"
    assert export.experiences(late, {**TRUTH, "games": games}, "a")[0]["matched"] == 2
    at = export.datetime(2026, 12, 20, 19, 0, 5, tzinfo=export.SCHOOL_TZ).timestamp()
    visits = [{"id": f"square:{int(at + n)}", "start": at + n, "end": at + 50, "said": n} for n in (0, 20)]
    told = "- 12 月 20 日 19:00 到 19:00 去了课后广场，"
    text = f"{told}没和谁聊上天\n{told}和甲同学 #0042（说了 3 句）聊天，你说了 20 句"
    found = export.experiences(text, {**TRUTH, "visits": {"a": visits}}, "a")
    assert [x["id"] for x in found] == [v["id"] for v in visits]
    assert export.experiences(text, TRUTH, "a")[0]["id"] == "square:?"


def test_the_lessons_text_and_names_are_not_quotes():
    said = ["盼望着，盼望着，东风来了", "一位名字特别特别长的同学你好"]
    text = "学了盼望着，盼望着，东风来了。和一位名字特别特别长的同学聊了聊。"
    assert export.quote_hits(text, said) == 2
    assert export.quote_hits(text, said, ["盼望着，盼望着，东风来了"], ["一位名字特别特别长的同学"]) == 0


def test_the_record_says_which_commit_ran():
    starts = [{"at": 10, "version": "0.4.0", "commit": "a1"}, {"at": 20, "version": "0.4.0", "commit": "b2"}]
    assert [export.plugin_at(starts, t) for t in (5, 15, 25)] == [
        "astrbot 0.4.0+a1",
        "astrbot 0.4.0+a1",
        "astrbot 0.4.0+b2",
    ]
    assert export.plugin_at([], 5) == "astrbot unknown+unknown"


def test_told_in_two_turns_of_one_chat_is_found():
    def line(turn, form="new", session="c1"):
        e = [{"id": "lesson:7", "form": form, "full": True}]
        more = {"type": "model_request", "ts": "", "sessionKind": "main", "ok": True, "turnStatus": "completed"}
        return {**more, "request": "r", "student": "a", "session": session, "turn": turn, "experiences": e}

    assert export.told_again([line("t1"), line("t1"), line("t2", "history"), line("t3", session="c2")]) == []
    assert export.told_again([line("t1"), line("t2")]) == ["a c1 lesson:7"]


def test_an_action_names_the_request_it_came_from():
    def said(n, scene, reply, replied, **more):
        r = {"student": "a", "request": f"r{n}", "scene": scene, "ok": True, "reply": reply, "replied": replied}
        return {**r, **more}

    def did(ts, activity, kind, **more):
        return {"ts": ts, "student": "a", "activity": activity, "kind": kind, "accepted": True, **more}

    requests = [
        said(1, "class", "「第一句。」", 10),
        said(2, "class", "第二句。", 11),
        said(3, "club-bid", "1", 20),
        said(4, "club-play", "2. 单牌（4）", 30),
        said(5, "club-play", "2. 单牌（4）", 40),
        said(6, "class", "太晚的话", 60),
        said(7, "class", "别人的话", 1, student="b"),
        said(8, "club-play", None, None, ok=None),
    ]
    log = [
        did(12, "class", "answer", text="第一句。"),  # not the latest answer, but these words
        did(21, "club", "bid", bid=1, turn=1),
        did(31, "club", "play", moveId=2, turn=2),
        did(41, "club", "play", moveId=2, turn=5),
        did(45, "club", "pass", turn=8, rule=True),
        did(50, "class", "enter"),
        did(55, "class", "answer", text="太晚的话"),  # before the model answered
        did(56, "class", "answer", text="别人的话"),
        did(57, "club", "bid", bid=3, turn=9),  # neither its answer nor the rule's
        did(58, "class", "answer", text="第一句。"),  # one answer is one action
    ]
    lines = export.action_lines(log, requests, {"r1": {"session": "c", "turn": "t1"}})
    assert lines[0]["from"] == {"session": "c", "turn": "t1", "request": "r1"}
    assert [(x["source"], (x["from"] or {}).get("request")) for x in lines] == [
        ("self", "r1"),
        ("self", "r3"),
        ("self", "r4"),
        ("self", "r5"),
        ("fallback", None),
        ("stop", None),
        *[("self", None)] * 4,
    ]
    assert len(export.unexplained(lines)) == 4


def test_a_move_that_got_lost_was_the_answers_only_one():
    """The student passes, that gets lost on the way, and the plugin passes for it: the second is not the student's."""
    asked = {"student": "a", "request": "r1", "scene": "club-play", "ok": True, "reply": "不要", "replied": 10}
    did = {"student": "a", "activity": "club", "kind": "pass", "turn": 5, "rule": True}
    log = [{**did, "ts": 11, "accepted": False, "error": "lost"}, {**did, "ts": 24, "accepted": True}]
    lines = export.action_lines(log, [asked])
    assert [(x["source"], x["accepted"]) for x in lines] == [("self", False), ("fallback", True)]
