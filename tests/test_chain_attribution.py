# ruff: noqa: F811 - reuse the loopback school's world fixture
"""Owner-only check notices must identify submissions rather than the reply that uncovered them."""

import json

import pytest
from test_chain import LINE, UNCLEAR, at, world  # noqa: F401

from school.chain import Chain
from school.chain_checks import FOUND, MISSING, UNKNOWN, notice


def details(text):
    assert "插件记录的交句时间" in text and "UTC+8" in text
    assert "这次" not in text and "那段对话" not in text
    return [line for line in text.splitlines() if line.startswith("- ")]


@pytest.mark.parametrize("restart", [False, True])
@pytest.mark.parametrize("mixed", [False, True])
async def test_second_confirmation_uncovers_third_submission(world, mixed, restart):
    for day, result in [(23, (MISSING, FOUND)), (24, (FOUND, UNKNOWN if mixed else FOUND)), (25, (MISSING, FOUND))]:
        world.t = at(f"{day}T12:00")
        world.found = result
        poem = world.chain.poem(f"2026-11-{day}", "冬夜", (1, "月落乌啼霜满天"))
        await world.look("private")
        if day == 24:
            world.chain.trouble = ["lost-reply"]
        reply = await world.hand_in("private", poem["id"], 2)
        assert (UNCLEAR in reply) == (day == 24)
        assert "人格" not in reply and "记忆" not in reply
        if restart:
            world.start()
    assert len(world.alerts) == 1
    world.t = at("26T15:00")
    await world.settle()
    assert len(world.alerts) == 2 and not world.open
    lines = details(world.alerts[-1])
    assert len(lines) == (2 if mixed else 1)
    assert "2026-12-25 12:00:00" in lines[-1] and "人格没有核对到" in lines[-1] and "记忆" not in lines[-1]
    if mixed:
        assert "2026-12-24 12:00:00" in lines[0] and "记忆查不出" in lines[0] and "人格" not in lines[0]
    assert all(t not in world.alerts[-1] for t in ("2026-12-26", "2026-11", "private", LINE, "月落乌啼霜满天"))
    world.start()
    await world.settle()
    world.plugin.report_checks()
    assert len(world.alerts) == 2 and len(world.chain.lines) == 3
    assert all("核对" not in note and "查不出" not in note for note in world.told("class"))


def test_immediate_joint_and_in_order():
    state = {}
    (first,) = details(notice(state, [MISSING, UNKNOWN], at("23T12:00")))
    assert "2026-12-23 12:00:00" in first and "人格没有核对到、记忆查不出" in first
    assert not notice(state, [UNKNOWN, MISSING], at("24T12:00"))
    assert not notice(state, [FOUND, FOUND], at("25T12:00"))
    (again,) = details(notice(state, [FOUND, MISSING], at("26T12:00")))
    assert "2026-12-26 12:00:00" in again and "记忆没有核对到" in again


def test_different_submissions_even_within_one_second():
    state = {}
    t = at("23T12:00")
    notice(state, [MISSING, FOUND], t)
    assert not notice(state, [UNKNOWN, FOUND], t + 0.75)
    earlier, later = details(notice(state, [FOUND, MISSING], t + 0.25))
    assert "12:00:00.250000" in earlier and "记忆没有核对到" in earlier
    assert "12:00:00.750000" in later and "人格查不出" in later


def test_legacy_history_without_a_shared_source_does_not_assume_one_conversation():
    t = at("23T12:00")
    state = {
        name: {"history": [{"at": t, "result": MISSING, "told": True}, {"at": t + 2, "result": UNKNOWN}]}
        for name in ("人格", "记忆")
    }
    text = notice(state, [FOUND, FOUND], t + 1)
    assert "无法确定这两项是否来自同一次补写" in text
    lines = details(text)
    assert len(lines) == 2 and all("12:00:02" in line for line in lines)
    assert "人格查不出" in lines[0] and "记忆查不出" in lines[1]


async def test_mixed_notice_is_retried_whole_after_failure(world):
    state = world.store.data.setdefault("notices", {})
    notice(state, [MISSING, FOUND], at("23T12:00"))
    notice(state, [MISSING, FOUND], at("25T12:00"))
    before = json.dumps(state)
    world.t = at("26T12:00")
    world.store.add(
        "makeup:20:2", end=world.t, conv="private", facts={}, check={"found": [FOUND, UNKNOWN], "at": at("24T12:00")}
    )
    attempts = []

    def fail(text):
        attempts.append(text)
        raise OSError("busy")

    Chain(world.store, fail).report_checks()
    assert len(attempts) == 1 and len(details(attempts[0])) == 2
    assert json.dumps(world.store.data["notices"]) == before
    world.start()
    world.plugin.report_checks()
    world.start()
    world.plugin.report_checks()
    assert world.alerts == attempts
    assert not world.chain.lines


def test_older_open_problem_uses_the_relapse_time_after_reload():
    t = at("23T12:00")
    state = {"人格": {"open": t}, "记忆": {"through": t, "recovered": t}}
    assert not notice(state, [MISSING, FOUND], t + 2)
    state = json.loads(json.dumps(state))
    (line,) = details(notice(state, [FOUND, FOUND], t + 1))
    assert "12:00:02" in line and "人格没有核对到" in line
    assert not notice(state, [FOUND, FOUND], t + 1)
    assert all(set(entry) <= {"result", "at", "told"} for dim in state.values() for entry in dim["history"])


def test_unrepresentable_time_is_not_replaced_by_the_confirmation_time():
    (line,) = details(notice({}, [FOUND, UNKNOWN], 10**20))
    assert "交句时间无法确定" in line and "记忆查不出" in line
