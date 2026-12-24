"""Moves made for the student at the table, by the plugin or by the school: it is told of each once, of the right one,
and again when the step that told it got no answer. Every way they can cross."""

import asyncio

import pytest
from test_clubtable import (
    OVER,
    SEATS,
    Fake,
    game,
    make,
    room,
    settle,
    welcome,
    your_turn,
)
from test_diary import again, book  # noqa: F401 - a fixture

from school.diary import Diary
from school.doudizhu import turn_prompt
from school.outcome import Unsaid

GOOD = "1. 单牌（3）"
OK = {"type": "ack", "ok": True}
MOVE = {"name": "单牌", "type": "single", "cards": ["3"]}
OTHER = {"name": "单牌", "type": "single", "cards": ["4"]}
BY_PLUGIN, BY_SCHOOL = "这一手由插件代出：", "这一手由学校代出："


def no(code):
    return {"type": "ack", "ok": False, "error": {"code": code}}


def failed():
    return Unsaid(True)  # it was asked: timed out, an error, or nothing in the answer


def bid(turn=1, value=0, auto=None):
    return {"kind": "bid", "seat": 2, "bid": value, "turn": turn, "auto": auto}


def play(turn, move=MOVE, auto=None):
    return {"kind": "play", "seat": 2, "turn": turn, "move": move, "cardsLeft": 9, "multiplier": 1, "auto": auto}


class Table:
    """A table with a diary on disk, the student's answers in `replies` (every turn asked takes one)."""

    def __init__(self, tmp_path, replies=(), game_id=1024):
        self.path, self.game_id, self.seq = tmp_path, game_id, 10
        self.fake = Fake(replies=list(replies))
        self.results = []
        self.start()

    def start(self):
        """The plugin starts (again): what is not on disk is gone."""
        self.table = make(self.fake)
        self.diary = Diary(self.path, clock=self.fake.clock)
        self.diary.data["school_conv"] = "school"
        self.table._diary, self.table._tell_over = self.diary, self.tell_over
        self.table.handle(welcome(room()))

    async def tell_over(self, item, text):
        self.results.append(list(self.diary.plays(int(item["id"].split(":")[1])).values()))

    async def deal(self):
        await self.event({"kind": "dealt", "gameId": self.game_id, "seats": SEATS, "firstBidder": 2})

    async def event(self, e, replayed=False):
        self.seq += 1
        self.table.handle(game(e, self.seq, replayed))
        await settle()

    async def turn(self, n, phase="play", **more):
        self.table.handle(your_turn(n, phase, **{"gameId": self.game_id, **more}))
        await settle(60)

    @property
    def told(self):
        """What each step told it of moves it did not make."""
        texts = [t for p, t, _ in self.fake.asked if p == "turn"]
        return [[x for x in t.splitlines() if "代出：" in x] for t in texts]


@pytest.fixture
async def at_table(tmp_path):
    async def sit(*replies, **more):
        t = Table(tmp_path, replies, **more)
        await settle()
        await t.deal()
        return t

    return sit


# 1. by the plugin; the school's word first, or the next turn first


@pytest.mark.parametrize("phase", ["bid", "play"])
@pytest.mark.parametrize("next_first", [False, True])
async def test_by_the_plugin_is_told_at_the_next_step(at_table, phase, next_first):
    t = await at_table(failed(), GOOD, GOOD)
    word, inner = asyncio.Event(), t.table._send

    async def slow(body):
        if next_first and body["type"] in ("bid", "play"):
            t.table._send = inner
            await word.wait()
        return await inner(body)

    t.table._send = slow
    await t.turn(1, phase)
    await t.turn(4)
    word.set()
    await settle()
    await t.turn(7)
    what = "叫 0 分（不叫）" if phase == "bid" else "出 单牌（3）"
    assert t.told == [[], [BY_PLUGIN + what], []]
    assert t.diary.plays(1024) == {}


@pytest.mark.parametrize("over", ["before the word", "all shown again"])
async def test_what_comes_after_the_end_does_not_bring_it_back(at_table, over):
    """The word about a move that was told already comes when the game is over, or the school shows the game again."""
    t = await at_table(failed(), GOOD)
    word, inner = asyncio.Event(), t.table._send

    async def slow(body):
        if body["type"] == "play":
            t.table._send = inner
            await word.wait()
        return await inner(body)

    t.table._send = slow
    await t.turn(1)
    await t.turn(4)
    if over == "all shown again":
        word.set()
    await t.event(play(4))
    await t.event(OVER)
    word.set()
    await settle()
    if over == "all shown again":
        await t.event({"kind": "dealt", "gameId": 1024, "seats": SEATS, "firstBidder": 2}, replayed=True)
        await t.event(play(1, auto=None), replayed=True)
        await t.event(OVER, replayed=True)
    assert t.told == [[], [BY_PLUGIN + "出 单牌（3）"]]
    assert not any(t.results) and t.diary.plays(1024) == {} and t.diary.open_game is None


async def test_the_moves_of_the_school_shown_again_after_the_end_are_not_new(at_table):
    t = await at_table(GOOD)
    await t.event(play(1, auto="timeout"))
    await t.turn(4)
    await t.event(OVER)
    for e in ({"kind": "dealt", "gameId": 1024, "seats": SEATS, "firstBidder": 2}, play(1, auto="timeout"), OVER):
        await t.event(e, replayed=True)
    assert t.told == [[BY_SCHOOL + "出 单牌（3）"]]
    assert not any(t.results) and t.diary.plays(1024) == {}


# 2. by the school


@pytest.mark.parametrize("auto", ["timeout", "trustee"])
@pytest.mark.parametrize(
    ("made", "what"), [(bid(1), "叫 0 分（不叫）"), (play(1), "出 单牌（3）"), ({**play(1), "kind": "pass"}, "不要")]
)
async def test_by_the_school_is_told_at_the_next_step(at_table, auto, made, what):
    t = await at_table(GOOD, GOOD)
    await t.event({**made, "auto": auto})
    await t.turn(4)
    await t.event({**made, "auto": auto}, replayed=True)
    await t.turn(7)
    assert t.told == [[BY_SCHOOL + what], []]


# 3. both


@pytest.mark.parametrize("event_first", [False, True])
async def test_the_school_was_faster_than_the_plugin(at_table, event_first):
    t = await at_table(failed(), GOOD, GOOD)
    inner = t.table._send
    theirs = play(1, OTHER, "timeout")

    async def refuse(body):
        t.table._send = inner
        if event_first:
            await t.event(theirs)
        return no("stale_turn")

    t.table._send = refuse
    await t.turn(1)
    if not event_first:
        assert t.diary.plays(1024) == {}
        await t.event(theirs)
    await t.turn(4)
    await t.turn(7)
    assert t.told == [[], [BY_SCHOOL + "出 单牌（4）"], []]


async def test_what_the_school_wrote_down_is_what_is_told(at_table):
    t = await at_table(failed(), GOOD)
    await t.turn(1)
    await t.event(play(1, OTHER))
    await t.turn(4)
    assert t.told == [[], [BY_PLUGIN + "出 单牌（4）"]]


# 4. more than one in a row


@pytest.mark.parametrize("n", [2, 3])
@pytest.mark.parametrize("bad", [failed, lambda: Unsaid(False), lambda: None])
async def test_several_in_a_row_are_all_told(at_table, n, bad):
    t = await at_table(*[bad() for _ in range(n)], GOOD, GOOD)
    for k in range(n + 2):
        await t.turn(1 + 3 * k, "play" if k else "bid")
    first, rest = BY_PLUGIN + "叫 0 分（不叫）", BY_PLUGIN + "出 单牌（3）"
    assert t.told[n] == [first, *[rest] * (n - 1)] and t.told[n + 1] == []


# 5. - 7. refused, no word, and what settles it


@pytest.mark.parametrize("code", ["stale_turn", "not_your_turn", "bad_request"])
async def test_a_move_the_school_did_not_take_is_not_told(at_table, code):
    t = await at_table(failed(), GOOD)
    t.fake.acks["play"] = [no(code)]
    await t.turn(1)
    await t.turn(4)
    assert t.told == [[], []] and t.diary.plays(1024) == {}


@pytest.mark.parametrize("code", ["disconnected", "timeout"])
async def test_nobody_knows_whether_it_got_there(at_table, code):
    t = await at_table(failed())
    t.fake.acks["play"] = [no(code)]
    await t.turn(1)
    await t.event(OVER)
    assert t.results == [[BY_PLUGIN + "出 单牌（3），不确定有没有发出去"]]


HISTORY = {"gameId": 1024, "phase": "playing", "bids": [], "landlord": 0}


@pytest.mark.parametrize("how", ["event", "history", "next turn", "ack"])
async def test_what_is_known_later_is_not_called_unsure(at_table, how):
    t = await at_table(failed(), GOOD)
    if how != "ack":
        t.fake.acks["play"] = [no("disconnected")]
    await t.turn(1)
    if how == "event":
        await t.event(play(1), replayed=True)
        assert list(t.diary.plays(1024).values()) == [BY_PLUGIN + "出 单牌（3）"]
    step = {"turn": 1, "seat": 2, "action": "play", "move": MOVE, "auto": None}
    await t.turn(4, table={**HISTORY, "history": [step] if how == "history" else []})
    assert t.told == [[], [BY_PLUGIN + "出 单牌（3）"]]


async def test_the_record_of_the_deal_says_it_was_the_school(at_table):
    """Cut off meanwhile, and the school does not show the missed events again: they stand in the next turn."""
    t = await at_table(failed(), GOOD, GOOD)
    t.fake.acks["play"] = [no("disconnected")]
    await t.turn(1)
    steps = [
        {"turn": 1, "seat": 2, "action": "play", "move": OTHER, "auto": "timeout"},
        {"turn": 2, "seat": 0, "action": "pass", "auto": "timeout"},
        {"turn": 4, "seat": 2, "action": "pass", "auto": "trustee"},
    ]
    await t.turn(7, table={**HISTORY, "history": steps})
    await t.turn(10, table={**HISTORY, "history": steps})
    assert t.told == [[], [BY_SCHOOL + "出 单牌（4）", BY_SCHOOL + "不要"], []]


# 8. something changes while it is thinking


async def test_only_what_it_was_given_is_crossed_out(at_table):
    def meanwhile(fake):
        t.diary.play_sent(1024, 4, "出 单牌（3）")  # one more
        t.diary.play_result(1024, 1, False)  # one taken back (no such order from the school)
        return GOOD

    t = await at_table(failed(), meanwhile, GOOD)
    await t.turn(1, "bid")
    t.diary.play_seen(1024, 2, "不要", by_school=True)
    await t.turn(3)
    assert t.told[1] == [BY_PLUGIN + "叫 0 分（不叫）", BY_SCHOOL + "不要"]
    assert list(t.diary.plays(1024)) == ["1024:4"]


async def test_one_known_otherwise_meanwhile_is_told_as_it_was(at_table):
    t = await at_table(failed(), lambda _: t.diary.play_seen(1024, 1, "叫 1 分", by_school=True) or GOOD, GOOD)
    await t.turn(1, "bid")
    await t.turn(4)
    await t.turn(7)
    assert t.told == [[], [BY_PLUGIN + "叫 0 分（不叫）"], [BY_SCHOOL + "叫 1 分"]]


# 9. asked again in the same step


async def test_an_answer_that_cannot_be_used_was_an_answer(at_table):
    t = await at_table(failed(), "嗯……", "我再想想", GOOD, GOOD)
    await t.turn(1)
    await t.turn(4)
    await t.turn(7)
    assert t.told == [[], [BY_PLUGIN + "出 单牌（3）"], [], [], []]


async def test_a_step_in_which_it_only_used_a_tool_told_it(at_table):
    t = await at_table(failed(), "", GOOD, GOOD)  # "": no words, and a tool was used
    for n, phase in ((1, "bid"), (4, "play"), (7, "play"), (10, "play")):
        await t.turn(n, phase)
    # The bid once; the card is a new one: the plugin played it because no words came.
    assert t.told == [[], [BY_PLUGIN + "叫 0 分（不叫）"], [BY_PLUGIN + "出 单牌（3）"], []]


# 10. its conversation cannot be opened


async def test_not_to_be_opened_and_then_open_again(at_table):
    t = await at_table(Unsaid(False), Unsaid(False), GOOD, GOOD)
    for n, phase in ((1, "bid"), (4, "play"), (7, "play"), (10, "play")):
        await t.turn(n, phase)
    assert t.told[2:] == [[BY_PLUGIN + "叫 0 分（不叫）", BY_PLUGIN + "出 单牌（3）"], []]


# 11. the game is over


@pytest.mark.parametrize("by", ["plugin", "school"])
async def test_the_last_move_goes_with_the_result(at_table, by):
    t = await at_table(failed())
    if by == "plugin":
        await t.turn(1)
    await t.event(play(1, auto=None if by == "plugin" else "timeout"))
    await t.event(OVER)
    assert t.results == [[(BY_PLUGIN if by == "plugin" else BY_SCHOOL) + "出 单牌（3）"]]


def test_the_result_takes_the_moves_with_it_when_it_was_answered(book):  # noqa: F811
    book.game_begins(1, [])
    for n in (1, 4):
        book.play_seen(1, n, "不要", by_school=True)
    book.play_seen(2, 1, "叫 0 分（不叫）", by_school=True)
    it = book.game_over(1, end=book.clock(), facts={"result": "win", "line": "赢了。"})
    book.claim("school", "t1", [it["id"]])
    book.finish("t1", False, owner_chat=False)
    assert len(book.plays(1)) == 2
    book.claim("home", "t2", [it["id"]])
    book.finish("t2", True)  # told in a private chat: those are not told there
    assert len(book.plays(1)) == 2 and "代出" not in "\n".join(book.lines(book.for_owner_chat("home2"), "home2"))
    book.claim("school", "t3", [it["id"]])
    book.finish("t3", True, owner_chat=False)
    assert book.plays(1) == {} and len(book.plays(2)) == 1


# 12. a restart


async def test_a_restart_before_it_was_told(at_table):
    t = await at_table(failed(), GOOD, GOOD)
    await t.turn(1, "bid")
    t.start()
    await t.event(bid(1), replayed=True)
    await t.turn(4)
    t.start()  # and one after
    await t.event(bid(1), replayed=True)
    await t.turn(7)
    assert t.told == [[], [BY_PLUGIN + "叫 0 分（不叫）"], []]


async def test_a_restart_after_a_move_of_the_school_was_told(at_table):
    t = await at_table(GOOD, GOOD)
    await t.event(bid(1, auto="timeout"))
    await t.turn(4)
    t.start()
    step = {"turn": 1, "seat": 2, "action": "bid", "bid": 0, "auto": "timeout"}
    await t.event(bid(1, auto="timeout"), replayed=True)
    await t.turn(7, table={**HISTORY, "history": [step]})
    assert t.told == [[BY_SCHOOL + "叫 0 分（不叫）"], []]


@pytest.mark.parametrize("replayed", [False, True])
async def test_the_school_plays_the_last_one_after_a_restart(at_table, replayed):
    """No turn of its own comes any more, and the deal is not shown again."""
    t = await at_table(GOOD)
    await t.turn(1)
    t.start()
    await t.event(play(4, auto="timeout"), replayed)
    await t.event(OVER, replayed)
    assert t.results == [[BY_SCHOOL + "出 单牌（3）"]]


async def test_killed_while_the_move_was_on_its_way(at_table):
    t = await at_table(failed(), GOOD)

    async def killed(body):
        await asyncio.Event().wait()

    t.table._send = killed
    await t.turn(1)
    t.table.stop()
    await settle()
    t.start()
    await t.turn(4)
    assert t.told == [[], [BY_PLUGIN + "出 单牌（3）"]]


# 13. another game, another student


async def test_two_games_in_a_row_do_not_mix(at_table):
    t = await at_table(failed(), GOOD, GOOD)
    await t.turn(1)
    await t.event(OVER)
    t.game_id = 1025
    await t.deal()
    await t.turn(1, "bid")
    await t.event({**play(4), "auto": "timeout"})
    await t.turn(7)
    assert t.results == [[BY_PLUGIN + "出 单牌（3）"]]
    assert t.told == [[], [], [BY_SCHOOL + "出 单牌（3）"]]


async def test_what_happens_at_other_seats_is_not_its_own(at_table, tmp_path):
    t = await at_table(GOOD)
    await t.event({**bid(1, auto="timeout"), "seat": 0})
    step = {"turn": 2, "seat": 1, "action": "pass", "auto": "trustee"}
    await t.turn(3, table={**HISTORY, "history": [step]})
    assert t.told == [[]] and t.diary.plays(1024) == {}
    assert Diary(tmp_path / "b").plays(1024) == {}  # every student has files of its own


# 14. cut off, and the school asks for the same step again


@pytest.mark.parametrize("then", ["itself", "plugin", "school", "it had counted"])
async def test_asked_again_for_the_step_that_got_lost(at_table, then):
    t = await at_table(failed(), GOOD if then == "itself" else failed(), GOOD)
    acks = {"itself": OK, "plugin": OK, "school": no("stale_turn"), "it had counted": no("stale_turn")}
    t.fake.acks["play"] = [no("disconnected"), acks[then]]
    await t.turn(1)
    await t.turn(1)
    assert t.told == [[], []]  # nothing stands for a step it is asked for
    if then == "school":
        await t.event(play(1, OTHER, "timeout"))
    elif then == "it had counted":
        await t.event(play(1))
    await t.turn(4)
    want = {"itself": [], "school": [BY_SCHOOL + "出 单牌（4）"]}
    assert t.told[2] == want.get(then, [BY_PLUGIN + "出 单牌（3）"])


# 15. its own move, whose receipt got lost (every way that can go: test_no_word.py)


@pytest.mark.parametrize("event_first", [False, True])
async def test_its_own_move_was_the_one_that_counted(at_table, event_first):
    moves = [{"id": 1, **MOVE}, {"id": 2, **OTHER}]
    t = await at_table("2. 单牌（4）", GOOD)
    inner, sent = t.table._send, []

    async def send(body):
        sent.append(body.get("moveId"))
        t.table._send = inner
        if event_first:
            await t.event(play(1, OTHER))
        return no("timeout")

    t.table._send = send
    await t.turn(1, moves=moves)
    if not event_first:
        await t.event(play(1, OTHER))
    assert sent == [2]  # the plugin puts nothing in its place
    await t.turn(4)
    assert t.told == [[], []]


@pytest.mark.parametrize("then", ["the word", "the next turn", "a restart"])
async def test_its_own_move_after_one_for_it_got_lost(at_table, then):
    """The plugin's never got there, the school asks again, and the word about its own comes late."""
    moves = [{"id": 1, **MOVE}, {"id": 2, **OTHER}]
    t = await at_table(failed(), "2. 单牌（4）", GOOD)
    word, inner, sent = asyncio.Event(), t.table._send, []

    async def send(body):
        sent.append(body.get("moveId"))
        if len(sent) == 1:
            return no("disconnected")
        t.table._send = inner
        await word.wait()
        return OK

    t.table._send = send
    await t.turn(1, moves=moves)
    await t.turn(1, moves=moves)
    if then == "a restart":
        t.table.stop()
        t.start()
    await t.event(play(1, OTHER))
    if then == "the word":
        word.set()
    await t.turn(4)
    word.set()
    await settle()
    assert sent == [1, 2] and t.told == [[], [], []] and t.diary.plays(1024) == {}


async def test_its_own_move_did_not_get_there(at_table):
    """The school asks again, and it has no answer any more: only then the plugin plays."""
    moves = [{"id": 1, **MOVE}, {"id": 2, **OTHER}]
    t = await at_table("2. 单牌（4）", failed(), GOOD)
    t.fake.acks["play"] = [no("timeout"), OK]
    await t.turn(1, moves=moves)
    assert t.fake.types().count("play") == 1
    await t.turn(1, moves=moves)
    await t.event(play(1, MOVE))
    await t.turn(4)
    assert t.told == [[], [], [BY_PLUGIN + "出 单牌（3）"]]


# 16. an answer after the time was up


async def test_an_answer_that_came_too_late_does_not_count(at_table):
    late = failed()
    late.late = True
    t = await at_table(failed(), late, GOOD)
    for n in (1, 4, 7):
        await t.turn(n)
    assert t.told[1:] == [[BY_PLUGIN + "出 单牌（3）"], [BY_PLUGIN + "出 单牌（3）"] * 2]


# 18. (17 is in test_session.py) the result could not be sent back for a long time


def test_a_result_told_with_another_step_has_the_moves_with_it(book):  # noqa: F811
    for n in range(1, 8):
        book.game_begins(n, [])
        book.play_seen(n, 1, f"叫 {n} 分", by_school=True)
        it = book.game_over(n, end=book.clock() + n, facts={"result": "win", "line": "赢了。"})
        for _ in range(4):
            book.back_done(it["id"], False)
    book.clock.t += 60
    pack = book.for_school("school")
    lines = "\n".join(book.lines(pack, "school"))
    assert all(lines.count(f"{BY_SCHOOL}叫 {n} 分") == 1 for n in range(1, 8))
    book.claim("school", "t1", pack.ids())
    book.finish("t1", True, owner_chat=False)
    assert not book.data["plays"] and not book.for_school("school")


def test_a_file_from_before_starts(book, tmp_path):  # noqa: F811
    for key in ("carried", "seeing"):
        del book.data[key]
    book.data["plays"] = [{"game": 1, "text": "这一手由插件代出：不要"}]
    book.save()
    b = again(book, tmp_path)
    b.play_seen(1, 4, "不要", by_school=True)
    assert not b.damaged and list(b.plays(1)) == ["1:4"] and b.seen_all("class") is None


def test_moves_are_kept_for_two_weeks(book, tmp_path):  # noqa: F811
    book.play_sent(1, 1, "不要")
    b = again(book, tmp_path)
    assert list(b.plays(1).values()) == [BY_PLUGIN + "不要，不确定有没有发出去"]
    b.clock.t += 14 * 86400 + 60
    b.save()
    assert b.plays(1) == {}


def test_the_prompt_has_them_in_a_part_of_their_own():
    text = turn_prompt(your_turn(4, "play"), {}, played_for=[BY_PLUGIN + "不要"])
    assert "【前面不是你自己出的】\n这一手由插件代出：不要" in text
