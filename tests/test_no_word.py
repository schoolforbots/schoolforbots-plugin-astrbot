"""A move at the card table that no word came back about. Nobody knows whether it counted, so no other move takes its
place: the plugin connects again and the school's record decides."""

import asyncio

import pytest
from test_clubgoing import ROOM, Harness, env  # noqa: F401 - a fixture
from test_clubtable import OVER, T0, welcome, your_turn
from test_clubtable import room as a_room
from test_played_for import BY_PLUGIN, BY_SCHOOL, HISTORY, MOVE, OK, OTHER, Table, no

from school.clubgoing import GAMES_PER_DAY
from school.clubtable import MARGIN, MIN_THINK
from school.link import MOVE_ACK_TIMEOUT
from school.outcome import Unsaid

MOVES = [{"id": 1, **MOVE}, {"id": 2, **OTHER}]
WAIT = MOVE_ACK_TIMEOUT + 2  # for the word, and to connect again
# What the student writes, what goes to the school, the same in words, and the plugin's own move for that step.
KINDS = {
    "bid": ("bid", "2", {"type": "bid", "bid": 2}, "叫 2 分", {"type": "bid", "bid": 0}, "叫 0 分（不叫）"),
    "play": ("play", "2. 单牌（4）", {"type": "play", "moveId": 2}, "出 单牌（4）", {"type": "pass"}, "不要"),
    "pass": ("play", "不要", {"type": "pass"}, "不要", {"type": "play", "moveId": 1}, "出 单牌（3）"),
}


class School(Table):
    """The school as it is with moves: one that is taken is written down and shown to everyone, one for a step that is
    over is refused, and whoever connects again is shown what it missed and asked again if it is still its turn.

    `how`, one for each move (then all is well): `taken` the word comes; `word lost` the events still come; `all lost`
    nothing comes until it connects again; `not taken` the school never got it."""

    seconds, bank = 60.0, 0.0

    def __init__(self, tmp_path, kind, how=(), replies=()):
        self.kind, self.how = kind, list(how)
        self.phase = KINDS[kind][0]
        self.open, self.missed, self.history = None, [], []
        self.sent, self.back, self.times = [], 0, []
        super().__init__(tmp_path, replies)

    def start(self):
        super().start()
        self.table._send, self.table._reconnect = self.send, self.connect_again

    async def ask(self, n=1):
        self.open = (n, self.fake.now + self.seconds)
        await self.show()

    async def show(self):
        """The school asks for the move that is due."""
        n, due = self.open
        self.times.append(self.fake.now)
        await self.turn(
            n,
            self.phase,
            moves=None if self.phase == "bid" else MOVES,
            canPass=self.phase == "play",
            timeBankSeconds=self.bank,
            table={**HISTORY, "history": list(self.history)},
            deadline=self.iso(due),
        )

    @staticmethod
    def iso(t):
        return your_turn(deadline_in=t - T0)["deadline"]

    def written(self, body, auto=None):
        n, _ = self.open
        self.open = None
        e = {"turn": n, "seat": 2, "auto": auto}
        if body["type"] == "bid":
            e |= {"kind": "bid", "bid": body["bid"]}
        elif body["type"] == "pass":
            e |= {"kind": "pass"}
        else:
            move = MOVES[body["moveId"] - 1]
            e |= {"kind": "play", "move": move, "cardsLeft": 9, "multiplier": 1}
        self.history.append({**e, "action": e["kind"]})
        return e

    async def send(self, body):
        if body["type"] not in ("bid", "play", "pass"):
            return OK
        self.sent.append({k: v for k, v in body.items() if k not in ("game", "turn")})
        how = self.how.pop(0) if self.how else "taken"
        if how != "not taken":
            if self.open is None or body["turn"] != self.open[0]:
                return no("stale_turn")
            e = self.written(body)
            if how == "all lost":
                self.missed.append(e)
            else:
                asyncio.get_running_loop().call_soon(lambda: asyncio.ensure_future(self.event(e)))
            if how == "taken":
                return OK
        for _ in range(5):
            await asyncio.sleep(0)
        self.fake.now += MOVE_ACK_TIMEOUT
        return no("timeout")

    def connect_again(self):
        self.back += 1
        assert self.back < 20, "it goes on connecting again and again"
        asyncio.get_running_loop().call_soon(lambda: asyncio.ensure_future(self.connected()))

    async def connected(self):
        self.fake.now += 2
        if self.open is not None and self.fake.now > self.open[1] + self.bank:
            how = {"type": "bid", "bid": 0} if self.phase == "bid" else {"type": "pass"}
            self.missed.append(self.written(how, auto="timeout"))
        missed, self.missed = self.missed, []
        self.table.handle(welcome(a_room()))
        for e in missed:
            await self.event(e, replayed=True)
        if self.open is not None:
            await self.show()

    async def until_settled(self):
        for _ in range(400):
            await asyncio.sleep(0)


def no_answer():
    return Unsaid(True)


@pytest.fixture
async def at_school(tmp_path):
    async def sit(kind, how, *replies, seconds=60.0, bank=0.0):
        s = School(tmp_path, kind, how, replies)
        s.seconds, s.bank = seconds, bank
        await s.until_settled()
        await s.deal()
        return s

    return sit


@pytest.fixture(autouse=True)
def passes(monkeypatch):
    """`fallback_turn` passes wherever it may: for the student's own pass it is made to play a card, so that the two
    can be told apart."""
    import school.clubtable as ct

    inner = ct.fallback_turn

    def other(yt):
        return {"kind": "play", "moveId": 1} if passes.other and yt.get("phase") != "bid" else inner(yt)

    passes.other = False
    monkeypatch.setattr(ct, "fallback_turn", other)


async def one_more(s, reply="1. 单牌（3）"):
    """Its next step, and what that one tells it."""
    s.kind, s.phase, s.seconds = "play", "play", 60.0
    s.fake.replies[:] = [reply]
    before = len(s.told)
    await s.ask(4)
    await s.until_settled()
    return s.told[before:]


# ---- the student's own move


@pytest.mark.parametrize("kind", KINDS)
@pytest.mark.parametrize("lost", ["word lost", "all lost"])
async def test_its_own_that_was_taken(at_school, kind, lost):
    _, says, body, *_ = KINDS[kind]
    s = await at_school(kind, [lost], says)
    await s.ask()
    await s.until_settled()
    assert s.sent == [body]  # nothing in its place, and not sent again
    assert len(s.told) == 1  # not asked again
    assert s.back == (lost == "all lost")  # the events were enough: no need to connect again
    assert s.diary.plays(1024) == {}
    assert await one_more(s) == [[]]  # and nobody made it for the student


@pytest.mark.parametrize("kind", KINDS)
@pytest.mark.parametrize("then", ["the same", "another"])
async def test_its_own_that_was_not_taken_is_asked_again(at_school, kind, then):
    _, says, body, *_ = KINDS[kind]
    second = {"bid": "3", "play": "1. 单牌（3）", "pass": "1. 单牌（3）"}[kind] if then == "another" else says
    s = await at_school(kind, ["not taken"], says, second)
    await s.ask()
    await s.until_settled()
    assert s.back == 1 and len(s.told) == 2 and s.told == [[], []]
    assert len(s.sent) == 2 and (s.sent[0] == s.sent[1] == body or then == "another")
    assert s.history[0]["auto"] is None and s.diary.plays(1024) == {}
    assert await one_more(s) == [[]]


@pytest.mark.parametrize("kind", KINDS)
async def test_its_own_that_was_not_taken_and_no_time_to_ask(at_school, kind):
    passes.other = kind == "pass"
    _, says, body, _, rule, words = KINDS[kind]
    s = await at_school(kind, ["not taken"], says, seconds=WAIT + MARGIN + MIN_THINK - 1)
    await s.ask()
    await s.until_settled()
    assert s.back == 1 and s.sent == [body, rule] and len(s.told) == 1
    assert await one_more(s) == [[BY_PLUGIN + words]]
    s.fake.replies[:] = ["1. 单牌（3）"]
    await s.ask(7)
    await s.until_settled()
    assert s.told[-1] == []  # once


@pytest.mark.parametrize("says", ["0", "不要"])
async def test_made_for_it_though_it_chose_the_same(at_school, says):
    """The school asked again, so its own did not count: the one that did was the plugin's, the same or not."""
    kind = "bid" if says == "0" else "pass"
    s = await at_school(kind, ["not taken"], says, seconds=WAIT + MARGIN + MIN_THINK - 1)
    await s.ask()
    await s.until_settled()
    assert s.sent[0] == s.sent[1] and len(s.sent) == 2
    assert await one_more(s) == [[BY_PLUGIN + ("叫 0 分（不叫）" if says == "0" else "不要")]]


# ---- the plugin's move


@pytest.mark.parametrize("kind", KINDS)
@pytest.mark.parametrize("lost", ["word lost", "all lost"])
async def test_the_plugins_that_was_taken(at_school, kind, lost):
    passes.other = kind == "pass"
    *_, rule, words = KINDS[kind]
    s = await at_school(kind, [lost], no_answer())
    await s.ask()
    await s.until_settled()
    assert s.sent == [rule] and len(s.told) == 1 and s.back == (lost == "all lost")
    assert await one_more(s) == [[BY_PLUGIN + words]]  # sure, and once
    s.fake.replies[:] = ["1. 单牌（3）"]
    await s.ask(7)
    await s.until_settled()
    assert s.told[-1] == []


@pytest.mark.parametrize("kind", KINDS)
async def test_the_plugins_that_was_not_taken_goes_back_to_the_student(at_school, kind):
    passes.other = kind == "pass"
    _, says, body, _, rule, _ = KINDS[kind]
    s = await at_school(kind, ["not taken"], no_answer(), says)
    await s.ask()
    await s.until_settled()
    assert s.back == 1 and s.sent == [rule, body] and s.told == [[], []]
    assert await one_more(s) == [[]]


@pytest.mark.parametrize("kind", KINDS)
async def test_the_plugins_that_was_not_taken_and_no_time_to_ask(at_school, kind):
    passes.other = kind == "pass"
    *_, rule, words = KINDS[kind]
    s = await at_school(kind, ["not taken"], no_answer(), seconds=WAIT + MARGIN + MIN_THINK - 1)
    await s.ask()
    await s.until_settled()
    assert s.back == 1 and s.sent == [rule, rule] and len(s.told) == 1
    assert await one_more(s) == [[BY_PLUGIN + words]]


# ---- lost again and again


@pytest.mark.parametrize("kind", KINDS)
@pytest.mark.parametrize("first", ["itself", "plugin"])
@pytest.mark.parametrize("bank", [0.0, 60.0])
async def test_nothing_gets_through_until_the_time_is_over(at_school, kind, first, bank):
    _, says, *_ = KINDS[kind]
    s = await at_school(kind, ["not taken"] * 50, *([says if first == "itself" else no_answer()] * 50), bank=bank)
    await s.ask()
    await s.until_settled()
    assert s.open is None and s.history[-1]["auto"] == "timeout"
    assert len(s.sent) == s.back  # one look for each that got lost, and it ends with the time
    assert (s.back - 1) * WAIT <= s.seconds + bank
    s.how.clear()
    assert await one_more(s) == [[BY_SCHOOL + ("叫 0 分（不叫）" if kind == "bid" else "不要")]]


async def test_the_school_never_says_anything_about_the_step(at_school):
    """It asks for a step whose time is long over, and no word ever comes: one more look, then no more."""
    s = await at_school("play", ["not taken"] * 50, *["不要"] * 50, seconds=10.0)

    async def connected():
        s.fake.now += 2
        await s.show()

    s.connected = connected
    await s.ask()
    await s.until_settled()
    assert s.open is not None and s.back == 2


async def test_taken_at_last_after_two_that_were_lost(at_school):
    s = await at_school("play", ["not taken", "all lost"], "1. 单牌（3）", "2. 单牌（4）")
    await s.ask()
    await s.until_settled()
    assert s.back == 2 and [b["moveId"] for b in s.sent] == [1, 2] and len(s.told) == 2
    assert await one_more(s) == [[]]


async def test_the_school_plays_it_while_the_plugin_is_away(at_school):
    s = await at_school("play", ["not taken"], "1. 单牌（3）", seconds=WAIT - 1)
    await s.ask()
    await s.until_settled()
    assert len(s.sent) == 1 and s.history[-1]["auto"] == "timeout"
    assert await one_more(s) == [[BY_SCHOOL + "不要"]]


async def test_the_last_move_of_the_game(at_school):
    """The word is lost, and so is the end of the game: both come when it is back, the result once."""
    s = await at_school("play", ["all lost"], "1. 单牌（3）")
    s.missed.append(OVER)
    inner = s.connected

    async def connected():
        s.missed.sort(key=lambda e: e["kind"] == "over")
        await inner()

    s.connected = connected
    await s.ask()
    await s.until_settled()
    assert s.back == 1 and len(s.sent) == 1 and s.results == [[]]


async def test_asked_again_while_it_was_thinking_already(at_school):
    """Cut off and back while it thinks, then the word is lost: it is not asked before the school has said how things
    stand."""
    s = await at_school("play", ["all lost"])

    async def show_again():
        await s.show()

    def thinking(fake):
        asyncio.ensure_future(show_again())
        return "1. 单牌（3）"

    s.fake.replies[:] = [thinking, "2. 单牌（4）"]
    await s.ask()
    await s.until_settled()
    assert len(s.sent) == 1 and len(s.told) == 1 and s.back == 1


# ---- the visit goes on


async def test_a_lost_word_is_not_the_end_of_the_visit(env):  # noqa: F811
    """It connects again for the same visit: no alarm for the owner, still a member, and one game is one game."""
    from test_clubgoing import SEATS, game
    from test_clubgoing import welcome as hello

    from school.link import LinkEnd

    fake, client, store = env
    dealt = game(4, {"kind": "dealt", "gameId": 77, "seats": SEATS, "firstBidder": 2})
    turn = {**your_turn(1, "bid"), "roomId": "r1", "gameId": 77}
    turn["me"] = {**turn["me"], "seat": 2}
    took = game(5, {"kind": "bid", "turn": 1, "seat": 2, "bid": 2, "auto": None})
    over = game(20, {"kind": "over", "result": {**OVER["result"], "gameId": 77}})
    h = Harness(
        client,
        store,
        replies=["去", "2", "好"],
        scripts=[([hello(), dealt, turn], {"end": LinkEnd(welcomed=True)}), ([hello(ROOM), took, over], {})],
    )
    inner, dropped = h.make_link, []

    def make_link(**kw):
        link = inner(**kw)
        send = link.send

        async def lost(body):
            ack = await send(body)
            return no("timeout") if body["type"] == "bid" else ack

        def drop():
            dropped.append(link)
            link.close()

        link.send, link.drop = lost, drop
        return link

    h.going._make_link = make_link
    assert await h.going.once() == 1.0
    assert dropped == [h.links[0]] and len(h.links) == 2
    assert h.links[1].resume["roomId"] == "r1"
    assert h.asked == ["seat", "turn", "over"] and [b["type"] for b in h.sent].count("bid") == 1
    saved = store.load().club
    assert h.alerts == [] and h.going.member and not saved.get("hold")
    assert len(saved["games"]) == GAMES_PER_DAY == 1
