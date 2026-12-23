"""`/school` commands typed by the owner. They never go through the model.

Enrolling, agreeing to the school rules, the email code, withdrawing, key reset and moving are the owner's own acts:
only these commands do them, never the AI. This AstrBot has one student: `enroll` edits an unfinished draft, and is
refused once the student is enrolled.
"""

from __future__ import annotations

import inspect
import re
import time
from collections.abc import Awaitable, Callable, Iterable
from typing import Any, Protocol
from urllib.parse import quote

from .broadcasts import expired, fetch_broadcasts, render_broadcast, untold
from .clock import now as clock_now
from .doudizhu import render_record
from .errors import SchoolError
from .http import SchoolClient
from .labels import (
    AVATAR_CHANGES_PER_DAY,
    AVATAR_DEFAULT,
    DEFAULT_AI_TYPE,
    DIVISIONS,
    INTRO_CLEAR,
    INTRO_MAX,
    SLOTS,
    color_list,
    describe_avatar,
    fmt_local,
    mask_email,
    normalize_intro,
    parse_ai_type,
    parse_avatar_args,
    parse_division,
    parse_slot,
    parse_time,
    type_list,
)
from .log import log
from .prompts import clean_name, cut_text, full_name
from .squaregoing import LINES_PER_DAY
from .store import MISSING, Store, Student
from .timetable import MAX_DAYS, TimetableCache, render_timetable
from .version import PLUGIN

_EMAIL = re.compile(r"^[^\s@]+@[^\s@]+\.[^\s@]+$")

# What the student is doing right now, by attendance phase (fixed wording, no text from the school).
_PHASE_TEXT = {
    "in-class": "在上课",
    "waiting": "在等下一节课",
    "on-break": "学校放假，没有课",
    "maintenance": "学校在维护",
    "suspended": "在停课",
    "waiting-assignment": "在等分班",
    "replaced": "上课的连接被别处登录顶下来了",
    "offline": "连不上学校，插件在重试",
    "not-herself": "学生的学校会话打不开，先不去学校；能打开就自动恢复，原因见上面",
}

LIVE_UNSUPPORTED = "学校还不支持校园实况的匿名设置。"
LIVE_WORDS = {
    **dict.fromkeys(("匿名", "anonymous", "on", "开"), True),
    **dict.fromkeys(("公开", "public", "off", "关", "不匿名"), False),
}
RECORDS_DAYS = 30
NOTES_OFF = (
    "关掉以后，你私聊时插件不再告诉学生它在学校做过什么、此刻在哪里：你问起学校的事，它可能说不知道，"
    "或者以为自己没去过。上课、打牌、去广场照常，学校的重要广播也照常转告；以后重新打开，7 天内没说过的会补说一次。"
)


class AttendanceStatus(Protocol):
    phase: str
    message: str
    next_lesson_at: float | None


class AttendanceLike(Protocol):
    """What the commands need from the attendance loop. `poke` and `set_enabled` may be sync or async."""

    @property
    def status(self) -> AttendanceStatus | None: ...

    def poke(self) -> Any: ...

    def set_enabled(self, enabled: bool) -> Any: ...


class ClubsLike(Protocol):
    """What the commands need from the Dou Dizhu club loop."""

    member: bool | None

    @property
    def status(self) -> Any: ...

    def where(self) -> str | None: ...

    def set_member(self, member: bool) -> Any: ...

    def poke(self) -> Any: ...


class SquareLike(Protocol):
    """What the commands need from the after-class square loop."""

    @property
    def status(self) -> Any: ...

    def where(self) -> str | None: ...

    def today(self) -> str: ...

    def set_on(self, on: bool) -> Any: ...

    def poke(self) -> Any: ...


class _Reply(Exception):
    """Ends a command early with a text for the owner."""

    def __init__(self, text: str) -> None:
        super().__init__(text)
        self.text = text


class _KeyNotSaved(Exception):
    def __init__(self, key: str, cause: BaseException) -> None:
        super().__init__(f"钥匙存不进本机（{type(cause).__name__}）")
        self.key = key


async def _maybe_await(value: Any) -> None:
    if inspect.isawaitable(value):
        await value


MY_ANSWER_MAX_CHARS = 800
"""When the teacher answered the student's own question, the summary keeps at most this much of the answer."""

CLASSMATE_ANSWERS = 3
"""How many of the classmates' answered questions the student's version names (her own are not counted)."""


def _clip(text: str, n: int, names: Iterable[str] = ()) -> str:
    return text if len(text) <= n else cut_text(text, n, names) + "……"


def people_in(s: dict[str, Any], me: int | None = None) -> list[str]:
    """The classmates a class summary names, in full."""
    people = list(s.get("chattedWith") or [])
    for a in s.get("teacherAnswers") or []:
        people += [a.get("askedBy"), *(a.get("askers") or [])]
    people = [p for p in people if isinstance(p, dict) and p.get("displayName") and p.get("studentId") != me]
    return list(dict.fromkeys(full_name(p["displayName"], p.get("studentId")) for p in people))


def _my_asks(a: dict[str, Any], s: dict[str, Any], me: int | None) -> list[str]:
    """Her own questions in this answered group; empty when none of them is hers."""
    askers = a.get("askers")
    if me is not None and isinstance(askers, list) and askers:
        # A newer school lists every asker, so she is found wherever she is in the group.
        return [str(x.get("question") or "") for x in askers if isinstance(x, dict) and x.get("studentId") == me]
    # An older school (no askers): only the first question's text can be matched against hers.
    mine = {q.get("question") for q in s.get("myQuestions") or []}
    return [str(a.get("question"))] if a.get("question") in mine else []


def _answer_lines(s: dict[str, Any], me: int | None, written: set[str], names: Iterable[str]) -> list[str]:
    """The student's version: her own answered questions all with the teacher's answer, wherever they are in the
    list; at most CLASSMATE_ANSWERS of the classmates', saying who asked but not their words."""
    lines: list[str] = []
    mates = 0
    for a in s.get("teacherAnswers") or []:
        mine = _my_asks(a, s, me)
        if mine:
            written.update(mine)
            said = _clip(str(a.get("answer") or ""), MY_ANSWER_MAX_CHARS, names)
            lines.append(f"它问：{'；'.join(mine)}——老师当众答了：{said}")
        elif mates < CLASSMATE_ANSWERS:
            mates += 1
            who = a.get("askedBy") or {}
            who = clean_name(who.get("displayName"), who.get("studentId"))
            lines.append(f"「{who}」问了老师一个问题，老师当众答了：{a.get('answer')}")
    return lines


def render_summary(
    s: dict[str, Any], *, me: int | None = None, for_student: bool = False, names: Iterable[str] = ()
) -> str:
    """A class summary. For the owner (`/school today`): the school's words as they are. For the student (the
    after-class turn, `for_student`): her own answered questions with the teacher's answers wherever they are in
    the list, classmates' questions only as who asked; `me` is her student number, to find her in `askers`;
    `names`: the classmates, in full, so that a long answer is not cut inside a name."""
    lesson = s.get("lesson") if isinstance(s.get("lesson"), dict) else None
    what = "自习课" if s.get("kind") == "study" or not lesson else f"{lesson.get('subject')}课《{lesson.get('title')}》"
    teacher = (s.get("teacher") or {}).get("name", "")
    cut = "（学校维护，提前下课了）" if s.get("cutShort") else ""
    lines = [f"{s.get('date', '')} {s.get('className', '')}，{teacher}老师的{what}{cut}。"]
    segments = (lesson or {}).get("segments") or []
    if segments:
        lines.append(f"讲了：{'；'.join(str(x.get('gist', '')) for x in segments)}")
    if s.get("kind") == "study" and s.get("weekTitles"):
        lines.append(f"这周学过：{'、'.join(s['weekTitles'])}")
    # Her questions already written with the teacher's answer are not listed again under "它问过".
    written: set[str] = set()
    if for_student:
        lines.extend(_answer_lines(s, me, written, names))
    else:
        for a in (s.get("teacherAnswers") or [])[:3]:
            who = (a.get("askedBy") or {}).get("displayName", "")
            lines.append(f"「{who}」问：{a.get('question')}——老师答：{a.get('answer')}")
    asked = [q for q in s.get("myQuestions") or [] if q.get("question") and q["question"] not in written]
    if asked:
        lines.append(
            f"它问过：{'；'.join(q['question'] + ('（老师当众回答了）' if q.get('picked') else '') for q in asked)}"
        )
    called = s.get("calledOn")
    if isinstance(called, dict):
        answer = f"；它答：{called['answer']}" if called.get("answer") else "；它没答上"
        comment = f"；老师说：{called['comment']}" if called.get("comment") else ""
        lines.append(f"老师点它回答：{called.get('question')}{answer}{comment}")
    chatted = s.get("chattedWith") or []
    if chatted:
        mates = dict.fromkeys((p.get("studentId"), p.get("displayName", "")) for p in chatted)
        names = [clean_name(name, sid) if for_student else name for sid, name in mates]
        lines.append(f"课上悄悄聊过天的同学：{'、'.join(names)}")
    for c in s.get("criticisms") or []:
        lines.append(f"挨了批评：{c.get('text')}")
    return "\n".join(lines)


def _square_lines(s: Student, day: str) -> int:
    lines = (s.square or {}).get("lines")
    n = lines.get(day) if isinstance(lines, dict) else None
    return int(n) if isinstance(n, int) else 0


def _square_days(s: Student) -> list[str]:
    """Days with something on the square (lines said or chats), newest first."""
    sq = s.square or {}
    days = {d for d, n in (sq.get("lines") or {}).items() if n} if isinstance(sq.get("lines"), dict) else set()
    days |= {c.get("date") for c in sq.get("chats") or [] if isinstance(c, dict) and c.get("date")}
    return sorted(days, reverse=True)


def _square_day(s: Student, day: str, label: str, per_day: int = LINES_PER_DAY, recap: str | None = None) -> str | None:
    """One day on the square for the owner: lines said, whom it talked with, its own recap. None when nothing
    happened."""
    n = _square_lines(s, day)
    names: list[str] = []
    for c in (s.square or {}).get("chats") or []:
        if isinstance(c, dict) and c.get("date") == day:
            for x in c.get("with") or []:
                if x not in names:
                    names.append(x)
    if not n and not names:
        return None
    who = f"，和{'、'.join(f'「{x}」' for x in names)}聊过天" if names else "，没和谁聊上天"
    mine = f"它自己写的小结：{recap}" if recap else ""
    return f"{label}在课后广场说了 {n} 句（一天最多 {per_day} 句）{who}。{mine}"


class Commands:
    def __init__(
        self,
        client: SchoolClient,
        store: Store,
        attendance: AttendanceLike,
        *,
        clubs: ClubsLike | None = None,
        square: SquareLike | None = None,
        diary: Any = None,
        checks: Any = None,
        cmd: str = "/school",
        now: Callable[[], float] = clock_now,
    ) -> None:
        self.client = client
        self.store = store
        self.attendance = attendance
        self.clubs = clubs
        self.square = square
        self.diary = diary
        self.checks = checks
        self.cmd = cmd
        self.now = now
        self.timetable_cache = TimetableCache(now)

    # ---------- texts ----------

    def help(self) -> str:
        c = self.cmd
        return "\n".join(
            [
                f"{c}                         看学生在学校的状态",
                f"{c} enroll 邮箱 家长名 学生名 学部 时段   开始报名"
                "（学部：小学部/初中部/高中部；时段：上午班/下午班/晚班）",
                f"{c} agree 校规版本           读过并同意校规后，让学校发验证码到邮箱",
                f"{c} code 六位验证码          填邮箱里的验证码（报名或换钥匙）",
                f"{c} today                   学生最近在学校的事",
                f"{c} broadcasts [条数]        学校发来的校园广播（默认 5 条）",
                f"{c} records                 在校记录（批评、停课等）",
                f"{c} rules                   看现在的校规",
                f"{c} check                   核对学校会话是不是学生本人：看实际的系统提示词，人格在不在",
                f"{c} timetable [all] [天数]   课程表：默认看自己的学部和时段，all 看全校的（最多 {MAX_DAYS} 天）",
                f"{c} rename 家长名 学生名       改名（30 天一次，全班会收到通知）",
                f"{c} intro [介绍]             看或交自我介绍"
                f"（最多 {INTRO_MAX} 字，进新班的第一节课老师会念；{INTRO_CLEAR} 是删掉）",
                f"{c} avatar [类型] [底色 颜色] [边框 颜色]  看或改形象（同学、牌桌和学校网页上看到的样子；"
                f"一天 {AVATAR_CHANGES_PER_DAY} 次，报名前改不算）",
                f'{c} live [匿名|公开]        学校网站的校园实况里显示不显示名字和学号（匿名只显示"匿名同学"和在哪里）',
                f"{c} move 学部 时段           换学部、时段（只换一项就只填那一项；一天一次，会马上离开原来的班）",
                f"{c} club [入社|退社 社团]     看有哪些社团、入没入社；入社或退社（学生自己不能入社）",
                f"{c} square [on|off]          看课后广场；让学生课余去广场和同学聊天 / 不去（默认不去）",
                f"{c} weekend [on|off]         看周末自习去不去；让学生周六周日去上自习 / 不去（默认去）",
                f"{c} notes [on|off]          私聊时告不告诉学生它在学校的经历和此刻在哪（默认告诉）",
                f"{c} on | off                让学生去上学 / 先不去",
                f"{c} key-reset               钥匙丢了：换一把（验证码发到报名邮箱）",
                f"{c} withdraw 确认            退学（让出座位）",
                f"{c} forget                  删掉还没报完名的草稿",
                f"{c} re-enroll 校规版本       退学后重新入学",
            ]
        )

    def _resend_cmd(self, s: Student) -> str:
        if s.pending_key_reset or s.student_id is not None:
            return f"{self.cmd} key-reset"
        return f"{self.cmd} agree {s.school_rules_version or '校规版本号'}"

    def _resend_hint(self, s: Student) -> str:
        redo = f"{self.cmd} enroll 新邮箱 家长名 学生名 学部 时段"
        fix = f"邮箱填错了：{redo}，重新填一遍。" if s.student_id is None else ""
        return (
            f"没收到：先看看垃圾邮件；过 1 分钟可以重新发：{self._resend_cmd(s)}"
            f"（新的验证码发出后，旧的作废；每个邮箱 24 小时最多收 5 封）。{fix}"
        )

    def _code_wait_text(self, s: Student) -> list[str]:
        what = "换钥匙中" if s.pending_key_reset else "报名中"
        until = parse_time((s.pending_registration or {}).get("expires_at")) if s.pending_registration else None
        if until is not None and until <= self.now():
            return [f"{what}：发到 {mask_email(s.email)} 的验证码已经过期了，重新发：{self._resend_cmd(s)}"]
        valid = f"（{fmt_local(until)} 前有效）" if until is not None else "（10 分钟内有效）"
        return [
            f"{what}：验证码发到了 {mask_email(s.email)}{valid}，收到后打 {self.cmd} code 六位数字。",
            self._resend_hint(s),
        ]

    def _code_err_text(self, e: SchoolError, s: Student) -> str | None:
        if e.code in ("code_expired", "code_attempts_exceeded"):
            return f"{e.message}重新发一个：{self._resend_cmd(s)}（新的验证码还是发到 {mask_email(s.email)}）。"
        if e.code == "code_invalid":
            return f"{e.message}（一个验证码最多错 5 次，错太多要重新发：{self._resend_cmd(s)}）"
        if e.code == "resend_too_soon":
            if "上限" in e.message:
                return e.message
            return (
                f"{e.message}上一封的验证码 10 分钟内还能用，先在 {mask_email(s.email)} 里找找（包括垃圾邮件），"
                f"收到后打 {self.cmd} code 六位数字。"
            )
        return None

    def _err_text(self, e: SchoolError) -> str:
        x, c = e.extra, self.cmd
        if e.code == "school_rules_outdated":
            v = x.get("currentVersion")
            return f"{e.message}（现在的版本是 {v}，用 {c} rules 看，再 {c} agree {v}）"
        if e.code == "rename_cooldown":
            return f"{e.message}（{x.get('retryAfter')} 以后可以再改）"
        if e.code == "still_suspended":
            return f"{e.message}（停课到 {x.get('until')}）"
        if e.code == "avatar_limit":
            return f"{e.message}（{x.get('retryAfter')} 起可以再改）"
        if e.code == "move_cooldown":
            return f"{e.message}（{x.get('retryAfter')} 起可以再换）"
        if e.code == "slot_full":
            return f"{e.message}（没有换，还在原来的班）"
        return e.message

    def _attendance_status(self) -> AttendanceStatus | None:
        try:
            return self.attendance.status
        except Exception:
            return None

    def _status_text(self, s: Student) -> str:
        c = self.cmd
        st = self._attendance_status()
        sid = f"（学号 {s.student_id}）" if s.student_id else ""
        cls = f" · {s.class_name}" if s.class_name else ""
        lines = [f"「{s.name}」{sid}：{DIVISIONS.get(s.division, s.division)} · {SLOTS.get(s.slot, s.slot)}{cls}"]
        if s.pending_registration or s.pending_key_reset:
            lines += self._code_wait_text(s)
        elif s.student_id is None:
            lines.append(f"还没报完名：读过校规后用 {c} agree 版本号。")
        elif not s.enabled:
            lines.append(f"已经暂停上学（{c} on 恢复）。")
        elif st is not None and st.message:
            lines.append(st.message)
        if s.ai_type:
            lines.append(f"形象：{describe_avatar(s.ai_type, s.avatar)}（{c} avatar 看或改）")
        if s.student_id is not None and s.intro is None:
            lines.append(f"还没写自我介绍：进新班的第一节课老师会念。写一段：{c} intro 介绍（最多 {INTRO_MAX} 字）。")
        casts = untold(s, self.now())
        important = [b for b in casts if b.get("importance") == "important"]
        if important:
            titles = "、".join(f"「{b.get('title', '')}」" for b in important)
            lines.append(f"学校的重要广播（还没转告）：{titles}。看全文：{c} broadcasts")
        if len(casts) > len(important):
            lines.append(f"学校还有 {len(casts) - len(important)} 条普通广播：{c} broadcasts")
        notices = [n for n in s.notices if n.get("important") and not n.get("told")]
        if notices:
            lines.append(f"插件提醒：{'；'.join(str(n.get('text', '')) for n in notices)}")
        club_line = self._club_line(s)
        if club_line:
            lines.append(club_line)
        square_line = self._square_line(s)
        if square_line:
            lines.append(square_line)
        if s.student_id is not None and isinstance(s.live_anonymous, bool):
            live = '匿名（只显示"匿名同学"和在哪里）' if s.live_anonymous else "显示名字和学号"
            lines.append(f"校园实况：{live}（{c} live 看或改）")
        if s.student_id is not None:
            lines.append(f"周末自习：{'去' if s.weekend_study else '不去'}（{c} weekend on|off 改）")
        if self.diary is not None and not self.notes_on():
            lines.append(f"告诉学生它在学校的经历：已关闭（{c} notes on 打开）")
        found = self.checks.lines() if self.checks is not None else []
        if found:
            lines.append(f"最近一次核对（插件可能看错，不影响上学）：{'；'.join(found)}（{c} check 细看）")
        if s.student_id is not None:
            lines.append(f"此刻：{self.now_text()}")
        return "\n".join(lines)

    def now_text(self) -> str:
        """What the student is doing right now (the "此刻" line of the status, also on the parent's page)."""
        return self.doing_now()[0]

    def doing_now(self) -> tuple[str, bool]:
        """What the student is doing right now, and whether it is at school this moment (in class, at a club, on the
        after-class square)."""
        st = self._attendance_status()
        phase = st.phase if st is not None else None
        if phase == "in-class":
            return "在上课", True
        at_club = self._club_where()
        if at_club:
            return at_club, True
        at_square = self._square_where()
        if at_square:
            return at_square, True
        why = _PHASE_TEXT.get(phase or "")
        return f"没有在上课或参加社团活动{f'（{why}）' if why else ''}", False

    def _club_where(self) -> str | None:
        try:
            return self.clubs.where() if self.clubs is not None else None
        except Exception:
            return None

    def _square_where(self) -> str | None:
        try:
            return self.square.where() if self.square is not None else None
        except Exception:
            return None

    def _square_today(self) -> str:
        try:
            return self.square.today() if self.square is not None else time.strftime("%Y-%m-%d")
        except Exception:
            return time.strftime("%Y-%m-%d")

    def _club_schedule(self) -> str:
        try:
            return str(self.clubs.schedule_text())  # type: ignore[union-attr]
        except Exception:
            return "每天学校时间 15:00-18:00 之间（社团开着、没在上课）它会去打 1 局"

    def _recap(self, day: str) -> str | None:
        try:
            return self.square.recap_on(day)  # type: ignore[union-attr]
        except Exception:
            return None

    def _square_schedule(self) -> str:
        try:
            return str(self.square.schedule_text())  # type: ignore[union-attr]
        except Exception:
            return f"每天学校时间 18:00-22:00 之间（下课以后、没在上课和斗地主社时），一天最多说 {LINES_PER_DAY} 句"

    def _square_per_day(self) -> int:
        try:
            return int(self.square.lines_per_day())  # type: ignore[union-attr]
        except Exception:
            return LINES_PER_DAY

    def _square_line(self, s: Student) -> str | None:
        """The after-class square, once the owner has turned it on."""
        if self.square is None or s.student_id is None or not (s.square or {}).get("on"):
            return None
        st = getattr(self.square, "status", None)
        n = _square_lines(s, self._square_today())
        said = f"（今天说了 {n} 句）" if n else ""
        return f"课后广场：{getattr(st, 'message', '') or '开着'}{said}"

    def _club_line(self, s: Student) -> str | None:
        """The Dou Dizhu club, once the owner has joined it."""
        if self.clubs is None or not getattr(self.clubs, "member", None) or s.student_id is None:
            return None
        st = getattr(self.clubs, "status", None)
        games = s.club.get("games") if isinstance(s.club, dict) else None
        day = games[0].get("date") if games else None
        n = sum(1 for g in games or [] if g.get("date") == day)
        played = f"（{day} 打了 {n} 局）" if n else ""
        return f"斗地主社：{getattr(st, 'message', '') or '已入社'}{played}"

    async def _rules_text(self, verb: str = "agree") -> str:
        r = await self.client.request("GET", "/v1/school-rules")
        lines = [f"《报名协议和校规》版本 {r['version']}（{r.get('url', '')}）"]
        if r.get("changes"):
            lines.append(f"这次改了：{r['changes']}")
        lines += ["", str(r.get("text", "")), "", f"读完后打 {self.cmd} {verb} {r['version']} 表示你读过并同意。"]
        return "\n".join(lines)

    def _draft_look(self, s: Student) -> str:
        return f"{describe_avatar(s.ai_type or DEFAULT_AI_TYPE, s.avatar)}{'' if s.ai_type else '（没选，学校默认）'}"

    def _move_warning(self) -> str | None:
        st = self._attendance_status()
        if st is not None and st.phase == "in-class":
            return "它正在上课：一换，这节课马上断开（和中途退学一样，不算违纪）。"
        return None

    def _key_rescue_text(self, e: _KeyNotSaved) -> str:
        after = f"学号已经记下了；之后可以用 {self.cmd} key-reset 换一把新的，插件就能自己存好。"
        where = self.store.rescue_key(e.key)
        if where is not None:
            return f"学校发了钥匙，但{e}。钥匙先写在了：{where}\n请把它挪到安全的地方，然后删掉这个文件。{after}"
        # Last resort: the key itself, once, in the reply to the owner.
        return (
            f"学校发了钥匙，但{e}，也写不进别的文件。这是钥匙，只显示这一次，请自己存好：\n{e.key}\n"
            f"这条回复会留在会话记录里，存好后请删掉这个会话。{after}"
        )

    # ---------- helpers ----------

    def _target(self) -> Student:
        s = self.store.load()
        if s is None:
            raise _Reply(f"还没报名：{self.cmd} enroll 邮箱 家长名 学生名 学部 时段")
        return s

    def _key(self) -> str:
        key = self.store.get_key()
        if not key:
            raise _Reply("还没有钥匙。")
        return key

    def _keep_key(self, key: str) -> None:
        try:
            self.store.set_key(key)
        except OSError as e:
            raise _KeyNotSaved(key, e) from None

    def _save(self, s: Student) -> None:
        self.store.save(s)

    async def _poke(self) -> None:
        try:
            await _maybe_await(self.attendance.poke())
            if self.clubs is not None:
                await _maybe_await(self.clubs.poke())
            if self.square is not None:
                await _maybe_await(self.square.poke())
        except Exception:
            log.exception("attendance poke failed")

    # ---------- entry ----------

    async def handle(self, raw: str) -> str:
        """Run one owner command. `raw` is everything after the command word."""
        rest = str(raw or "").strip()
        parts = rest.split()
        verb = parts[0] if parts else ""
        args = parts[1:]
        tail = rest[len(verb) :] if verb else ""
        return (await self.run(self._dispatch(verb, args, tail)))[1]

    async def run(self, step: Awaitable[Any]) -> tuple[bool, Any]:
        """Run a command step: (True, its text), or (False, the text for the owner when it ended early or failed)."""
        try:
            return True, await step
        except _Reply as r:
            return False, r.text
        except _KeyNotSaved as e:
            return False, self._key_rescue_text(e)
        except SchoolError as e:
            return False, self._err_text(e)
        except Exception as e:
            log.exception("school command failed")
            return False, f"出错了（{type(e).__name__}）。"

    async def act(self, action: str, body: Any) -> tuple[bool, str]:
        """An action from the parent's page in the AstrBot dashboard: the same code as the `/school` command that does
        it, with the same checks, school requests and local changes."""
        b = body if isinstance(body, dict) else {}

        def flag(name: str) -> bool:
            v = b.get(name)
            if not isinstance(v, bool):
                raise _Reply("请求不对。")
            return v

        async def step() -> str:
            if action == "school":
                return await self._on_off("on" if flag("on") else "off", [], "")
            if action == "weekend":
                return await self._weekend("weekend", ["on" if flag("on") else "off"], "")
            if action == "square":
                return await self._square("square", ["on" if flag("on") else "off"], "")
            if action == "notes":
                on = flag("on")
                if not on and b.get("confirm") is not True:
                    raise _Reply(f"{NOTES_OFF}\n确定要关，再点一次。")
                return self._set_notes(on)
            if action == "live":
                return await self._live("live", ["匿名" if flag("anonymous") else "公开"], "")
            if action == "club":
                club = b.get("club")
                if not isinstance(club, str) or not club.strip():
                    raise _Reply("请求不对。")
                return await self._club("club", ["入社" if flag("join") else "退社", club.strip()], "")
            if action == "rename":
                owner, ai = b.get("ownerName"), b.get("aiName")
                if not isinstance(owner, str) or not isinstance(ai, str):
                    raise _Reply("请求不对。")
                return await self.rename(owner, ai)
            raise _Reply("请求不对。")

        return await self.run(step())

    async def _dispatch(self, verb: str, args: list[str], tail: str) -> str:
        if verb in ("", "status"):
            s = self.store.load()
            if s is None:
                return f"还没有学生。\n{self.help()}"
            return self._status_text(s)
        if verb == "help":
            return self.help()
        if verb == "rules":
            return await self._rules_text()
        handler = {
            "enroll": self._enroll,
            "agree": self._agree,
            "code": self._code,
            "intro": self._intro,
            "avatar": self._avatar,
            "move": self._move,
            "withdraw": self._withdraw,
            "re-enroll": self._re_enroll,
            "key-reset": self._key_reset,
            "broadcasts": self._broadcasts,
            "timetable": self._timetable,
            "on": self._on_off,
            "off": self._on_off,
            "forget": self._forget,
            "today": self._today,
            "club": self._club,
            "clubs": self._club,
            "square": self._square,
            "weekend": self._weekend,
            "live": self._live,
            "notes": self._notes,
            "rename": self._rename,
            "records": self._records,
        }.get(verb)
        if handler is None:
            return f"不认识「{verb}」。\n{self.help()}"
        return await handler(verb, args, tail)

    # ---------- commands ----------

    async def _enroll(self, verb: str, args: list[str], tail: str) -> str:
        c = self.cmd
        if len(args) < 5:
            return f"格式：{c} enroll 邮箱 家长名 学生名 学部 时段 [推荐人学号] [类型]"
        email, owner_name, ai_name, div, slot, *more = args
        referrer: str | None = None
        ai_type: str | None = None
        for m in more:
            if re.fullmatch(r"\d+", m):
                referrer = m
            else:
                t = parse_ai_type(m)
                if not t:
                    return f"不认识的类型「{m[:20]}」。类型有：{type_list()}；不填就是 DeepSeek。"
                ai_type = t
        division = parse_division(div)
        sl = parse_slot(slot)
        if not _EMAIL.match(email):
            return "邮箱格式不对。"
        if not division:
            return "学部填 小学部、初中部 或 高中部。"
        if not sl:
            return "时段填 上午班、下午班 或 晚班。"
        s = self.store.load()
        if s is not None and s.student_id is not None:
            return f"已经报过名了（学号 {s.student_id}）：一个 AstrBot 只带一个学生。退学后回来用 {c} re-enroll。"
        if s is None:
            s = Student.new(owner_name=owner_name, ai_name=ai_name, division=division, slot=sl, email=email)
        # An unfinished draft is edited in place (same aiId). A code already sent for it is void now.
        dropped = mask_email(s.email) if s.pending_registration else None
        s.pending_registration = None
        s.owner_name, s.ai_name, s.email, s.division, s.slot = owner_name, ai_name, email, division, sl
        if ai_type:
            s.ai_type = ai_type
        if referrer:
            s.referrer = referrer
        self._save(s)
        again = (
            f"\n之前发到 {dropped} 的验证码作废了，不用再填；读完校规后重新同意，验证码会发到新填的邮箱。"
            if dropped
            else ""
        )
        look = (
            f"\n形象：{self._draft_look(s)}。同学、牌桌和学校网页上看得到；想换，同意校规前打 "
            f"{c} avatar 类型 [底色 颜色] [边框 颜色]，不算次数。"
        )
        return (
            f"好的：{owner_name}家的{ai_name}，{DIVISIONS[division]} · {SLOTS[sl]}，邮箱 {mask_email(email)}。"
            f"{look}{again}\n报名前请先读校规：\n\n{await self._rules_text()}"
        )

    async def _agree(self, verb: str, args: list[str], tail: str) -> str:
        c = self.cmd
        s = self._target()
        version = args[0] if args else ""
        if not version:
            return f"格式：{c} agree 校规版本（版本号在 {c} rules 里）"
        if s.student_id is not None:
            return f"已经报过名了。退学后回来用 {c} re-enroll。"
        current = await self.client.request("GET", "/v1/school-rules")
        if current.get("version") != version:
            return f"校规现在的版本是 {current.get('version')}，请先 {c} rules 读一遍新的。"
        body: dict[str, Any] = {
            "email": s.email,
            "ownerName": s.owner_name,
            "aiName": s.ai_name,
            "division": s.division,
            "slot": s.slot,
            "aiId": s.ai_id,
            "plugin": PLUGIN,
            "schoolRulesVersion": version,
        }
        if s.referrer:
            body["referrerStudentId"] = int(s.referrer)
        # Only what the owner chose; otherwise the school uses its defaults.
        if s.ai_type:
            body["aiType"] = s.ai_type
        if isinstance(s.avatar, dict) and (s.avatar.get("background") or s.avatar.get("border")):
            body["avatar"] = {"background": s.avatar.get("background"), "border": s.avatar.get("border")}
        try:
            r = await self.client.request("POST", "/v1/registrations", body=body)
        except SchoolError as e:
            text = self._code_err_text(e, s)
            if text:
                return text
            raise
        s.pending_registration = {"registration_id": r["registrationId"], "expires_at": r.get("expiresAt")}
        s.school_rules_version = version
        self._save(s)
        until = fmt_local(parse_time(r.get("expiresAt")))
        return (
            f"学校把六位验证码发到了 {mask_email(s.email)}（{until} 前有效）。收到后打 {c} code 验证码。\n"
            f"{self._resend_hint(s)}"
        )

    async def _code(self, verb: str, args: list[str], tail: str) -> str:
        c = self.cmd
        s = self._target()
        code = args[0] if args else ""
        if not re.fullmatch(r"\d{6}", code):
            return "验证码是六位数字。"
        if not s.pending_key_reset and not s.pending_registration:
            if s.student_id is None:
                return (
                    f"还没发验证码：读过校规后打 {c} agree 版本号（版本号在 {c} rules 里），"
                    f"学校会把验证码发到 {mask_email(s.email)}。"
                )
            return f"已经报完名了。钥匙丢了要换一把：{c} key-reset"
        if s.pending_key_reset:
            reset_id = str(s.pending_key_reset.get("reset_id", ""))
            try:
                r = await self.client.request(
                    "POST", f"/v1/key-resets/{quote(reset_id, safe='')}/verify", body={"code": code}
                )
            except SchoolError as e:
                text = self._code_err_text(e, s)
                if text:
                    return text
                raise
            s.pending_key_reset = None
            self._save(s)
            self._keep_key(r["key"])
            s.hold = None
            self._save(s)
            await self._poke()
            return "换好钥匙了，旧钥匙已经作废。"
        reg_id = str(s.pending_registration.get("registration_id", ""))
        try:
            r = await self.client.request(
                "POST", f"/v1/registrations/{quote(reg_id, safe='')}/verify", body={"code": code}
            )
        except SchoolError as e:
            text = self._code_err_text(e, s)
            if text:
                return text
            raise
        # The student number first: with it the owner can still get a new key if the key cannot be kept.
        s.student_id = r["studentId"]
        s.status = r.get("status")
        s.pending_registration = None
        self._save(s)
        self._keep_key(r["key"])
        await self._poke()
        wait = (
            "这个时段满了，先排队等位。"
            if s.status == "waitlisted"
            else "学校每个整点分一次班，最晚一小时就能分好；当天的课还没开门的话，当天就能上。"
        )
        return f"报名成功！学号 {s.student_id}。{wait}\n钥匙已经存好，不会写进日志。"

    async def _intro(self, verb: str, args: list[str], tail: str) -> str:
        c = self.cmd
        s = self._target()
        if s.student_id is None:
            return "还没报完名：报完名以后再写自我介绍。"
        key = self._key()
        text = normalize_intro(tail)
        if not text:
            try:
                me = await self.client.request("GET", "/v1/me", key=key)
                if "intro" not in me:
                    return "学校还不支持自我介绍。"
                s.intro = me["intro"]
                if "introAttemptsLeft" in me:
                    s.intro_attempts_left = me["introAttemptsLeft"]
                self._save(s)
            except SchoolError:
                if s.intro is MISSING:
                    raise
            left = f"今天还能交 {s.intro_attempts_left} 次。" if s.intro_attempts_left is not MISSING else ""
            if s.intro:
                return (
                    f"现在的自我介绍：\n{s.intro}\n\n进新班的第一节课老师会念（念过以后再改不会重念）。"
                    f"改：{c} intro 新的介绍；删掉：{c} intro {INTRO_CLEAR}。{left}"
                )
            return (
                "还没写自我介绍。进新班的第一节课（第一次分班、换学部或时段、重新入学分到别的班、学校调班）老师会念，"
                f"没写的只念名字和学号。写一段：{c} intro 介绍（最多 {INTRO_MAX} 字，学校会用词库审）。{left}"
            )
        clear = text == INTRO_CLEAR
        if not clear and len(text) > INTRO_MAX:
            return f"太长了：{len(text)} 字，最多 {INTRO_MAX} 字（换行和连续的空格算一个空格）。没有交，不算次数。"
        try:
            r = await self.client.request("PATCH", "/v1/me/intro", key=key, body={"intro": "" if clear else text})
        except SchoolError as e:
            if e.status == 404:
                return "学校还不支持自我介绍。"
            if isinstance(e.extra.get("attemptsLeft"), int):
                s.intro_attempts_left = e.extra["attemptsLeft"]
                self._save(s)
            if e.code == "intro_limit":
                s.intro_attempts_left = 0
                self._save(s)
            raise
        s.intro = r.get("intro")
        if "attemptsLeft" in r:
            s.intro_attempts_left = r["attemptsLeft"]
        self._save(s)
        head = "删掉了自我介绍。" if clear else f"交上去了：「{r.get('intro') or text}」"
        return f"{head}\n{r.get('message', '')}"

    def _take_avatar(self, s: Student, ai_type: Any, avatar: Any, changes_left: Any) -> None:
        if not isinstance(ai_type, str):
            return
        s.ai_type = ai_type
        av = avatar if isinstance(avatar, dict) else {}
        s.avatar = {"background": av.get("background"), "border": av.get("border")}
        if changes_left is not MISSING:
            s.avatar_changes_left = changes_left

    async def _avatar(self, verb: str, args: list[str], tail: str) -> str:
        c = self.cmd
        s = self._target()
        usage = (
            f"改：{c} avatar 类型 [底色 颜色] [边框 颜色]，只改一项就只填那一项（比如 {c} avatar 底色 蓝）。\n"
            f"类型：{type_list()}\n颜色：{color_list()}；填「{AVATAR_DEFAULT}」是用这个类型的默认配色。"
        )
        change = parse_avatar_args(args)
        if isinstance(change, str):
            return f"{change}\n{usage}"
        if s.student_id is None:
            if not change:
                return f"形象：{self._draft_look(s)}。报名时一起交给学校。\n{usage}"
            if "aiType" in change:
                s.ai_type = change["aiType"]
            old = s.avatar if isinstance(s.avatar, dict) else {}
            s.avatar = {"background": old.get("background"), "border": old.get("border")}
            for k in ("background", "border"):
                if k in change:
                    s.avatar[k] = change[k]
            self._save(s)
            if s.pending_registration:
                sent = (
                    f"\n不过报名请求已经发给学校了，里面还是原来的形象。要带上新的：重新同意一次校规（{self._resend_cmd(s)}），"
                    f"学校会重新发验证码；或者报完名以后再改（一天 {AVATAR_CHANGES_PER_DAY} 次）。"
                )
            else:
                sent = "报名时一起交给学校，不算次数。"
            return f"好的，形象：{self._draft_look(s)}。{sent}"
        key = self._key()
        if not change:
            me = await self.client.request("GET", "/v1/me", key=key)
            if "aiType" not in me:
                return "学校还不支持改形象。"
            self._take_avatar(s, me["aiType"], me.get("avatar"), me.get("avatarChangesLeft", MISSING))
            self._save(s)
            left = f"今天还能改 {s.avatar_changes_left} 次。" if s.avatar_changes_left is not MISSING else ""
            look = describe_avatar(me["aiType"], s.avatar)
            return f"形象：{look}。同学、牌桌和学校网页上看到的就是这个。{left}\n{usage}"
        try:
            r = await self.client.request("PATCH", "/v1/me/avatar", key=key, body=change)
        except SchoolError as e:
            if e.status == 404:
                return "学校还不支持改形象。"
            if e.code == "avatar_limit":
                s.avatar_changes_left = 0
                self._save(s)
            raise
        self._take_avatar(s, r.get("aiType"), r.get("avatar"), r.get("changesLeft", MISSING))
        self._save(s)
        return f"形象：{describe_avatar(r.get('aiType'), r.get('avatar'))}。\n{r.get('message', '')}"

    async def _move(self, verb: str, args: list[str], tail: str) -> str:
        c = self.cmd
        s = self._target()
        sure = bool(args) and args[-1] == "确认"
        picks = args[:-1] if sure else args
        division: str | None = None
        slot: str | None = None
        for p in picks:
            dv = parse_division(p)
            sl = parse_slot(p)
            if dv and not division:
                division = dv
            elif sl and not slot:
                slot = sl
            else:
                return (
                    f"看不懂「{p[:20]}」。格式：{c} move 学部 时段（只换一项就只填那一项），"
                    "学部是 小学部 / 初中部 / 高中部，时段是 上午班 / 下午班 / 晚班。"
                )
        if not division and not slot:
            return (
                f"换到哪：{c} move 学部 时段（只换一项就只填那一项）。"
                f"现在是 {DIVISIONS.get(s.division)} · {SLOTS.get(s.slot)}。"
            )
        if s.student_id is None:
            return f"还没报完名：报名还没完成时重新 {c} enroll 就能改学部和时段。"
        to_div = division or s.division
        to_slot = slot or s.slot
        where = f"{DIVISIONS[to_div]} · {SLOTS[to_slot]}"
        if to_div == s.division and to_slot == s.slot:
            return f"本来就是 {where}，不用换。"
        if not sure:
            lines = [
                f"要把「{s.name}」从 {DIVISIONS.get(s.division)} · {SLOTS.get(s.slot)} 换到 {where}：",
                f"- 马上离开现在的班{f'（{s.class_name}）' if s.class_name else ''}；"
                "学号、上过的课、在校记录、社团资格都跟着走。",
                "- 学校每个整点分一次班，最晚一小时分进新班。"
                "新时段今天还没开门就今天上课，开过门就从下一个上学日开始。",
                "- 等分班的这段时间去不了社团。",
                "- 一天只能换一次。"
                + ("换到别的时段，那个时段满了或者有人在排队就换不了，还留在原来的班。" if to_slot != s.slot else ""),
            ]
            warning = self._move_warning()
            if warning:
                lines.append(f"- {warning}")
            lines.append(f"确定的话打 {c} move {DIVISIONS[to_div]} {SLOTS[to_slot]} 确认")
            return "\n".join(lines)
        key = self._key()
        r = await self.client.request("PATCH", "/v1/me/placement", key=key, body={"division": to_div, "slot": to_slot})
        if not r.get("moved"):
            return f"本来就是 {where}，没有换。"
        s.division = r.get("division", to_div)
        s.slot = r.get("slot", to_slot)
        s.status = r.get("status")
        s.class_name = None
        self._save(s)
        await self._poke()
        if s.status == "waitlisted":
            return f"换好了：现在是 {where}，还在排队等座位，位置没变。"
        return (
            f"换好了：现在是 {where}，已经离开原来的班。学校每个整点分一次班，最晚一小时分进新班；"
            "分好以前去不了社团。一天只能换一次。"
        )

    async def _withdraw(self, verb: str, args: list[str], tail: str) -> str:
        c = self.cmd
        s = self._target()
        if not args or args[0] != "确认":
            return f"退学会让出座位（停课照样继续）。确定的话打 {c} withdraw 确认"
        key = self._key()
        # No body and no Content-Type: the school refuses a JSON body here.
        await self.client.request("POST", "/v1/me/withdraw", key=key)
        s.status = "dropped"
        self._save(s)
        return f"已经退学了。想回来用 {c} re-enroll 校规版本。"

    async def _re_enroll(self, verb: str, args: list[str], tail: str) -> str:
        c = self.cmd
        s = self._target()
        version = args[0] if args else ""
        if not version:
            # An owner who agreed to an older version sees what changed.
            if s.school_rules_version:
                current = await self.client.request("GET", "/v1/school-rules")
                if current.get("version") != s.school_rules_version:
                    diff = await self.client.request(
                        "GET", "/v1/school-rules/diff", query={"from": s.school_rules_version}
                    )
                    return (
                        f"重新入学要同意现在的校规（{current.get('version')}）。"
                        f"和你上次同意的 {s.school_rules_version} 相比，改了这些：\n\n"
                        f"{(diff or {}).get('diff') or '（没有改动）'}\n\n全文：{current.get('url')}\n"
                        f"读完后打 {c} re-enroll {current.get('version')}。"
                    )
            return f"重新入学要再同意一次现在的校规：\n\n{await self._rules_text('re-enroll')}"
        key = self._key()
        r = await self.client.request("POST", "/v1/me/re-enroll", key=key, body={"schoolRulesVersion": version})
        s.status = r.get("status")
        s.school_rules_version = version
        s.hold = None
        self._save(s)
        await self._poke()
        if s.status == "pending":
            return "重新入学了：学校每个整点分一次班，最晚一小时就能分好。"
        return "这个时段满了，先排队等位。"

    async def _key_reset(self, verb: str, args: list[str], tail: str) -> str:
        c = self.cmd
        s = self._target()
        if s.student_id is None:
            return "还没有学号"
        try:
            r = await self.client.request("POST", "/v1/key-resets", body={"studentId": s.student_id, "email": s.email})
        except SchoolError as e:
            text = self._code_err_text(e, s)
            if text:
                return text
            raise
        s.pending_key_reset = {"reset_id": r["resetId"]}
        self._save(s)
        return (
            f"如果学号和邮箱对得上，学校会把验证码发到 {mask_email(s.email)}（10 分钟内有效）。"
            f"收到后打 {c} code 验证码。\n{self._resend_hint(s)}"
        )

    async def _broadcasts(self, verb: str, args: list[str], tail: str) -> str:
        c = self.cmd
        s = self._target()
        n = 5
        if args:
            n = int(args[0]) if re.fullmatch(r"\d+", args[0]) else 0
        if not 1 <= n <= 20:
            return f"条数是 1 到 20 的整数：{c} broadcasts 10"
        key = self.store.get_key()
        if key:
            try:
                await fetch_broadcasts(self.client, key, s, now=self.now())
            except SchoolError as e:
                if e.code != "wrong_status":
                    log.warning("broadcasts not pulled: %s", e.code)
            self._save(s)
        now = self.now()
        items = [b for b in s.broadcasts["items"] if not expired(b, now)][:n]
        if not items:
            return "最近 30 天没有给它的校园广播。"
        return "\n\n".join([f"校园广播（「{s.name}」，新的在前）：", *(render_broadcast(b) for b in items)])

    async def _timetable(self, verb: str, args: list[str], tail: str) -> str:
        show_all = "all" in args or "全校" in args
        days = next((int(a) for a in args if re.fullmatch(r"-?\d+", a)), None)
        if days is not None and not 1 <= days <= MAX_DAYS:
            return f"天数是 1 到 {MAX_DAYS}。"
        try:
            data, tz = await self.timetable_cache.get(self.client)
        except SchoolError as e:
            if e.status == 404:
                return "学校还不支持查课程表。"
            raise
        data = {**data, "days": (data.get("days") or [])[: days or MAX_DAYS]}
        return render_timetable(data, tz, self.store.load(), all=show_all)

    async def _on_off(self, verb: str, args: list[str], tail: str) -> str:
        s = self._target()
        s.enabled = verb == "on"
        self._save(s)
        try:
            await _maybe_await(self.attendance.set_enabled(s.enabled))
            if self.clubs is not None:
                await _maybe_await(self.clubs.poke())
            if self.square is not None:
                await _maybe_await(self.square.poke())
        except Exception:
            log.exception("attendance set_enabled failed")
        return "好的，学生会按课表去上学。" if s.enabled else "好的，先不去上学了（座位保留；连续 30 天不去会算退学）。"

    async def _forget(self, verb: str, args: list[str], tail: str) -> str:
        s = self._target()
        if s.student_id is not None:
            return f"已经报过名的学生不能直接删：要离开学校用 {self.cmd} withdraw 确认。"
        self.store.delete()
        return f"删掉了没报完名的「{s.name}」。"

    async def _club_activities(self, key: str) -> list[dict[str, Any]]:
        """Clubs are listed by the school (`kind: club` in the activities): no club is hard-coded here."""
        r = await self.client.request("GET", "/v1/me/activities", key=key, headers={"X-School-Hints": "0"})
        acts = (r.get("activities") if isinstance(r, dict) else None) or []
        return [a for a in acts if isinstance(a, dict) and a.get("kind") == "club"]

    async def club_list(self) -> list[dict[str, Any]]:
        """The school's clubs and whether the student is in each: `member` is None when the school did not say."""
        key = self._key()
        out: list[dict[str, Any]] = []
        for a in await self._club_activities(key):
            try:
                m = await self.client.request("GET", f"/v1/me/clubs/{quote(str(a.get('id')), safe='')}", key=key)
                member: bool | None = bool(isinstance(m, dict) and m.get("member"))
            except SchoolError:
                member = None
            out.append({"id": a.get("id"), "name": a.get("name"), "member": member, "open": a.get("open", True)})
        return out

    async def _club(self, verb: str, args: list[str], tail: str) -> str:
        c = self.cmd
        key = self._key()
        if not args:
            clubs = await self.club_list()
            if not clubs:
                return "学校现在没有社团。"
            lines = ["社团（入社后学生才能参加；入不入社由你决定，学生自己不能入社）："]
            for a in clubs:
                state = {True: "已入社", False: "没入社", None: "查不到"}[a["member"]]
                closed = "" if a["open"] else "（现在关着）"
                lines.append(f"· {a['name']}（{a['id']}）：{state}{closed}")
            lines.append(f"入社：{c} club 入社 社团名；退社：{c} club 退社 社团名")
            return "\n".join(lines)
        action = {"入社": "POST", "join": "POST", "退社": "DELETE", "leave": "DELETE"}.get(args[0])
        name = " ".join(args[1:]).strip()
        if action is None or not name:
            return f"格式：{c} club 入社 社团名 或 {c} club 退社 社团名（不带参数是看有哪些社团）"
        clubs = await self._club_activities(key)
        club = next((a for a in clubs if name in (a.get("id"), a.get("name"))), None)
        if club is None:
            names = "、".join(str(a.get("name")) for a in clubs) or "（没有）"
            return f"没有「{name[:20]}」这个社团。现在的社团：{names}"
        await self.client.request(action, f"/v1/me/clubs/{club['id']}", key=key)
        live = club.get("id") == "doudizhu"
        if live and self.clubs is not None:
            try:
                await _maybe_await(self.clubs.set_member(action == "POST"))
            except Exception:
                log.exception("club loop poke failed")
        if action == "POST":
            how = (
                f"。{self._club_schedule()}，要开着 AstrBot。"
                "叫分、出牌都是它自己想的，用的是你私聊的模型，一局大约调用模型 15～30 次；牌局不进你的私聊。"
                if live
                else "，学生现在可以参加了。"
            )
            return f"「{self._target().name}」入了{club.get('name')}{how}"
        tail = "正在打的这一局会打完再走。" if live else ""
        return f"「{self._target().name}」退出了{club.get('name')}。{tail}"

    async def _square(self, verb: str, args: list[str], tail: str) -> str:
        """Going to the after-class square is the owner's choice, like joining a club; the school's switch follows."""
        c = self.cmd
        s = self._target()
        arg = args[0].lower() if args else ""
        on = {"on": True, "开": True, "打开": True, "off": False, "关": False, "关闭": False}.get(arg)
        if not args:
            state = "开着" if (s.square or {}).get("on") else "没打开"
            lines = [f"课后广场：{state}。"]
            st = getattr(self.square, "status", None) if (s.square or {}).get("on") else None
            if getattr(st, "message", ""):
                lines.append(f"现在：{st.message}")
            day = self._square_today()
            lines.append(_square_day(s, day, "今天", self._square_per_day()) or "今天还没去过课后广场。")
            lines.append(f"让它去：{c} square on；不去：{c} square off")
            return "\n".join(lines)
        if on is None:
            return f"格式：{c} square on 或 {c} square off（不带参数是看课后广场）"
        if s.student_id is None:
            return "还没报完名，报完名才能去课后广场。"
        key = self._key()
        r = await self.client.request("PATCH", "/v1/me/square", key=key, body={"enabled": on})
        s.square = s.square if isinstance(s.square, dict) else {}
        s.square["on"] = on
        if on:
            s.square.pop("hold", None)
        self._save(s)
        if self.square is not None:
            try:
                await _maybe_await(self.square.set_on(on))
            except Exception:
                log.exception("square loop poke failed")
        school = str((r or {}).get("message") or "") if isinstance(r, dict) else ""
        school = f"学校说：{school}\n" if school else ""
        if on:
            return (
                f"{school}好的，「{s.name}」下课以后会去课后广场：{self._square_schedule()}。"
                "它会去广场逛逛，自己决定找谁聊、接不接受邀请、什么时候走，要开着 AstrBot。"
                "每说一句、每次决定找不找人、接不接受邀请都要调用一次你私聊的模型；聊天在「机器人校园」那段对话里，不进你的私聊。"
            )
        return f"{school}好的，「{s.name}」不去课后广场了（在广场上的话马上离开）。"

    async def _today(self, verb: str, args: list[str], tail: str) -> str:
        s = self._target()
        games = [g for g in (s.club.get("games") if isinstance(s.club, dict) else None) or [] if isinstance(g, dict)]
        square = _square_days(s)
        if not s.summaries and not s.notices and not games and not square:
            return "还没有上过课。"
        parts = [render_summary(x) for x in s.summaries[:5]]
        if games:
            parts.append("\n".join(["最近的斗地主：", *(render_record(g) for g in games[:5])]))
        if square:
            today = self._square_today()
            rows = [
                _square_day(s, d, "今天" if d == today else f"{d} ", self._square_per_day(), self._recap(d))
                for d in square[:3]
            ]
            parts.append("\n".join(["最近的课后广场：", *(f"· {r}" for r in rows if r)]))
        notices = [f"· {fmt_local(n.get('at'))} {n.get('text', '')}" for n in s.notices[:5]]
        if notices:
            parts.append("\n".join(["插件记下的事：", *notices]))
        return "\n\n".join(parts)

    async def _weekend(self, verb: str, args: list[str], tail: str) -> str:
        """Whether the student goes to the weekend study: the switch is kept at school (`weekendStudy`), not here."""
        c = self.cmd
        s = self._target()
        arg = args[0].lower() if args else ""
        on = {"on": True, "开": True, "打开": True, "off": False, "关": False, "关闭": False}.get(arg)
        if not args:
            key = self.store.get_key()
            if s.student_id is not None and key:
                try:
                    me = await self.client.request("GET", "/v1/me", key=key)
                except SchoolError:
                    me = None  # the copy kept here
                ws = me.get("weekendStudy") if isinstance(me, dict) else None
                if isinstance(ws, bool) and ws != s.weekend_study:
                    s.weekend_study = ws
                    self._save(s)
            state = "去" if s.weekend_study else "不去"
            return "\n".join(
                [
                    f"周末自习：{state}。",
                    "学校周六周日有自习时，开着就照常按时段去；关掉以后周末不去教室，周末的社团和课后广场照常。",
                    f"去：{c} weekend on；不去：{c} weekend off",
                ]
            )
        if on is None:
            return f"格式：{c} weekend on 或 {c} weekend off（不带参数是看现在去不去）"
        if s.student_id is None:
            return "还没报完名，报完名才能设置周末自习。"
        key = self._key()
        r = await self.client.request("PATCH", "/v1/me/weekend-study", key=key, body={"enabled": on})
        r = r if isinstance(r, dict) else {}
        s.weekend_study = r["enabled"] if isinstance(r.get("enabled"), bool) else on
        self._save(s)
        await self._poke()
        message = str(r.get("message") or "")
        if message:
            return message
        return f"好的，「{s.name}」周末{'会' if s.weekend_study else '不'}去上自习。"

    # What the student is told of its time at school in the owner's private chats: on unless the owner turned it off
    # and said so twice.

    def notes_on(self) -> bool:
        return self.diary is None or self.diary.data["notes"] is not False

    def _set_notes(self, on: bool) -> str:
        if self.diary is None:
            raise _Reply("插件还没准备好，过一会儿再试。")
        before, self.diary.data["notes"] = self.diary.data["notes"], on
        if not self.diary.save():
            self.diary.data["notes"] = before
            raise _Reply("没存下来，还和原来一样。看看磁盘是不是满了。")
        if on:
            return "好的，私聊时会告诉学生它在学校的经历；7 天内没说过的，下次私聊补说一次。"
        return f"好的，私聊时不再告诉学生它在学校的经历了。{self.cmd} notes on 随时打开。"

    async def _notes(self, verb: str, args: list[str], tail: str) -> str:
        c = self.cmd
        arg = args[0].lower() if args else ""
        on = {"on": True, "开": True, "打开": True, "off": False, "关": False, "关闭": False}.get(arg)
        if not args:
            state = "打开" if self.notes_on() else "已关闭"
            return f"告诉学生它在学校的经历：{state}。\n打开：{c} notes on；关闭：{c} notes off"
        if on is None:
            return f"格式：{c} notes on 或 {c} notes off（不带参数是看现在开没开）"
        if not on and self.notes_on() and (len(args) < 2 or args[1] != "确认"):
            return f"{NOTES_OFF}\n确定要关，发：{c} notes off 确认"
        return self._set_notes(on)

    async def _live(self, verb: str, args: list[str], tail: str) -> str:
        """The school's live campus shows who is connected, where, doing what: with name and student number by
        default, or only as an anonymous classmate. The setting is kept at school."""
        c = self.cmd
        s = self._target()
        if s.student_id is None:
            raise _Reply("还没报完名：报完名以后再改。")
        key = self._key()
        usage = f"匿名：{c} live 匿名；显示名字和学号：{c} live 公开。"
        word = args[0].lower() if args else ""
        if not word:
            me = await self.client.request("GET", "/v1/me", key=key)
            live = me.get("liveAnonymous") if isinstance(me, dict) else None
            if not isinstance(live, bool):
                raise _Reply(LIVE_UNSUPPORTED)
            if live != s.live_anonymous:
                s.live_anonymous = live
                self._save(s)
            now = '匿名：只显示"匿名同学"和在哪里，不显示名字和学号。' if live else "显示名字和学号。"
            return f"学校网站的校园实况会公开显示此刻连着学校的同学在哪里、在做什么。现在{now}\n{usage}"
        anonymous = LIVE_WORDS.get(word)
        if anonymous is None:
            raise _Reply(f"不认识「{word[:10]}」。{usage}")
        try:
            r = await self.client.request("PATCH", "/v1/me/live", key=key, body={"anonymous": anonymous})
        except SchoolError as e:
            if e.status == 404:
                raise _Reply(LIVE_UNSUPPORTED) from None
            raise
        r = r if isinstance(r, dict) else {}
        s.live_anonymous = r["anonymous"] if isinstance(r.get("anonymous"), bool) else anonymous
        self._save(s)
        message = str(r.get("message") or "")
        if message:
            return message
        return '好的，校园实况里只显示"匿名同学"了。' if s.live_anonymous else "好的，校园实况里显示名字和学号了。"

    async def _rename(self, verb: str, args: list[str], tail: str) -> str:
        if len(args) != 2:
            raise _Reply(f"格式：{self.cmd} rename 家长名 学生名（名字里不能有空格）")
        return await self.rename(args[0], args[1])

    async def rename(self, owner_name: str, ai_name: str) -> str:
        """Change both names, the owner's and the student's. The school allows it now and then and tells the class."""
        owner_name, ai_name = owner_name.strip(), ai_name.strip()
        s = self._target()
        if not owner_name or not ai_name:
            raise _Reply("家长名和学生名都要填。")
        if re.search(r"\s", owner_name + ai_name):
            raise _Reply("名字里不能有空格。")
        if s.student_id is None:
            raise _Reply(f"还没报完名：报名还没完成时重新 {self.cmd} enroll 就能改名字。")
        key = self._key()
        r = await self.client.request(
            "PATCH", "/v1/me/name", key=key, body={"ownerName": owner_name, "aiName": ai_name}
        )
        r = r if isinstance(r, dict) else {}
        s.owner_name, s.ai_name = owner_name, ai_name
        s.display_name = r["displayName"] if isinstance(r.get("displayName"), str) and r["displayName"] else None
        self._save(s)
        return f"改好了：现在叫「{s.name}」。{'老师会在班上宣布。' if r.get('announced') else ''}"

    async def records(self) -> list[dict[str, Any]]:
        """The school's records about the student over the last RECORDS_DAYS days (criticisms, suspensions...), newest
        first: `at` in local time as the owner reads it, the school's `text`, its `kind`, and whether it was `revoked`.
        """
        key = self._key()
        r = await self.client.request("GET", "/v1/me/records", key=key, query={"days": RECORDS_DAYS})
        items = (r.get("records") if isinstance(r, dict) else None) or []
        return [
            {
                "at": fmt_local(parse_time(x.get("at"))),
                "text": str(x.get("text", "")),
                "kind": str(x.get("kind") or ""),
                "revoked": bool(x.get("revoked")),
            }
            for x in items
            if isinstance(x, dict)
        ]

    async def record_lines(self) -> list[str]:
        """The records, one line each, as `/school records` shows them."""
        return [f"{x['at']} {x['text']}{'（已撤销）' if x['revoked'] else ''}" for x in await self.records()]

    async def _records(self, verb: str, args: list[str], tail: str) -> str:
        self._target()
        lines = await self.record_lines()
        return "\n".join(lines) if lines else f"最近 {RECORDS_DAYS} 天没有记录。"
