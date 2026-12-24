import json

import pytest

from school.checks import FOUND, MISSING, UNKNOWN, Checks, memory_result, persona_result
from school.diary import Diary


def test_results():
    assert persona_result("你是小鱼", "前面\n你是小鱼\n后面") == FOUND
    assert persona_result("你是小鱼", "别的") == MISSING and persona_result(None, "别的") == UNKNOWN
    assert memory_result("a", "a<RAG-Faiss-Memory>记得</RAG-Faiss-Memory>") == FOUND
    assert memory_result("a", "a<sfb-memory>记得</sfb-memory>") == FOUND
    # Marks that stood in the history already say nothing about this turn.
    assert memory_result("<sfb-memory>", "<sfb-memory>") == MISSING
    assert memory_result("a", "a 还有别的") == UNKNOWN and memory_result("a", "a", ["recall_memory"]) == UNKNOWN


def checks(tmp_path):
    """A diary that says when the student left, as in the plugin; and the messages to the owner."""
    alerts, d = [], Diary(tmp_path)
    c = Checks(d, alerts.append)
    d.on_left = c.over
    return d, c, alerts


def test_a_step_after_leaving_does_not_count_for_the_next_visit(tmp_path):
    d, c, alerts = checks(tmp_path)
    d.enter("square", 1, "")
    c.seen("square", FOUND, FOUND)
    d.leave("square")
    c.seen("square", FOUND, FOUND)  # its recap of the visit
    d.enter("square", 2, "")
    c.seen("square", MISSING, MISSING)
    d.leave("square")
    assert len(alerts) == 1 and "人格没有核对到、记忆没有核对到" in alerts[0]
    c.seen("square", MISSING, MISSING)
    d.enter("square", 3, "")
    c.seen("square", FOUND, FOUND)
    d.leave("square")
    d.enter("square", 4, "")
    c.seen("square", MISSING, FOUND)
    d.leave("square")
    assert len(alerts) == 2  # it had been found again


def test_one_notice_for_an_activity_and_once_until_found_again(tmp_path):
    d, c, alerts = checks(tmp_path)
    d.enter("class", 1, "")
    c.seen("class", MISSING, MISSING)
    c.seen("class", FOUND, MISSING)  # the persona is judged on the first step
    assert alerts == []
    d.leave("class")
    assert len(alerts) == 1 and "上课" in alerts[0] and "人格没有核对到" in alerts[0] and "记忆没有核对到" in alerts[0]
    assert "判断错" in alerts[0] and "/school check" in alerts[0] and "不是本人" not in alerts[0]
    # Another activity and a restart: the same reasons are not told again.
    d, c, more = checks(tmp_path)
    d.enter("club", 1, "")
    c.seen("club", MISSING, UNKNOWN)
    d.leave("club")
    assert more == []
    # Found again, then missing again: once more. One step with the memory is enough for a visit.
    d.enter("square", 1, "")
    c.seen("square", FOUND, MISSING)
    c.seen("square", FOUND, FOUND)
    d.leave("square")
    d.enter("class", 2, "")
    c.seen("class", FOUND, UNKNOWN)
    d.leave("class")
    assert len(more) == 1 and "记忆查不出" in more[0] and "人格" not in more[0].split("。")[0]


GO = {
    "class": lambda d: d.lesson_begins(1, what="课", teacher="", start=0, ends=4e9),
    "club": lambda d: d.enter("club", d.act_at("club") or 1, ""),
    "square": lambda d: d.square_enter(),
}
END = {
    "class": lambda d: d.lesson_over(1, 5),
    "club": lambda d: d.leave("club"),
    "square": lambda d: d.square_over(),
}


@pytest.mark.parametrize("place", list(GO))
@pytest.mark.parametrize("killed", [False, True])
@pytest.mark.parametrize("restarts", [1, 2])
@pytest.mark.parametrize("back", [False, True])
def test_a_restart_in_the_middle_does_not_lose_the_notice(tmp_path, place, killed, restarts, back):
    """`back`: it goes on after the restart (and everything is found then), or it is over by then."""
    d, c, alerts = checks(tmp_path)
    GO[place](d)
    c.seen(place, MISSING, UNKNOWN)
    c.seen(place, FOUND, MISSING)
    for _ in range(restarts):
        if not killed:
            d.square_cut()
            d.close()
        d, c, more = checks(tmp_path)
        alerts += more
        d.square_cut()
        if back:
            GO[place](d)
            c.seen(place, FOUND, UNKNOWN)
    END[place](d)
    alerts += more
    assert len(alerts) == 1 and "人格没有核对到、记忆查不出" in alerts[0]
    # Nothing of it is left for the next one, and the student never sees it.
    GO[place](d) if place != "class" else d.lesson_begins(2, what="课", teacher="", start=0, ends=4e9)
    c.seen(place, FOUND, FOUND)
    d.lesson_over(2, 5) if place == "class" else END[place](d)
    assert len(more) == 1
    pack = d.for_owner_chat("home")
    shown = "\n".join([*d.lines(pack, "home"), d.on_day("2026-12-23"), d.on_day("1970-01-01")])
    assert shown and not any(w in shown for w in (FOUND, MISSING, UNKNOWN, "人格", "记忆"))


def test_what_was_found_belongs_to_one_activity(tmp_path):
    """The plugin was killed, and what it did there was over before it came back."""
    d, c, alerts = checks(tmp_path)
    d.enter("club", 1, "")
    c.seen("club", MISSING, MISSING)
    d.data["states"][-1]["left"] = 5.0  # over without a word
    d.enter("club", 2, "")
    c.seen("club", FOUND, FOUND)
    d.leave("club")
    assert alerts == []


def test_a_diary_without_the_newer_parts_still_opens(tmp_path):
    d = Diary(tmp_path)
    d.enter("club", 1, "")
    del d.data["seeing"]
    d.save()
    d, c, alerts = checks(tmp_path)
    c.seen("club", MISSING, FOUND)
    d.leave("club")
    assert len(alerts) == 1


def test_the_private_chat_is_only_shown(tmp_path):
    alerts = []
    c = Checks(Diary(tmp_path), alerts.append)
    c.seen("main", MISSING, MISSING)
    c.over("main")
    assert alerts == [] and c.lines() == ["和你的私聊：人格没有核对到，记忆没有核对到"]


def test_a_line_made_up(tmp_path):
    d, c, alerts = checks(tmp_path)
    c.seen("main", MISSING, FOUND)
    assert alerts == []  # talking alone is only shown in the status
    c.made_up(FOUND, FOUND)
    assert alerts == []
    c.made_up(MISSING, FOUND)
    c.made_up(MISSING, FOUND)
    assert len(alerts) == 1 and alerts[0].startswith("这次补写接龙诗，学生的人格没有核对到。学生照常参加")
    d.enter("club", 1, "")
    c.seen("club", MISSING, FOUND)
    d.leave("club")
    assert len(alerts) == 1  # the owner knows it already
    c.made_up(FOUND, FOUND)
    c.made_up(MISSING, UNKNOWN)
    assert len(alerts) == 2 and "人格没有核对到、记忆查不出" in alerts[1]


@pytest.mark.parametrize("place", ["class", "club", "square"])
def test_a_line_made_up_during_an_activity_changes_nothing_of_it(tmp_path, place):
    """What was found then is only for the notice: neither the activity's nor the private chat's result is another."""
    d, c, alerts = checks(tmp_path)
    c.seen("main", FOUND, FOUND)
    d.enter(place, 1, "")
    c.seen(place, FOUND, MISSING)
    before, shown = json.dumps(d.data["seeing"]), c.lines()
    c.made_up(MISSING, FOUND)
    assert json.dumps(d.data["seeing"]) == before and c.lines() == shown and len(alerts) == 1
    assert "补写时那段对话选的人格" in alerts[0]
    d.leave(place)
    assert len(alerts) == 2 and "记忆没有核对到" in alerts[1] and "人格没有" not in alerts[1]


@pytest.mark.parametrize("restarted", [False, True])
@pytest.mark.parametrize(
    "steps, told",
    [
        # (when it was, when it became known, what was found of the persona)
        ([(1, 9, MISSING)], [9]),
        ([(1, 9, MISSING), (10, 10, MISSING)], [9]),
        ([(1, 1, MISSING), (2, 9, MISSING)], [1]),  # known already
        ([(5, 5, MISSING), (1, 9, MISSING)], [5]),  # told of since
        ([(1, 1, MISSING), (5, 5, FOUND), (2, 9, MISSING)], [1]),  # known at the time, and over since
        ([(3, 3, MISSING), (5, 5, FOUND), (2, 9, MISSING)], [3]),
        ([(1, 1, MISSING), (2, 2, FOUND), (3, 9, MISSING)], [1, 9]),  # once more
        ([(5, 5, FOUND), (1, 9, MISSING), (10, 10, MISSING)], [9, 10]),  # over since: later it is a new one
        ([(5, 5, FOUND), (1, 9, MISSING), (2, 10, MISSING)], [9]),
        ([(1, 1, MISSING), (2, 9, FOUND), (10, 10, MISSING)], [1, 10]),  # over, known only later
        ([(5, 5, MISSING), (1, 9, FOUND), (10, 10, MISSING)], [5]),  # it was found before that
    ],
)
def test_what_becomes_known_later(tmp_path, steps, told, restarted):
    t = 0
    alerts = []

    def start():
        d = Diary(tmp_path, clock=lambda: t)
        return Checks(d, lambda _: alerts.append(t))

    c = start()
    for at, known, persona in steps:
        t = known
        if restarted:
            c = start()
        c.made_up(persona, FOUND, **({} if at == known else {"at": at}))
    assert alerts == told
