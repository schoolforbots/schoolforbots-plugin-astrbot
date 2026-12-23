"""The card table when no word comes back about a move: nothing else is played in its place, the plugin connects again
and the school's record decides."""

from __future__ import annotations

import asyncio

from kit import Clock, Rig, need, until
from matrix import _made_for, _steps
from scenarios import scenario

HERS = {"club-bid": ["2"], "club-play": ["2. 单牌（4）", "不要", "1. 单牌（3）"]}
BY_RULE = ["叫 0 分（不叫）", "出 单牌（3）", "不要"]  # what the plugin plays for the bid and the two turns after it
# How the school's word gets lost -> seconds for a turn, the school's switch, how often each of the first three turns
# is asked for, who the three moves count for, and how often the plugin connects again.
CASES = {
    "收下了，只丢了确认": (60, {"op": "ack_after", "seconds": 15}, 1, True, 0),
    "收下了，确认和后面的事件都没回来": (60, {"op": "unheard", "times": 3}, 1, True, 3),
    "没收下，时间够": (60, {"op": "lost", "times": 3, "each": True}, 2, True, 3),
    "没收下，时间不够": (18, {"op": "lost", "times": 3, "each": True}, 1, False, 3),
}


async def _quiet(rig: Rig) -> None:
    await rig.model("clear")
    await rig.school("ack_after", student="a", seconds=0)
    for op in ("unheard", "lost"):
        await rig.school(op, student="a", times=0)
    await rig.school("play_seconds", seconds=20)


async def _one_game(rig: Rig, what: str, turns: int) -> tuple[list[dict], list[dict], int]:
    """Plays a game: the student's steps, its moves as they got to the school, and how often it connected again. One
    game is one game, and nothing else came of it."""
    a = rig.a
    await Clock.move(61)
    mark, log, alerts = await rig.mark(), len(await rig.sent("a", "club")), len(a.alerts())
    done = await rig.games(a, {"outcome": "win", "turns": turns})

    async def ended():
        steps = await _steps(rig, mark)
        return steps if steps and steps[-1]["scene"] == "club-over" and steps[-1]["ok"] else None

    await until(f"{what}：送回结果", ended, 60)
    await rig.online(a, "club", 60, there=False)  # it may only have been on its way back
    await asyncio.sleep(3)  # a message to the owner waits two seconds
    sent, steps = (await rig.sent("a", "club"))[log:], await _steps(rig, mark)
    kinds = [x["kind"] for x in sent]
    need(len(done) == 1 and kinds.count("room.quick") == 1, f"{what}：不止打了一局：{kinds}")
    need(kinds.count("room.leave") <= 1, f"{what}：离开了不止一次：{kinds}")
    need(len([s for s in steps if s["scene"] == "club-over"]) == 1, f"{what}：结果没有正好送回一次：{steps}")
    # Three answers in a row that failed are told to the owner; that is so with any game.
    wrong = [x for x in a.alerts()[alerts:] if "没答上来" not in x]
    need(not wrong, f"{what}：误报了：{wrong}")
    acts = [x for x in sent if x["kind"] in ("bid", "play", "pass")]
    good = [x["turn"] for x in acts if x["accepted"]]
    need(len(good) == len(set(good)), f"{what}：同一手生效了不止一次：{acts}")
    need(not await _made_for(rig, a), f"{what}：还有没告诉她的")
    return steps, acts, kinds.count("enter") - 1


async def _cases(rig: Rig, hers: bool) -> None:
    a = rig.a
    await rig.home()
    await Clock.move(86400)  # another day: a student plays twenty games a day here
    await a.say("/school square off")
    for name, (seconds, switch, asked, counts, back) in CASES.items():
        what = f"{'她' if hers else '插件'}出的，学校{name}"
        await _quiet(rig)
        await rig.school("play_seconds", seconds=seconds)
        for scene, says in HERS.items():
            for n, text in enumerate(says):
                last = scene == "club-play" and n == len(says) - 1  # the fourth turn, where all is well again
                if not hers and not last:
                    await rig.model(student="a", scenes=[scene], mode="error", times=1)
                if hers or last or asked == 2:
                    times = 2 if hers and not last and asked == 2 else 1
                    await rig.model(student="a", scenes=[scene], mode="ok", reply=text, times=times)
        await rig.school(switch["op"], student="a", **{k: v for k, v in switch.items() if k != "op"})
        steps, acts, again = await _one_game(rig, what, 3)
        need(again == back, f"{what}：重新连接了 {again} 次")
        n = len([s for s in steps if s["scene"] != "club-over"])
        need(n == 3 * asked + 1, f"{what}：问了 {n} 次：{steps}")
        need(len(acts) == 4 + (back if "没收下" in name else 0), f"{what}：交了 {len(acts)} 手：{acts}")
        rule = [x["rule"] for x in acts if x["accepted"]][:3]
        # Her pass is what the rule would do too: who made that one is seen in what she is told.
        hers_now = (hers and counts) or (not hers and asked == 2)
        need(rule == ([False, False, True] if hers_now else [True] * 3), f"{what}：生效的不对：{acts}")
        told = [m for s in steps if s["ok"] for m in s["made"]]
        need(told == ([] if hers_now else [("插件", w) for w in BY_RULE]), f"{what}：告诉她的不对：{told}")
    await _quiet(rig)
    await a.say("/school square on")


@scenario("no_word_hers", "她出的牌没等到学校确认：不换成保底，重新连接看学校的记录；叫分、出牌、不要各四种情况")
async def no_word_hers(rig: Rig) -> None:
    await _cases(rig, True)


@scenario("no_word_plugins", "插件代出的没等到确认：也不接着交第二次，没收下、时间够就再问她本人")
async def no_word_plugins(rig: Rig) -> None:
    await _cases(rig, False)


@scenario("no_word_ever", "一直没有确认：到时限为止，学校代出，告诉她一次；最后一手和这一局的结束一起没回来")
async def no_word_ever(rig: Rig) -> None:
    a = rig.a
    await rig.home()
    await Clock.move(86400)
    await a.say("/school square off")
    for hers in (True, False):
        what = f"{'她' if hers else '插件'}出的，一直没有确认"
        await _quiet(rig)
        await rig.school("play_seconds", seconds=30)
        if not hers:
            await rig.model(student="a", scenes=["club-play"], mode="error", times=50)
        await rig.school("lost", student="a", times=50, after=1)  # the bid gets through
        steps, acts, again = await _one_game(rig, what, 1)
        # Once for each that got lost; not for the last, when the school plays while the plugin still waits for a word.
        lost = len(acts) - 1
        need([x["accepted"] for x in acts] == [True] + [False] * lost, f"{what}：{acts}")
        need(1 <= lost <= 4 and again in (lost - 1, lost), f"{what}：重新连接了 {again} 次：{acts}")
        told = [m for s in steps if s["ok"] for m in s["made"]]
        need(told == [("学校", "出 单牌（3）")], f"{what}：告诉她的不对：{told}")
    # The last move of a game counts, and neither the word nor the end of the game gets here.
    await _quiet(rig)
    await rig.school("play_seconds", seconds=60)
    await rig.school("unheard", student="a", times=1, after=1)
    steps, acts, again = await _one_game(rig, "最后一手", 1)
    need(again == 1 and len(acts) == 2, f"最后一手：重新连接了 {again} 次：{acts}")
    need(not [m for s in steps for m in s["made"]], f"最后一手：说成了代出：{steps}")
    await until("回到没有牌局", lambda: _gone(rig), 60)
    await _quiet(rig)
    await a.say("/school square on")


async def _gone(rig: Rig) -> bool:
    return ["a", "club"] not in (await rig.school("state"))["online"]
