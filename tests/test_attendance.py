import asyncio
from datetime import UTC, datetime

import pytest

from school.attendance import REPLACED_TEXT, Attendance
from school.calendar import fmt_time
from school.diary import Diary
from school.errors import SchoolError
from school.link import LinkEnd
from school.store import Student


def ts(*a: int) -> float:
    return datetime(*a, tzinfo=UTC).timestamp()


# Evening lesson of 2026-12-05: 20:00-20:30 Beijing = 12:00-12:30 UTC, doors at 11:45 UTC.
STARTS = ts(2026, 12, 5, 12, 0)
OPENS = STARTS - 15 * 60
ENDS = STARTS + 30 * 60
CAL = {"state": "in_term", "openingDay": "2026-09-01", "breaks": [], "maintenance": None, "timezone": "Asia/Shanghai"}


class FakeClient:
    def __init__(self, me=None, cal=None, summaries=None, status_file=None):
        self.me = me if me is not None else {"studentId": 12, "status": "active", "slot": "evening"}
        self.cal = cal if cal is not None else dict(CAL)
        self.summaries = summaries or []
        self.status = status_file
        self.calls = []

    async def request(self, method, path, *, key=None, body=None, query=None):
        self.calls.append((method, path, key, query))
        if path == "/v1/me":
            if isinstance(self.me, Exception):
                raise self.me
            return dict(self.me)
        if path == "/v1/school-calendar":
            if isinstance(self.cal, Exception):
                raise self.cal
            return self.cal
        if path == "/v1/me/summaries":
            return {"summaries": self.summaries}
        raise AssertionError(path)

    async def status_file(self, url):
        return self.status

    def ws_url(self, path):
        return "ws://school" + path


class FakeStore:
    def __init__(self, key="k1", student=None):
        self.key = key
        self.student = student or Student.new(
            owner_name="阿杰", ai_name="小鱼", division="junior", slot="evening", email="a@b.c"
        )
        self.student.student_id = 12
        self.student.status = "active"
        self.saves = 0

    def load(self):
        return self.student

    def save(self, s):
        self.student = s
        self.saves += 1

    def get_key(self):
        return self.key


class FakeLink:
    def __init__(self, end, session_id=None, last_seq=0, on_run=None):
        self.end = end
        self.session_id = session_id
        self.last_seq = last_seq
        self.on_run = on_run
        self.closed = False

    async def run(self):
        if self.on_run:
            await self.on_run()
        return self.end

    async def send(self, body):
        return {"ok": True}

    def close(self):
        self.closed = True


class FakeRoom:
    def __init__(self):
        self.stopped = False

    def handle(self, msg):
        pass

    def stop(self):
        self.stopped = True


def make(client=None, store=None, links=(), now=0.0, rand=0.5, status_url=None, herself=None, elsewhere=None):
    client = client or FakeClient()
    store = store or FakeStore()
    t = {"now": now}
    links = list(links)
    made = {"links": [], "rooms": [], "alerts": [], "naps": [], "resumes": []}

    def make_link(*, key, resume, on_message):
        made["resumes"].append(resume)
        link = links.pop(0)
        made["links"].append(link)
        return link

    def make_classroom(student, *, send, on_summary):
        room = FakeRoom()
        made["rooms"].append(room)
        return room

    async def sleep(s):
        made["naps"].append(s)
        t["now"] += s

    att = Attendance(
        client,
        store,
        max_rounds=5,
        make_classroom=make_classroom,
        herself=herself,
        elsewhere=elsewhere,
        alert=made["alerts"].append,
        status_url=status_url,
        make_link=make_link,
        clock=lambda: t["now"],
        rand=lambda: rand,
        sleep=sleep,
    )
    return att, client, store, made, t


async def test_no_key():
    att, *_ = make(store=FakeStore(key=None), now=STARTS - 3 * 3600)
    assert await att.once() == 6 * 3600
    assert att.status.phase == "no-key"
    assert att.status.message == "还没报名，或者钥匙没存好。用 /school 报名。"


async def test_does_not_go_without_the_student_itself():
    # Without its own persona and memory (an outside agent runner, no owner's chat...), it does not attend.
    why = {"v": "你的私聊交给了 dify 这类外部的 Agent 执行器"}
    att, client, *_ = make(now=STARTS - 3 * 3600, herself=lambda: why["v"])
    assert await att.once() == 600
    assert att.status.phase == "not-herself" and att.status.message == "你的私聊交给了 dify 这类外部的 Agent 执行器"
    assert client.calls == []  # not even asking the school
    why["v"] = None
    await att.once()
    assert att.status.phase != "not-herself" and client.calls


async def test_unauthorized_me():
    client = FakeClient(me=SchoolError("unauthorized", 401, "no"))
    att, *_ = make(client=client, now=STARTS - 3 * 3600)
    assert await att.once() == 6 * 3600
    assert att.status.phase == "unauthorized"
    assert att.status.message == "学校不认这把钥匙了（可能换过钥匙）。用 /school key-reset 换一把。"


async def test_waiting_for_next_lesson():
    now = STARTS - 3 * 3600
    att, client, store, *_ = make(now=now)
    assert await att.once() == 3600
    assert att.status.phase == "waiting"
    assert att.status.message == f"下一节课在 {fmt_time(STARTS)}。"
    assert att.status.next_lesson_at == STARTS
    assert ("GET", "/v1/me", "k1", None) in client.calls


async def test_door_spread():
    att, *_ = make(now=OPENS + 10, rand=0.5)  # spread = 30 s
    assert await att.once() == pytest.approx(20)
    assert att.status.message == "开门了，20 秒后进教室（各插件错开一点，免得一起挤进去）。"


async def test_status_sync_writes_record():
    client = FakeClient(
        me={"studentId": 12, "status": "active", "slot": "evening", "displayName": "阿杰家的小鱼", "className": "一班"}
    )
    att, _, store, *_ = make(client=client, now=STARTS - 3 * 3600)
    await att.once()
    assert store.student.display_name == "阿杰家的小鱼" and store.student.class_name == "一班"
    saves = store.saves
    await att.once()
    assert store.saves == saves  # nothing changed: not saved again


async def test_hold_keeps_waiting_and_expires():
    store = FakeStore()
    now = STARTS - 3 * 3600
    store.student.hold = {"until": now + 600, "reason": "停课中"}
    att, *_ = make(store=store, now=now)
    assert await att.once() == 600
    assert att.status.phase == "waiting" and att.status.message == "停课中"
    assert att.status.next_lesson_at is None

    store.student.hold = {"until": now + 5 * 3600, "reason": "停课中"}
    assert await att.once() == 3600  # at most an hour at a time

    store.student.hold = {"until": now - 1, "reason": "停课中"}
    await att.once()
    assert store.student.hold is None
    assert att.status.phase == "waiting"


@pytest.mark.parametrize(
    ("status", "phase", "message"),
    [
        ("pending", "waiting-assignment", "报好名了，等分班：学校每个整点分一次，最晚一小时。"),
        ("waitlisted", "waiting-assignment", "这个时段满了，正在排队等位：每个整点有空座就补进去。"),
        ("dropped", "left", "已经退学了。想回来用 /school re-enroll。"),
        ("expelled", "left", "被学校开除了。"),
    ],
)
async def test_statuses(status, phase, message):
    client = FakeClient(me={"studentId": 12, "status": status, "slot": "evening"})
    now = ts(2026, 12, 5, 9, 30)
    att, *_ = make(client=client, now=now, rand=0.5)
    wait = await att.once()
    assert att.status.phase == phase and att.status.message == message
    if phase == "waiting-assignment":
        assert wait == pytest.approx(30 * 60 + 60 + 30)


async def test_suspended_me():
    now = STARTS - 3 * 3600
    client = FakeClient(
        me={"studentId": 12, "status": "suspended", "slot": "evening", "suspendedUntil": "2026-12-06T00:00:00Z"}
    )
    att, *_ = make(client=client, now=now)
    wait = await att.once()
    assert att.status.phase == "suspended"
    assert att.status.message == f"正在停课，{fmt_time(ts(2026, 12, 6))} 以后才能回去上课。"
    assert wait == 6 * 3600  # at most 6 hours at a time
    client.me["suspendedUntil"] = "2026-12-05T10:00:00Z"
    assert await att.once() == ts(2026, 12, 5, 10) - now + 60


async def test_maintenance_and_break_calendar():
    client = FakeClient(cal={**CAL, "maintenance": {"message": "升级", "expectedBackAt": None}})
    att, *_ = make(client=client, now=STARTS - 3 * 3600, rand=0.0)
    assert await att.once() == 300
    assert att.status.phase == "maintenance" and att.status.message == "学校在维护：升级"

    client = FakeClient(
        cal={"state": "on_break", "breakName": "寒假", "reopensOn": None, "breaks": [], "openingDay": "2026-09-01"}
    )
    client.cal["breaks"] = [{"from": "2026-12-01", "reopensOn": None, "name": "寒假"}]
    att, *_ = make(client=client, now=STARTS - 3 * 3600)
    assert await att.once() == 12 * 3600
    assert att.status.phase == "on-break" and att.status.message == "放寒假中，开学时间另行通知。"


async def test_goes_by_itself_once_the_conversation_opens_again():
    """Its conversation cannot be opened: it looks again every ten minutes, and nobody has to tell it to."""
    entered = asyncio.Event()

    async def on_run():
        entered.set()
        await asyncio.Event().wait()  # in class until it is stopped

    link = FakeLink(LinkEnd(closing={"type": "closing", "reason": "session_over", "message": "x"}), on_run=on_run)
    att, _, _, made, _ = make(links=[link], now=STARTS + 60)
    whys = ["打不开", "打不开", None]

    async def can_open():
        return whys.pop(0)

    att._can_open = can_open
    run = asyncio.ensure_future(att.run())
    await asyncio.wait_for(entered.wait(), 5)
    run.cancel()
    assert made["naps"][:2] == [600, 600] and whys == []


async def test_replaced_closing_holds_alerts_and_saves_resume():
    store = FakeStore()
    store.student.resume = {"date": "2026-12-05", "session_id": 7, "last_seq": 30}
    link = FakeLink(LinkEnd(closing={"type": "closing", "reason": "replaced", "message": "x"}, welcomed=True), 7, 31)
    client = FakeClient(summaries=[{"sessionId": 7, "date": "2026-12-05"}, {"sessionId": 6}])
    att, _, store, made, _ = make(client=client, store=store, links=[link], now=STARTS + 60)
    assert await att.once() == 60
    assert made["resumes"] == [{"sessionId": 7, "lastSeq": 0}]  # a new classroom asks for the whole lesson again
    assert store.student.resume == {"date": "2026-12-05", "session_id": 7, "last_seq": 31}
    assert store.student.hold == {"until": ENDS + 60, "reason": REPLACED_TEXT}
    assert "AstrBot" in REPLACED_TEXT and "DSH" not in REPLACED_TEXT
    assert att.status.phase == "replaced"
    assert made["alerts"] == [REPLACED_TEXT]
    assert made["rooms"][0].stopped
    # Missed summaries are fetched after class, oldest first.
    assert [s["sessionId"] for s in store.student.summaries] == [7, 6]


async def test_on_break_closing():
    link = FakeLink(
        LinkEnd(
            closing={
                "type": "closing",
                "reason": "on_break",
                "message": "放假了",
                "firstLessonAt": "2027-02-20T12:00:00Z",
                "reopensOn": "2027-02-20",
            }
        )
    )
    att, _, store, made, _ = make(links=[link], now=STARTS + 60)
    await att.once()
    assert store.student.hold == {"until": ts(2027, 2, 20, 12) - 15 * 60, "reason": "放假了"}
    assert att.status.phase == "on-break" and att.status.message == "放假了"
    assert made["alerts"] == []

    link = FakeLink(
        LinkEnd(closing={"type": "closing", "reason": "on_break", "message": "放假了", "reopensOn": "2027-02-20"})
    )
    att, _, store, *_ = make(links=[link], now=STARTS + 60)
    await att.once()
    assert store.student.hold["until"] == ts(2027, 2, 19, 16)


async def test_maintenance_closing():
    link = FakeLink(LinkEnd(closing={"type": "closing", "reason": "maintenance", "message": "维护中"}))
    att, _, store, made, t = make(links=[link], now=STARTS + 60, rand=0.5)
    await att.once()
    assert store.student.hold == {"until": STARTS + 60 + 300 + 30, "reason": "维护中"}
    assert att.status.phase == "maintenance"
    assert made["alerts"] == []


async def test_suspended_closing_uses_me():
    client = FakeClient()
    link = FakeLink(LinkEnd(closing={"type": "closing", "reason": "suspended", "message": "停课一天"}))
    att, _, store, made, _ = make(client=client, links=[link], now=STARTS + 60)
    client.me = {"studentId": 12, "status": "active", "slot": "evening"}

    async def suspend():
        client.me = {"status": "suspended", "slot": "evening", "suspendedUntil": "2026-12-05T14:00:00Z"}

    link.on_run = suspend
    await att.once()
    assert store.student.hold == {"until": ts(2026, 12, 5, 14), "reason": "停课一天"}
    assert att.status.phase == "suspended"
    assert made["alerts"] == ["停课一天"]


async def test_expelled_closing():
    link = FakeLink(LinkEnd(closing={"type": "closing", "reason": "expelled", "message": "开除"}))
    att, _, store, made, _ = make(links=[link], now=STARTS + 60)
    await att.once()
    assert store.student.hold == {"until": STARTS + 60 + 24 * 3600, "reason": "开除"}
    assert att.status.phase == "left" and made["alerts"] == ["开除"]


async def test_link_unauthorized():
    link = FakeLink(LinkEnd(unauthorized=True, code=401))
    att, *_ = make(links=[link], now=STARTS + 60)
    await att.once()
    assert att.status.phase == "unauthorized"
    assert att.status.message == "学校不认这把钥匙了。用 /school key-reset 换一把。"


async def test_session_over_after_end_and_reconnect_on_network_loss():
    # Network loss: reconnect (with backoff, at least Retry-After), then the school ends the lesson.
    links = [
        FakeLink(LinkEnd(code=429, retry_after=17)),
        FakeLink(LinkEnd(code=1006, welcomed=True), 7, 5),
        FakeLink(
            LinkEnd(closing={"type": "closing", "reason": "session_over", "message": "下课"}, welcomed=True), 7, 9
        ),
    ]
    att, _, store, made, t = make(links=links, now=STARTS + 60, rand=0.5)
    links[1].on_run = None

    async def to_end():
        t["now"] = ENDS + 1

    links[2].on_run = to_end
    assert await att.once() == 60
    assert made["naps"][:2] == [17, 2]
    assert made["resumes"] == [None, None, {"sessionId": 7, "lastSeq": 5}]
    assert store.student.resume == {"date": "2026-12-05", "session_id": 7, "last_seq": 9}


async def test_session_over_with_later_next_lesson_sets_hint():
    later = "2026-12-05T13:00:00Z"
    link = FakeLink(
        LinkEnd(closing={"type": "closing", "reason": "session_over", "message": "", "nextLessonAt": later})
    )
    att, *_ = make(links=[link], now=OPENS + 120, rand=0.0)
    assert await att.once() == 0
    # Planned again from what the school said.
    await att.once()
    assert att.status.phase == "waiting"
    assert att.status.next_lesson_at == ts(2026, 12, 5, 13)


async def test_stop_during_class_writes_nothing():
    att = None

    async def stop():
        await att.stop()

    link = FakeLink(LinkEnd(closing={"type": "closing", "reason": "replaced", "message": ""}), 7, 3, on_run=stop)
    att, _, store, made, _ = make(links=[link], now=STARTS + 60)
    saves = store.saves
    await att.once()
    assert store.saves == saves
    assert store.student.hold is None and store.student.resume is None
    assert made["alerts"] == []
    assert att.status.phase == "stopped"
    assert made["rooms"][0].stopped


async def test_offline_message_reads_status_file_after_three_failures():
    att, *_ = make(status_url="https://status/x.json")
    assert await att._offline_message(2, "x") == "连不上学校，过一会儿再试（x）"
    att.client.status = {"status": "ok"}
    assert await att._offline_message(3, "x") == "学校那边一切正常，多半是这边到学校的网络有问题。插件会继续尝试。"
    att.client.status = {"status": "down", "message": "宕机"}
    assert await att._offline_message(3, "x") == "学校的服务器出了故障，正在抢修：宕机。插件会继续尝试。"
    att.client.status = {"status": "maintenance", "message": "升级"}
    assert await att._offline_message(3, "x") == "学校在维护：升级"
    att.client.status = None
    assert await att._offline_message(3, "x") == "连不上学校，过一会儿再试（x）"


async def test_run_backs_off_on_transient_error_and_stops():
    client = FakeClient(me=SchoolError("network", 0, "连不上学校（ECONNREFUSED）"))
    att, _, _, made, _ = make(client=client)
    naps = made["naps"]

    async def sleep(s):
        naps.append(s)
        if len(naps) >= 2:
            await att.stop()

    att._sleep_fn = sleep
    await att.run()
    assert att.status.phase == "stopped"
    assert naps[0] == 2.0 and naps[1] == 4.0


async def until(cond):
    for _ in range(100):
        if cond():
            return
        await asyncio.sleep(0.01)
    raise AssertionError("condition not reached")


async def test_start_poke_and_disable():
    att, _, store, made, _ = make(store=FakeStore(key=None))

    async def never(s):
        await asyncio.Event().wait()

    att._sleep_fn = never
    att.start()
    assert att.running
    await until(lambda: att.status.phase == "no-key")
    store.key = "k1"
    att.client.cal = {"state": "not_started", "openingDay": None, "breaks": []}
    att.poke()
    await until(lambda: att.status.phase == "on-break")
    await att.set_enabled(False)
    assert not att.running and store.student.enabled is False
    await att.set_enabled(True)
    assert att.running
    await att.stop()
    assert not att.running


# ---- the weekend study, and never in two places at once

MON_STARTS = ts(2026, 12, 7, 12, 0)  # STARTS is a Saturday; the next weekday lesson is on Monday
MON_OPENS = MON_STARTS - 15 * 60


async def test_weekend_study_turned_off_skips_the_weekend():
    assert datetime.fromtimestamp(STARTS, UTC).weekday() == 5
    client = FakeClient(me={"studentId": 12, "status": "active", "slot": "evening", "weekendStudy": False})
    att, _, store, made, _ = make(client=client, now=OPENS + 120)  # Saturday, the doors are open
    assert await att.once() == 3600
    assert att.status.phase == "waiting" and att.status.next_lesson_at == MON_STARTS
    assert att.next_doors() == MON_OPENS and made["links"] == []  # not into the classroom on Saturday
    assert store.student.weekend_study is False

    # The school holds no weekend study: the same, whatever the student's switch.
    client = FakeClient(cal={**CAL, "weekendStudy": False})
    att, *_ = make(client=client, now=STARTS - 3 * 3600)
    await att.once()
    assert att.next_doors() == MON_OPENS


async def test_weekend_study_missing_from_me_means_going():
    # An older server says nothing about it: the student goes, as before, and the record keeps what it had.
    att, _, store, *_ = make(now=STARTS - 3 * 3600)
    await att.once()
    assert att.status.next_lesson_at == STARTS and att.next_doors() == OPENS
    assert store.student.weekend_study is True
    store.student.weekend_study = False
    await att.once()
    assert store.student.weekend_study is False  # not in GET /v1/me: left as it was
    # Turned back on at school: copied into the record.
    att.client.me["weekendStudy"] = True
    await att.once()
    assert store.student.weekend_study is True


async def test_next_doors_is_none_when_not_going():
    client = FakeClient(
        cal={"state": "on_break", "breakName": "寒假", "reopensOn": None, "openingDay": "2026-09-01", "breaks": []}
    )
    client.cal["breaks"] = [{"from": "2026-12-01", "reopensOn": None, "name": "寒假"}]
    att, *_ = make(client=client, now=STARTS - 3 * 3600)
    await att.once()
    assert att.next_doors() is None
    att, *_ = make(store=FakeStore(key=None), now=STARTS - 3 * 3600)
    await att.once()
    assert att.next_doors() is None
    att, *_ = make(now=STARTS - 3 * 3600)
    await att.once()
    assert att.next_doors() == OPENS
    await att.set_enabled(False)
    assert att.next_doors() is None


async def test_waits_until_it_left_the_table_or_the_square_before_going_in():
    events = []
    left = {"after": 3}

    def elsewhere():
        if left["after"] <= 0:
            return None
        left["after"] -= 1
        return "这局斗地主打完就去教室"

    async def done_with_class():
        made["rooms"][0].dismissed = True
        t["now"] = ENDS + 5 * 60

    link = FakeLink(LinkEnd(welcomed=True), on_run=done_with_class)
    att, _, _, made, t = make(links=[link], now=OPENS + 60, elsewhere=elsewhere)
    original = att._make_link

    def make_link(**kw):
        events.append(("link", elsewhere()))
        return original(**kw)

    att._make_link = make_link
    statuses = []
    nap = att._sleep_fn

    async def sleep(s):
        statuses.append(att.status.message)
        await nap(s)

    att._sleep_fn = sleep
    await att.once()
    assert statuses[:3] == ["到上课时间了，这局斗地主打完就去教室。"] * 3
    assert made["naps"][:3] == [5.0, 5.0, 5.0]
    assert events == [("link", None)]  # into the classroom only once it has left the table
    assert len(made["links"]) == 1


async def test_lesson_over_while_still_elsewhere_does_not_go_in():
    att, _, _, made, t = make(now=ENDS - 20, elsewhere=lambda: "正在离开课后广场")
    assert await att.once() == 60
    assert made["links"] == [] and made["rooms"] == []
    assert att.status.message == "到上课时间了，正在离开课后广场。"


async def test_a_student_not_going_to_the_weekend_study_keeps_playing_and_chatting():
    from school.clubgoing import ClubGoing
    from school.squaregoing import SquareGoing

    async def think(purpose, text, deadline):
        return None

    me = {"studentId": 12, "status": "active", "slot": "evening", "weekendStudy": False}
    att, _, store, _, t = make(client=FakeClient(me=me), now=OPENS - 10 * 60)
    await att.once()
    kw = {"think": think, "lesson_at": att.next_doors, "hours": lambda: None, "clock": lambda: t["now"]}
    clubs = ClubGoing(att.client, store, **kw)
    square = SquareGoing(att.client, store, **kw)
    for now in (OPENS - 10 * 60, STARTS + 60):  # across Saturday's study time
        t["now"] = now
        assert clubs.want_more() and not clubs._lesson_soon()
        assert square._leave_at() is not None

    # Going to the weekend study: from 20 minutes before the doors, no new game; 5 minutes before, off the square.
    att, _, store, _, t = make(now=OPENS - 30 * 60)
    await att.once()
    kw["lesson_at"], kw["clock"] = att.next_doors, lambda: t["now"]
    clubs, square = ClubGoing(att.client, store, **kw), SquareGoing(att.client, store, **kw)
    assert clubs.want_more() and square._leave_at() == OPENS - 5 * 60
    t["now"] = OPENS - 10 * 60
    assert not clubs.want_more() and square._leave_at() == OPENS - 5 * 60
    t["now"] = OPENS - 4 * 60
    assert square._leave_at() is None


async def test_does_not_go_in_when_the_conversation_cannot_be_opened_and_goes_when_it_can(tmp_path):
    why = {"v": "学校的会话打不开"}

    async def can_open():
        return why["v"]

    async def done_with_class():
        made["rooms"][0].dismissed = True
        t["now"] = ENDS + 5 * 60

    link = FakeLink(LinkEnd(welcomed=True), on_run=done_with_class)
    att, _, _, made, t = make(links=[link], now=OPENS + 60)
    att._can_open = can_open
    await att.once()
    assert made["links"] == [] and att.status.message.startswith("学校的会话打不开")
    why["v"] = None
    await att.once()
    assert made["links"] == [link]


async def test_a_visit_to_the_square_is_over_before_the_first_step_in_class(tmp_path):
    # 广场-3: cut off the square, three minutes later in class
    async def done_with_class():
        items.extend(i["id"] for i in diary.data["items"])
        made["rooms"][0].dismissed = True
        t["now"] = ENDS + 5 * 60

    items = []
    link = FakeLink(LinkEnd(welcomed=True), on_run=done_with_class)
    att, _, _, made, t = make(links=[link], now=OPENS - 60)
    att._diary = diary = Diary(tmp_path, clock=lambda: t["now"])
    act = diary.square_enter()
    diary.square_cut()
    t["now"] = OPENS + 120
    await att.once()
    assert items == [act]


# ---- cut off, and the timetable says it is over


class Room(FakeRoom):
    """With the lesson's place in the diary, as the classroom has it."""

    def __init__(self, diary, session=7):
        super().__init__()
        self.diary, self.session, self.act, self.dismissed, self.ends_at = diary, session, None, False, None

    def welcomed(self):
        if self.act is None:
            self.act = f"lesson:{self.session}"
            at = self.diary.now()
            self.diary.lesson_begins(self.session, what="语文课《春》", teacher="王", start=at, ends=self.ends_at)
        else:
            self.diary.lesson_connected(self.session)


def with_diary(tmp_path, ends, **kw):
    """`ends`: how each connection ends: (seconds after the timetable's end, how, what happens right before)."""
    att, client, store, made, t = make(now=STARTS + 60, **kw)
    diary = att._diary = Diary(tmp_path, clock=lambda: t["now"])
    diary.data["school_conv"] = "school"
    ends = list(ends)

    def make_link(*, key, resume, on_message):
        at, end, also = ends.pop(0) if ends else (None, LinkEnd(), None)

        async def on_run():
            if end.welcomed:
                att.room.welcomed()
            if at is not None:
                t["now"] = max(t["now"], ENDS + at)
            if also:
                also(att, diary)

        link = FakeLink(end, 7, 1, on_run=on_run)
        made["links"].append((t["now"], link))
        return link

    att._make_link = make_link
    att._make_classroom = lambda student, *, send, on_summary: made["rooms"].append(Room(diary)) or made["rooms"][-1]
    return att, diary, store, made, t


def closing(reason, **more):
    return {"type": "closing", "reason": reason, "message": "x", **more}


CUT = LinkEnd(code=1006, welcomed=True)


async def test_cut_off_it_goes_back_for_five_minutes_after_the_timetable(tmp_path):
    att, diary, _, made, t = with_diary(tmp_path, [(-600, CUT, None)])
    await att.once()
    assert ENDS + 300 <= t["now"] <= ENDS + 390 and made["links"][-1][0] <= ENDS + 300
    assert len(made["rooms"]) == 1 and [at for at, _ in made["links"] if at >= ENDS + 120]
    diary.tick()
    assert diary.item("lesson:7")["end"] == ENDS and diary.due_back()  # the two minutes are over too


async def test_the_five_minutes_begin_when_it_was_cut_off_while_the_teacher_went_on(tmp_path):
    """Back after half a minute, it hears the end from the school; nothing was over before that."""
    seen = []

    def dismissed(att, diary):
        seen.append(diary.open_lesson is not None)
        att.room.dismissed = True
        diary.lesson_over(7, seq=9, replayed=True)

    over = LinkEnd(closing=closing("session_over"), welcomed=True)
    att, diary, _, made, t = with_diary(tmp_path, [(400, CUT, None), (430, over, dismissed)])
    await att.once()
    assert seen == [True] and len(made["links"]) == 2 and t["now"] == ENDS + 430
    assert diary.item("lesson:7")["back"]["next"] == ENDS + 400 + 120


async def test_the_school_restarting_does_not_mean_that_the_lesson_is_over(tmp_path):
    states = []

    def look(att, diary):
        diary.tick()
        states.append(diary.open_lesson is not None)

    restarting = LinkEnd(closing=closing("service_stopping"))
    ends = [(60, CUT, None), (90, restarting, look), (150, LinkEnd(code=1006), look), (200, CUT, look)]
    att, diary, _, _, t = with_diary(tmp_path, [*ends, (499, LinkEnd(), look)])
    await att.once()
    assert states == [True] * 4 and t["now"] >= ENDS + 500


@pytest.mark.parametrize("after_end", [30, 400])
async def test_the_school_says_when_the_next_lesson_is_so_this_one_is_over(tmp_path, after_end):
    later = "2026-12-06T12:00:00Z"
    refused = LinkEnd(closing=closing("session_over", nextLessonAt=later))
    att, diary, _, made, _ = with_diary(tmp_path, [(after_end - 10, CUT, None), (after_end, refused, None)])
    assert await att.once() == 0
    assert diary.open_lesson is None and diary.item("lesson:7")["end"] == ENDS and len(made["links"]) == 2


async def test_a_summary_ends_the_lesson_and_for_a_minute_she_tries_to_get_what_she_missed(tmp_path):
    def fetched(att, diary):
        diary.lesson_over(7)
        diary.summary(7, "讲了春天")

    att, diary, _, made, t = with_diary(tmp_path, [(60, CUT, None), (70, LinkEnd(), fetched)])
    await att.once()
    assert len(made["links"]) > 2 and diary.item("lesson:7") and ENDS + 130 <= t["now"] < ENDS + 200
    tries = len(made["links"])
    await att.once()
    assert len(made["links"]) == tries


async def test_a_summary_ends_the_lesson_and_the_school_says_that_the_classroom_is_closed(tmp_path):
    def fetched(att, diary):
        diary.lesson_over(7)
        assert att.catching_up("lesson:7") and not att.catching_up("lesson:6")

    refused = LinkEnd(closing=closing("session_over", nextLessonAt="2026-12-06T12:00:00Z"))
    att, _, _, made, t = with_diary(tmp_path, [(60, CUT, None), (70, LinkEnd(), fetched), (75, refused, None)])
    await att.once()
    assert len(made["links"]) == 3 and t["now"] < ENDS + 90 and not att.catching_up("lesson:7")


@pytest.mark.parametrize("reason", ["replaced", "suspended", "expelled", "on_break", "maintenance"])
async def test_sent_away_for_good_the_lesson_is_over_by_itself(tmp_path, reason):
    """The student does not go back; the lesson is over five minutes after the timetable's end."""
    end = LinkEnd(closing=closing(reason), welcomed=True)
    att, diary, _, made, t = with_diary(tmp_path, [(-60, end, None)])
    await att.once()
    diary.tick()
    assert len(made["links"]) == 1 and diary.open_lesson["away"] and diary.item("lesson:7") is None
    for later in (120, 299):
        t["now"] = ENDS + later
        diary.tick()
        await att.once()
        assert len(made["links"]) == 1 and diary.open_lesson and diary.act_at("class") is None
    t["now"] = ENDS + 301
    diary.tick()
    assert diary.open_lesson is None and [i["id"] for i in diary.due_back()] == ["lesson:7"]


@pytest.mark.parametrize("later, back", [(60, True), (400, False)])
async def test_the_plugin_was_loaded_again_just_after_the_timetables_end(tmp_path, later, back):
    before = Diary(tmp_path, clock=lambda: STARTS)
    before.data["school_conv"] = "school"
    before.lesson_begins(7, what="语文课《春》", teacher="王", start=STARTS, ends=ENDS)
    att, _, _, made, t = with_diary(tmp_path, [(later + 20, CUT, None)])
    t["now"] = ENDS + later
    diary = att._diary = Diary(tmp_path, clock=lambda: t["now"])
    att._make_classroom = lambda student, *, send, on_summary: made["rooms"].append(Room(diary)) or made["rooms"][-1]
    diary.tick()
    assert (diary.open_lesson is not None) is back
    await att.once()
    assert bool(made["links"]) is back
    if back:
        assert t["now"] >= ENDS + later + 20 + 300 and made["rooms"][0].ends_at == ENDS


@pytest.mark.parametrize("left, back", [(352, True), (358, False)])
async def test_it_left_the_table_just_before_or_after_the_five_minutes(tmp_path, left, back):
    before = Diary(tmp_path, clock=lambda: STARTS)
    before.lesson_begins(7, what="语文课《春》", teacher="王", start=STARTS, ends=ENDS)
    att, _, _, made, t = with_diary(tmp_path, [], elsewhere=lambda: "在别处" if t["now"] < ENDS + left else None)
    t["now"] = ENDS + 60  # and five minutes from then on
    diary = att._diary = Diary(tmp_path, clock=lambda: t["now"])
    att._make_classroom = lambda student, *, send, on_summary: Room(diary)
    await att.once()
    assert bool(made["links"]) is back


async def test_the_classrooms_are_known_after_the_lesson_and_whether_the_summary_comes(tmp_path):
    there = []

    def look(att, diary):
        att._link.welcomed = True
        there.append((att.summary_comes, att.room_of("lesson:7") is att.room))
        att.room.dismissed = att.room.summary_comes = True
        there.append(att.summary_comes)

    att, _, _, made, _ = with_diary(tmp_path, [(130, CUT, look)])
    assert att.summary_comes is None
    await att.once()
    assert there == [(None, True), "lesson:7"] and att.summary_comes is None
    assert att.room_of("lesson:7") is made["rooms"][0] and att.room_of("lesson:8") is None


async def test_turned_off_in_class_it_goes_back_to_the_same_lesson(tmp_path):
    att, diary, store, made, t = with_diary(tmp_path, [])
    diary.lesson_begins(7, what="语文课《春》", teacher="王", start=STARTS, ends=ENDS)
    await att.set_enabled(False)
    diary.lesson_cut()
    t["now"] = ENDS - 60
    diary.tick()
    assert diary.open_lesson and diary.due_back() == [] and store.student.enabled is False
