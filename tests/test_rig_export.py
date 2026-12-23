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


def test_new_only_in_this_turns_first_message():
    line = "- 12 月 23 日 19:00 到 19:30 上了初中部晚班一班的语文课《春》"
    first = export.model_line(request(("system", "琥珀罗盘"), ("user", f"在吗\n{line}")), None, TRUTH, "x")
    assert first["experiences"] == [{"id": "lesson:7", "form": "new"}] and first["sessionKind"] == "main"
    assert first["markers"] == [{"id": "persona:a", "form": "new"}]
    later = export.model_line(request(("user", line), ("assistant", "好"), ("user", "在吗")), None, TRUTH, "x")
    assert later["experiences"] == [{"id": "lesson:7", "form": "history"}]
    after_tool = export.model_line(request(("user", line), ("assistant", ""), ("tool", "ok")), None, TRUTH, "x")
    assert after_tool["experiences"] == [{"id": "lesson:7", "form": "history"}]


def test_a_classmates_words_and_the_plugins_checks_are_counted():
    r = request(("user", "她说：第七个雨夜，忽然唱起了歌。记忆：没有核对到"))
    line = export.model_line(r, None, TRUTH, "x")
    assert line["quoteHits"] == 1 and line["parentOnlyHits"] == 1
    # In the school conversation classmates speak to the student; only what is told of other times counts there.
    live = request(("user", "「某某」说：蓝色灯塔在第七个雨夜忽然唱起了歌谣"), scene="square-line")
    assert export.model_line(live, None, TRUTH, "x")["quoteHits"] == 0
