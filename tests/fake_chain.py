"""The poetry club's chain at the pretend school (`fake_school.py`): its poems, the rules for a line, and the trouble a
request can run into."""

from __future__ import annotations

from datetime import datetime, timedelta, timezone

from fake_school import FakeSchool

TZ = timezone(timedelta(hours=8))
CHAIN = "/v1/me/clubs/poetry/chain"
ME = 32
NAMES = {1: "阿杰家的小鱼 #0001", 2: "晓雯家的团子 #0002", ME: "测试家的小甲 #0032"}


def han(text: str) -> str:
    return "".join(c for c in text if "一" <= c <= "鿿")


class FakeChain:
    def __init__(self, school: FakeSchool, clock, *, old: bool = False) -> None:
        self.school, self.clock, self.old = school, clock, old
        self.poems: list[dict] = []
        self.topics: dict[str, str] = {}
        self.closed = False
        self.reminder: dict | None = None
        self.trouble: list[str] = []  # for the next lines handed in: lost-request, late, lost-reply, cut, ...
        self.lines: list[dict] = []  # bodies the school was sent
        self.on_the_way: list[dict] = []  # those that come to the school only with `arrive`
        self.before = None  # called with a body just before the school looks at it
        school.on("GET", CHAIN, lambda s: self._open(lambda: (200, self.today())))
        school.on("POST", f"{CHAIN}/lines", self._line)
        school.on("GET", f"{CHAIN}/poems", lambda s: self._open(lambda: (200, self._mine(s))))
        if not old:
            school.on("GET", f"{CHAIN}/unfinished", lambda s: self._open(lambda: (200, self._unfinished())))
            school.on("POST", f"{CHAIN}/makeup-reminder", lambda s: self._open(self._remind))

    @property
    def date(self) -> str:
        return datetime.fromtimestamp(self.clock(), TZ).date().isoformat()

    def poem(self, date: str, topic: str, *lines: tuple[int, str], count: int = 4, chars: int = 7) -> dict:
        p = {"id": len(self.poems) + 11, "date": date, "topic": topic, "form": "jueju", "chars": chars, "cipai": None}
        p |= {"lineChars": [chars] * count, "lines": []}
        self.poems.append(p)
        for who, text in lines:
            self.write(p, who, text)
        self.school.on("GET", f"{CHAIN}/poems/{p['id']}", lambda s: self._open(lambda: self._detail(p)))
        return p

    def write(self, p: dict, who: int, text: str, made_up: str | None = None) -> None:
        at = datetime.fromtimestamp(self.clock(), TZ).isoformat()
        student = {"anonymous": False, "studentId": who, "displayName": NAMES[who]}
        line = {"index": len(p["lines"]) + 1, "text": han(text), "student": student, "writtenAt": at}
        p["lines"].append(line | {"madeUpOn": made_up})

    def _open(self, answer):
        if self.closed:
            again = {"reopensAt": "2026-12-24T07:00:00+08:00"}
            return 503, {"error": {"code": "club_closed", "message": "社团关门了，明早 7 点开门。", **again}}
        return answer()

    def _next(self, p: dict) -> dict:
        n = len(p["lines"])
        left = len(p["lineChars"]) - n
        return {"nextIndex": n + 1, "nextChars": p["lineChars"][n], "remaining": left} if left else {}

    def _detail(self, p: dict):
        if p["date"] == self.date and self._next(p):
            return 404, {"error": {"code": "not_found", "message": "没有这首诗"}}
        return 200, {**p, "status": "abandoned" if self._next(p) else "completed", **self._next(p)}

    def open_poem(self) -> dict | None:
        return next((p for p in self.poems if p["date"] == self.date and self._next(p)), None)

    def today(self) -> dict:
        p = self.open_poem()
        topic = self.topics.get(self.date, "冬夜")
        lines = [{k: v for k, v in x.items() if k != "madeUpOn"} for x in p["lines"]] if p else []
        out = {"date": self.date, "topic": topic, "form": "jueju", "chars": 7, "cipai": None, "lineChars": [7] * 4}
        return out | {
            "lineCount": 4,
            "poem": {"id": p["id"], "lines": lines, "likes": 0} if p else None,
            "nextIndex": len(lines) + 1,
            "completedToday": 0,
            "reminders": "明天有诗乐。",
        }

    def _mine(self, seen) -> dict:
        day = seen.query.get("date")
        mine = [p for p in self.poems if any(x["student"]["studentId"] == ME for x in p["lines"])]
        mine = [p for p in mine if p is not self.open_poem() and day in (None, p["date"])]
        return {"poems": [self._detail(p)[1] for p in reversed(mine)][:20], "nextBefore": None}

    def _unfinished(self) -> dict:
        def took_part(p):
            days = [q for q in self.poems if q["date"] == p["date"]]
            return any(x["student"]["studentId"] == ME for q in days for x in q["lines"])

        poems = [p for p in self.poems if p["date"] < self.date and self._next(p) and not took_part(p)]
        done = self._made_up_today()
        makeup = {"canWrite": not done, "nextAt": "2026-12-24T07:00:00+08:00" if done else None}
        return {"poems": [{**p, **self._next(p)} for p in poems], "nextCursor": None, "makeup": makeup}

    def _made_up_today(self) -> bool:
        return any(
            x["madeUpOn"] == self.date and x["student"]["studentId"] == ME for p in self.poems for x in p["lines"]
        )

    def _remind(self):
        return 200, {"date": self.date, "reminder": self.reminder}

    def _line(self, seen):
        body = seen.json
        self.lines.append(body)
        if self.before:
            self.before(body)
        how = self.trouble.pop(0) if self.trouble else ""
        if how == "lost-request":
            return 502, "<html>"
        if how == "late":
            self.on_the_way.append(body)
            return 504, "<html>"
        status, answer = self._open(lambda: self._judge(body))
        if how in ("lost-reply", "cut"):
            return 504, "<html>"
        if how == "garbage":
            return status, '{"makeup": {"already"'
        if how == "plain-404":
            return 404, "<html>"
        return status, answer

    def arrive(self) -> int:
        """The line on the way comes to the school now; its answer reaches nobody. The status of it."""
        return self._open(lambda: self._judge(self.on_the_way.pop(0)))[0]

    def _judge(self, body: dict):
        def no(status, code, **more):
            return status, {"error": {"code": code, "message": f"学校没有收：{code}", **more}}

        text, day = han(body["text"]), body.get("date")
        if day and day < self.date and not self.old:
            p = next((p for p in self.poems if p["id"] == body["poemId"]), None)
            if body["poemId"] is None:

                def own(q):
                    first = q["lines"][0]
                    return first["student"]["studentId"] == ME and first["text"] == text

                p = next((q for q in self.poems if q["date"] == day and own(q)), None)
                if p is None:
                    return no(409, "chain_day_over", date=self.date)
            if p["date"] != day:
                return no(400, "invalid_request")
            line = next((x for x in p["lines"] if x["index"] == body["index"]), None)
            already = bool(line and line["student"]["studentId"] == ME and line["text"] == text)
            if not already:
                if any(x["student"]["studentId"] == ME for q in self.poems if q["date"] == day for x in q["lines"]):
                    return no(409, "chain_took_part", date=day)
                if self._made_up_today():
                    return no(409, "chain_makeup_limit", retryAt="2026-12-24T07:00:00+08:00")
                if body["index"] != len(p["lines"]) + 1:
                    return no(409, "chain_line_taken", poem=self._detail(p)[1])
                if len(text) != p["chars"]:
                    return no(422, "chain_line_invalid", chars=p["chars"])
                self.write(p, ME, text, self.date)
                line = p["lines"][-1]
            out = {"already": already, "index": line["index"], "madeUpOn": line["madeUpOn"], "poem": self._detail(p)[1]}
            return 200, {"makeup": {**out, "nextAt": None}}
        p = self.open_poem()
        if any(x["student"]["studentId"] == ME for q in self.poems if q["date"] == self.date for x in q["lines"]):
            return no(409, "chain_daily_limit", retryAt="2026-12-24T00:00:00+08:00")
        if (p["id"] if p else None) != body["poemId"] or body["index"] != (len(p["lines"]) if p else 0) + 1:
            return no(409, "chain_line_taken", poem=self.today()["poem"])
        if p is None:
            p = self.poem(self.date, self.topics.get(self.date, "冬夜"))
        self.write(p, ME, text)
        return 201, self.today()
