"""When the school's summaries are fetched: `school/summaries.py`."""

import pytest

from school.diary import Diary
from school.summaries import Summaries

DAY = 86400


class Asking:
    def __init__(self, tmp_path, rand=0.0):
        self.t, self.there, self.asked, self.stored, self.used = 1_000_000.0, None, [], {}, []
        self.diary = Diary(tmp_path, clock=lambda: self.t)
        self.diary.data["school_conv"] = "school"
        self.summaries = Summaries(
            self.diary,
            fetch=self.fetch,
            kept=self.stored.get,
            use=self.use,
            comes=lambda: self.there,
            clock=lambda: self.t,
            rand=lambda: rand,
        )

    async def fetch(self):
        self.asked.append(self.t)

    def use(self, summary):
        self.used.append(summary)
        self.diary.heard(f"lesson:{summary['sessionId']}")
        self.diary.summary(summary["sessionId"], summary["text"])

    def lesson(self, n):
        self.diary.lesson_begins(n, what="语文课", teacher="王", start=self.t, ends=self.t + 60)
        self.diary.lesson_over(n)

    async def wait(self, seconds, step=1.0):
        until = self.t + seconds
        while self.t < until:
            if self.summaries.due():
                await self.summaries.look()
            self.t += step


@pytest.fixture
def x(tmp_path):
    return Asking(tmp_path)


async def test_less_and_less_often_for_a_day(x):
    x.lesson(7)
    over = x.t
    await x.wait(2 * DAY, 5.0)
    waits = [b - a for a, b in zip(x.asked, x.asked[1:], strict=False)]
    assert x.asked[0] == over and waits[:6] == [20, 60, 120, 300, 900, 1800] and set(waits[6:]) == {3600}
    assert DAY - 3600 <= x.asked[-1] - over <= DAY


async def test_not_all_plugins_in_the_same_second(tmp_path):
    x = Asking(tmp_path, rand=1.0)
    x.lesson(7)
    over = x.t
    await x.wait(100)
    assert [a - over for a in x.asked] == [3, 26, 89]


async def test_the_school_sends_it_as_long_as_it_is_connected(x):
    x.there = "lesson:7"
    x.lesson(6)
    x.lesson(7)
    await x.wait(5)
    assert len(x.asked) == 1  # for the lesson before
    x.summaries._plan.clear()
    x.diary.item("lesson:6")["body"] = ""
    await x.wait(600)
    assert len(x.asked) == 1
    x.there = None
    await x.wait(15)
    assert len(x.asked) == 2
    x.there = "lesson:7"  # back, and cut off again: from the beginning
    await x.wait(100)
    x.there = None
    await x.wait(25)
    assert len(x.asked) == 4


async def test_one_on_this_machine_is_used_and_not_asked_for(x):
    x.lesson(7)
    x.stored["lesson:7"] = {"sessionId": 7, "text": "讲了春天"}
    await x.wait(3600)
    assert x.asked == [] and len(x.used) == 1 and x.diary.item("lesson:7")["body"] == "讲了春天"


async def test_it_ends_when_the_summary_has_come_and_begins_while_it_is_cut_off(x):
    x.diary.lesson_begins(7, what="语文课", teacher="王", start=x.t, ends=x.t + 60)
    x.diary.lesson_cut()
    await x.wait(55)
    assert x.asked == [] and not x.summaries.coming("lesson:7")
    await x.wait(10)
    assert len(x.asked) == 1
    x.diary.lesson_over(7)
    x.diary.summary(7, "什么都没有")
    await x.wait(3600)
    assert len(x.asked) == 1


async def test_the_first_try_is_worth_waiting_for_a_moment(x):
    x.lesson(7)
    assert not x.summaries.coming("lesson:7")
    assert x.summaries.due() and x.summaries.coming("lesson:7")
    x.t += 11
    assert not x.summaries.coming("lesson:7")
