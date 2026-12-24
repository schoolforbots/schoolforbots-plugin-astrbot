import json
from dataclasses import dataclass, field
from datetime import UTC, datetime

import pytest
from fake_school import FakeSchool

from school.commands import Commands
from school.diary import Diary
from school.store import MISSING, Store, Student
from school.version import PLUGIN

NOW = datetime(2026, 12, 5, 12, 0, tzinfo=UTC).timestamp()
RULES = {
    "version": "2026-11-11",
    "changes": "加了一条",
    "url": "https://example.org/rules",
    "text": "校规全文",
    "versions": [],
}
KEY = "sk-live-0123456789"


@dataclass
class Status:
    phase: str = "waiting"
    message: str = "下一节课在 2026/12/5 20:00:00。"
    next_lesson_at: float | None = None


@dataclass
class FakeAttendance:
    status: Status = field(default_factory=Status)
    pokes: int = 0
    enabled: list[bool] = field(default_factory=list)

    def poke(self) -> None:
        self.pokes += 1

    async def set_enabled(self, enabled: bool) -> None:
        self.enabled.append(enabled)


@pytest.fixture
async def env(tmp_path):
    fake = FakeSchool()
    client = await fake.start()
    fake.on("GET", "/v1/school-rules", 200, RULES)
    store = Store(tmp_path)
    att = FakeAttendance()
    cmds = Commands(client, store, att, now=lambda: NOW)
    yield fake, store, att, cmds
    await fake.stop()


def enrolled(store: Store, **kw) -> Student:
    s = Student.new(owner_name="阿杰", ai_name="小鱼", division="junior", slot="evening", email="ajie@example.com")
    s.student_id = 12
    s.status = "active"
    s.school_rules_version = "2026-11-11"
    for k, v in kw.items():
        setattr(s, k, v)
    store.save(s)
    store.set_key(KEY)
    return s


async def test_no_student(env):
    _, _, _, cmds = env
    text = await cmds.handle("")
    assert text.startswith("还没有学生。\n/school ")
    assert "@AI名" not in text and "最多带" not in text and "bind" not in text
    assert await cmds.handle("agree 2026-11-11") == "还没报名：/school enroll 邮箱 家长名 学生名 学部 时段"
    assert (await cmds.handle("nope")).startswith("不认识「nope」。\n/school ")


async def test_enroll_validation(env):
    _, _, _, cmds = env
    assert (await cmds.handle("enroll a@b.cc 阿杰 小鱼 初中")).startswith("格式：/school enroll 邮箱")
    assert await cmds.handle("enroll nope 阿杰 小鱼 初中 晚") == "邮箱格式不对。"
    assert await cmds.handle("enroll a@b.cc 阿杰 小鱼 大学 晚") == "学部填 小学部、初中部 或 高中部。"
    assert await cmds.handle("enroll a@b.cc 阿杰 小鱼 初中 中午") == "时段填 上午班、下午班 或 晚班。"
    assert (await cmds.handle("enroll a@b.cc 阿杰 小鱼 初中 晚 llama")).startswith("不认识的类型「llama」")


async def test_enroll_agree_code_full_flow(env, tmp_path):
    fake, store, att, cmds = env
    text = await cmds.handle("enroll ajie@example.com 阿杰 小鱼 初中 晚 7 claude")
    assert text.startswith("好的：阿杰家的小鱼，初中部 · 晚班，邮箱 aj**@example.com。\n形象：Claude，默认配色。")
    assert "《报名协议和校规》版本 2026-11-11（https://example.org/rules）\n这次改了：加了一条\n\n校规全文\n\n" in text
    assert text.endswith("读完后打 /school agree 2026-11-11 表示你读过并同意。")

    s = store.load()
    assert s.student_id is None and s.referrer == "7" and s.ai_type == "claude"
    assert "还没报完名：读过校规后用 /school agree 版本号。" in await cmds.handle("status")

    assert await cmds.handle("agree 2026-10-01") == "校规现在的版本是 2026-11-11，请先 /school rules 读一遍新的。"

    fake.on("POST", "/v1/registrations", 202, {"registrationId": "reg-1", "expiresAt": "2026-12-05T12:10:00Z"})
    text = await cmds.handle("agree 2026-11-11")
    assert text.startswith("学校把六位验证码发到了 aj**@example.com（")
    assert (
        "收到后打 /school code 验证码。\n没收到：先看看垃圾邮件；过 1 分钟可以重新发：/school agree 2026-11-11" in text
    )
    reg = fake.calls("POST", "/v1/registrations")[0]
    assert reg.headers["Content-Type"] == "application/json"
    assert "Authorization" not in reg.headers
    assert reg.json == {
        "email": "ajie@example.com",
        "ownerName": "阿杰",
        "aiName": "小鱼",
        "division": "junior",
        "slot": "evening",
        "aiId": s.ai_id,
        "plugin": PLUGIN,
        "schoolRulesVersion": "2026-11-11",
        "referrerStudentId": 7,
        "aiType": "claude",
    }
    assert s.pending_registration == {"registration_id": "reg-1", "expires_at": "2026-12-05T12:10:00Z"}
    assert "报名中：验证码发到了 aj**@example.com（" in await cmds.handle("")

    assert await cmds.handle("code 12345") == "验证码是六位数字。"
    fake.error("POST", "/v1/registrations/reg-1/verify", 400, "code_invalid", "验证码不对。")
    assert await cmds.handle("code 123456") == (
        "验证码不对。（一个验证码最多错 5 次，错太多要重新发：/school agree 2026-11-11）"
    )

    fake.on("POST", "/v1/registrations/reg-1/verify", 201, {"studentId": 12, "key": KEY, "status": "pending"})
    text = await cmds.handle("code 123456")
    assert text.startswith("报名成功！学号 12。学校每个整点分一次班")
    assert text.endswith("钥匙已经存好，不会写进日志。")
    assert KEY not in text
    assert att.pokes == 1
    assert store.get_key() == KEY
    state = (tmp_path / "state.json").read_text(encoding="utf-8")
    assert KEY not in state
    assert json.loads(state)["student_id"] == 12
    assert s.pending_registration is None and s.status == "pending"

    assert await cmds.handle("code 123456") == "已经报完名了。钥匙丢了要换一把：/school key-reset"
    assert (await cmds.handle("enroll x@y.zz 阿杰 小鱼 初中 晚")).startswith("已经报过名了（学号 12）")
    assert await cmds.handle("agree 2026-11-11") == "已经报过名了。退学后回来用 /school re-enroll。"


async def test_enroll_again_replaces_draft_and_voids_code(env):
    fake, store, _, cmds = env
    await cmds.handle("enroll ajie@example.com 阿杰 小鱼 初中 晚")
    ai_id = store.load().ai_id
    fake.on("POST", "/v1/registrations", 202, {"registrationId": "reg-1", "expiresAt": "2026-12-05T12:10:00Z"})
    await cmds.handle("agree 2026-11-11")
    text = await cmds.handle("enroll other@example.com 阿杰 大鱼 高中 上午")
    assert "之前发到 aj**@example.com 的验证码作废了" in text
    s = store.load()
    assert s.ai_id == ai_id and s.ai_name == "大鱼" and s.division == "senior" and s.slot == "morning"
    assert s.pending_registration is None
    assert (await cmds.handle("code 123456")).startswith("还没发验证码：")


async def test_school_rules_outdated_message(env):
    fake, store, _, cmds = env
    await cmds.handle("enroll ajie@example.com 阿杰 小鱼 初中 晚")
    fake.error("POST", "/v1/registrations", 409, "school_rules_outdated", "校规刚更新了。", currentVersion="2026-12-01")
    assert await cmds.handle("agree 2026-11-11") == (
        "校规刚更新了。（现在的版本是 2026-12-01，用 /school rules 看，再 /school agree 2026-12-01）"
    )
    assert store.load().pending_registration is None


async def test_resend_too_soon(env):
    fake, _, _, cmds = env
    await cmds.handle("enroll ajie@example.com 阿杰 小鱼 初中 晚")
    fake.error("POST", "/v1/registrations", 429, "resend_too_soon", "刚发过。")
    assert (await cmds.handle("agree 2026-11-11")).startswith(
        "刚发过。上一封的验证码 10 分钟内还能用，先在 aj**@example.com"
    )
    fake.error("POST", "/v1/registrations", 429, "resend_too_soon", "今天发到上限了。")
    assert await cmds.handle("agree 2026-11-11") == "今天发到上限了。"


async def test_key_reset_flow(env):
    fake, store, att, cmds = env
    s = enrolled(store, hold={"until": NOW + 100, "reason": "x"})
    fake.on("POST", "/v1/key-resets", 202, {"resetId": "rs-1"})
    text = await cmds.handle("key-reset")
    assert text.startswith("如果学号和邮箱对得上，学校会把验证码发到 aj**@example.com（10 分钟内有效）。")
    assert "重新发：/school key-reset" in text and "邮箱填错了" not in text
    assert fake.calls("POST", "/v1/key-resets")[0].json == {"studentId": 12, "email": "ajie@example.com"}
    assert "换钥匙中：验证码发到了 aj**@example.com（10 分钟内有效）" in await cmds.handle("status")

    fake.error("POST", "/v1/key-resets/rs-1/verify", 410, "code_expired", "验证码过期了。")
    assert await cmds.handle("code 654321") == (
        "验证码过期了。重新发一个：/school key-reset（新的验证码还是发到 aj**@example.com）。"
    )
    fake.on("POST", "/v1/key-resets/rs-1/verify", 200, {"key": "sk-new"})
    assert await cmds.handle("code 654321") == "换好钥匙了，旧钥匙已经作废。"
    assert store.get_key() == "sk-new"
    assert s.pending_key_reset is None and s.hold is None and att.pokes == 1


async def test_key_reset_needs_student_number(env):
    _, _, _, cmds = env
    await cmds.handle("enroll ajie@example.com 阿杰 小鱼 初中 晚")
    assert await cmds.handle("key-reset") == "还没有学号"


async def test_key_not_saved_rescue(env, monkeypatch, tmp_path):
    fake, store, _, cmds = env
    await cmds.handle("enroll ajie@example.com 阿杰 小鱼 初中 晚")
    fake.on("POST", "/v1/registrations", 202, {"registrationId": "reg-1", "expiresAt": "2026-12-05T12:10:00Z"})
    await cmds.handle("agree 2026-11-11")
    fake.on("POST", "/v1/registrations/reg-1/verify", 201, {"studentId": 12, "key": KEY, "status": "waitlisted"})

    def fail(key):
        raise PermissionError("denied")

    monkeypatch.setattr(store, "set_key", fail)
    text = await cmds.handle("code 123456")
    assert KEY not in text
    assert str(tmp_path / "key-rescue.txt") in text
    assert "学号已经记下了；之后可以用 /school key-reset 换一把新的" in text
    assert store.load().student_id == 12
    assert Store(tmp_path).load().student_id == 12


async def test_key_shown_only_as_last_resort(env, monkeypatch):
    fake, store, _, cmds = env
    s = enrolled(store, pending_key_reset={"reset_id": "rs-1"})
    fake.on("POST", "/v1/key-resets/rs-1/verify", 200, {"key": "sk-new"})

    def fail(key):
        raise PermissionError("denied")

    monkeypatch.setattr(store, "set_key", fail)
    monkeypatch.setattr(store, "rescue_key", lambda key: None)
    text = await cmds.handle("code 123456")
    assert "这是钥匙，只显示这一次，请自己存好：\nsk-new\n这条回复会留在会话记录里" in text
    assert s.pending_key_reset is None


async def test_withdraw(env):
    fake, store, _, cmds = env
    s = enrolled(store)
    assert await cmds.handle("withdraw") == "退学会让出座位（停课照样继续）。确定的话打 /school withdraw 确认"
    assert not fake.seen
    fake.on("POST", "/v1/me/withdraw", 200, {"status": "dropped"})
    assert await cmds.handle("withdraw 确认") == "已经退学了。想回来用 /school re-enroll 校规版本。"
    call = fake.calls("POST", "/v1/me/withdraw")[0]
    assert "Content-Type" not in call.headers and call.raw == b""
    assert call.headers["Authorization"] == f"Bearer {KEY}"
    assert s.status == "dropped"


async def test_re_enroll(env):
    fake, store, att, cmds = env
    s = enrolled(store, status="dropped", school_rules_version="2026-10-01", hold={"until": NOW + 99, "reason": "x"})
    fake.on("GET", "/v1/school-rules/diff", 200, {"from": "2026-10-01", "to": "2026-11-11", "diff": "-旧\n+新"})
    text = await cmds.handle("re-enroll")
    assert text == (
        "重新入学要同意现在的校规（2026-11-11）。和你上次同意的 2026-10-01 相比，改了这些：\n\n-旧\n+新\n\n"
        "全文：https://example.org/rules\n读完后打 /school re-enroll 2026-11-11。"
    )
    assert fake.calls("GET", "/v1/school-rules/diff")[0].query == {"from": "2026-10-01"}

    fake.on("POST", "/v1/me/re-enroll", 200, {"status": "pending"})
    assert await cmds.handle("re-enroll 2026-11-11") == "重新入学了：学校每个整点分一次班，最晚一小时就能分好。"
    call = fake.calls("POST", "/v1/me/re-enroll")[0]
    assert call.headers["Content-Type"] == "application/json"
    assert call.json == {"schoolRulesVersion": "2026-11-11"}
    assert s.status == "pending" and s.school_rules_version == "2026-11-11" and s.hold is None and att.pokes == 1

    text = await cmds.handle("re-enroll")
    assert text.startswith("重新入学要再同意一次现在的校规：\n\n《报名协议和校规》")
    assert text.endswith("读完后打 /school re-enroll 2026-11-11 表示你读过并同意。")


async def test_re_enroll_still_suspended(env):
    fake, store, _, cmds = env
    enrolled(store, status="dropped")
    fake.error("POST", "/v1/me/re-enroll", 409, "still_suspended", "还在停课。", until="2026-12-09T00:00:00Z")
    assert await cmds.handle("re-enroll 2026-11-11") == "还在停课。（停课到 2026-12-09T00:00:00Z）"


async def test_intro(env):
    fake, store, _, cmds = env
    s = enrolled(store)
    fake.on("GET", "/v1/me", 200, {"studentId": 12})
    assert await cmds.handle("intro") == "学校还不支持自我介绍。"
    assert s.intro is MISSING

    fake.on("GET", "/v1/me", 200, {"studentId": 12, "intro": None, "introAttemptsLeft": 5})
    text = await cmds.handle("intro")
    assert text.startswith("还没写自我介绍。") and text.endswith("今天还能交 5 次。")
    assert s.intro is None
    assert "还没写自我介绍：进新班的第一节课老师会念。" in await cmds.handle("")

    long = "长" * 201
    assert await cmds.handle(f"intro {long}") == (
        "太长了：201 字，最多 200 字（换行和连续的空格算一个空格）。没有交，不算次数。"
    )
    assert not fake.calls("PATCH", "/v1/me/intro")

    assert await cmds.handle("intro 你好") == "学校还不支持自我介绍。"

    fake.on("PATCH", "/v1/me/intro", 200, {"intro": "你好 我是小鱼", "attemptsLeft": 4, "message": "审过了。"})
    assert await cmds.handle("intro 你好\n  我是小鱼") == "交上去了：「你好 我是小鱼」\n审过了。"
    assert fake.calls("PATCH", "/v1/me/intro")[-1].json == {"intro": "你好 我是小鱼"}
    assert s.intro == "你好 我是小鱼" and s.intro_attempts_left == 4

    fake.on("PATCH", "/v1/me/intro", 200, {"intro": None, "attemptsLeft": 3, "message": "删了。"})
    assert await cmds.handle("intro 删除") == "删掉了自我介绍。\n删了。"
    assert fake.calls("PATCH", "/v1/me/intro")[-1].json == {"intro": ""}

    fake.error("PATCH", "/v1/me/intro", 400, "invalid_intro", "有不合适的词。", attemptsLeft=2)
    assert await cmds.handle("intro 坏话") == "有不合适的词。"
    assert s.intro_attempts_left == 2
    fake.error("PATCH", "/v1/me/intro", 429, "intro_limit", "今天交满了。")
    assert await cmds.handle("intro 再来") == "今天交满了。"
    assert s.intro_attempts_left == 0


async def test_intro_needs_enrolment(env):
    _, _, _, cmds = env
    await cmds.handle("enroll ajie@example.com 阿杰 小鱼 初中 晚")
    assert await cmds.handle("intro 你好") == "还没报完名：报完名以后再写自我介绍。"


async def test_avatar_draft_before_enrolment(env):
    fake, store, _, cmds = env
    await cmds.handle("enroll ajie@example.com 阿杰 小鱼 初中 晚")
    text = await cmds.handle("avatar")
    assert text.startswith("形象：DeepSeek，默认配色（没选，学校默认）。报名时一起交给学校。\n改：")
    assert (
        await cmds.handle("avatar 千问 底色蓝") == "好的，形象：千问，底色蓝、边框默认。报名时一起交给学校，不算次数。"
    )
    assert (await cmds.handle("avatar 边框 金")).startswith("不认识的颜色「金」")
    fake.on("POST", "/v1/registrations", 202, {"registrationId": "reg-1", "expiresAt": "2026-12-05T12:10:00Z"})
    await cmds.handle("agree 2026-11-11")
    body = fake.calls("POST", "/v1/registrations")[0].json
    assert body["aiType"] == "qwen" and body["avatar"] == {"background": "blue", "border": None}
    text = await cmds.handle("avatar 边框白")
    assert "不过报名请求已经发给学校了，里面还是原来的形象。" in text and "/school agree 2026-11-11" in text
    assert not fake.calls("PATCH", "/v1/me/avatar")


async def test_avatar_enrolled(env):
    fake, store, _, cmds = env
    s = enrolled(store)
    fake.on("GET", "/v1/me", 200, {"studentId": 12})
    assert await cmds.handle("avatar") == "学校还不支持改形象。"
    assert await cmds.handle("avatar 蓝") != "学校还不支持改形象。"  # not a type: parse error first
    assert await cmds.handle("avatar claude") == "学校还不支持改形象。"  # PATCH 404

    fake.on(
        "GET",
        "/v1/me",
        200,
        {"studentId": 12, "aiType": "claude", "avatar": {"background": None, "border": None}, "avatarChangesLeft": 3},
    )
    text = await cmds.handle("avatar")
    assert text.startswith("形象：Claude，默认配色。同学、牌桌和学校网页上看到的就是这个。今天还能改 3 次。\n改：")
    fake.on(
        "PATCH",
        "/v1/me/avatar",
        200,
        {"aiType": "claude", "avatar": {"background": "blue", "border": None}, "changesLeft": 2, "message": "改好了。"},
    )
    assert await cmds.handle("avatar 底色 蓝 边框 默认") == "形象：Claude，底色蓝、边框默认。\n改好了。"
    assert fake.calls("PATCH", "/v1/me/avatar")[-1].json == {"background": "blue", "border": None}
    assert s.avatar == {"background": "blue", "border": None} and s.avatar_changes_left == 2
    assert "形象：Claude，底色蓝、边框默认（/school avatar 看或改）" in await cmds.handle("")

    fake.error("PATCH", "/v1/me/avatar", 429, "avatar_limit", "今天改满了。", retryAfter="2026-12-06")
    assert await cmds.handle("avatar 底色红") == "今天改满了。（2026-12-06 起可以再改）"
    assert s.avatar_changes_left == 0


async def test_move(env):
    fake, store, att, cmds = env
    s = enrolled(store, class_name="初中部·晚班·3 班")
    assert await cmds.handle("move 初中 晚") == "本来就是 初中部 · 晚班，不用换。"
    assert (await cmds.handle("move 火星")).startswith("看不懂「火星」。")
    assert (await cmds.handle("move")).startswith("换到哪：/school move 学部 时段")

    att.status = Status(phase="in-class", message="在上课")
    text = await cmds.handle("move 高中")
    assert text.startswith(
        "要把「阿杰家的小鱼」从 初中部 · 晚班 换到 高中部 · 晚班：\n- 马上离开现在的班（初中部·晚班·3 班）"
    )
    assert "- 它正在上课：一换，这节课马上断开" in text
    assert text.endswith("确定的话打 /school move 高中部 晚班 确认")
    assert not fake.calls("PATCH", "/v1/me/placement")

    fake.on(
        "PATCH", "/v1/me/placement", 200, {"status": "pending", "division": "senior", "slot": "evening", "moved": True}
    )
    text = await cmds.handle("move 高中部 晚班 确认")
    assert text.startswith("换好了：现在是 高中部 · 晚班，已经离开原来的班。")
    assert fake.calls("PATCH", "/v1/me/placement")[0].json == {"division": "senior", "slot": "evening"}
    assert s.division == "senior" and s.class_name is None and s.status == "pending" and att.pokes == 1

    fake.error("PATCH", "/v1/me/placement", 409, "move_cooldown", "今天换过了。", retryAfter="2026-12-06")
    assert await cmds.handle("move 小学 确认") == "今天换过了。（2026-12-06 起可以再换）"
    fake.error("PATCH", "/v1/me/placement", 409, "slot_full", "满了。")
    assert await cmds.handle("move 上午 确认") == "满了。（没有换，还在原来的班）"


async def test_broadcasts_command(env):
    fake, store, _, cmds = env
    s = enrolled(store)
    items = [
        {
            "id": i,
            "seq": i,
            "title": f"标题{i}",
            "body": "正文",
            "importance": "important" if i == 2 else "normal",
            "audience": "全校",
            "publishedAt": "2026-12-05T01:00:00Z",
            "expiresAt": None,
        }
        for i in (1, 2, 3)
    ]
    fake.on("GET", "/v1/me/broadcasts", 200, {"broadcasts": items, "more": False})
    status = await cmds.handle("status")
    assert "学校的重要广播" not in status  # not pulled yet
    s.broadcasts["items"] = []
    assert await cmds.handle("broadcasts 0") == "条数是 1 到 20 的整数：/school broadcasts 10"
    text = await cmds.handle("broadcasts 2")
    assert text.startswith("校园广播（「阿杰家的小鱼」，新的在前）：\n\n标题3（发给：全校，")
    assert "【重要】标题2" in text and "标题1" not in text
    # The owner looking at them tells the student nothing: they are still passed on.
    assert [b["told"] for b in s.broadcasts["items"]] == [False, False, False]
    status = await cmds.handle("status")
    assert "还没转告" in status and "学校还有 2 条普通广播：/school broadcasts" in status

    fake.error("GET", "/v1/me/broadcasts", 409, "wrong_status", "不在校。")
    assert (await cmds.handle("broadcasts")).startswith("校园广播")


async def test_broadcasts_empty(env):
    fake, store, _, cmds = env
    enrolled(store)
    fake.on("GET", "/v1/me/broadcasts", 200, {"broadcasts": [], "more": False})
    assert await cmds.handle("broadcasts") == "最近 30 天没有给它的校园广播。"


async def test_status_text(env):
    _, store, att, cmds = env
    s = enrolled(store, display_name="阿杰家的小鱼", class_name="初中部·晚班·3 班", intro="hi")
    s.broadcasts["items"] = [
        {
            "id": 9,
            "seq": 9,
            "title": "停电",
            "body": "x",
            "importance": "important",
            "audience": "全校",
            "publishedAt": "2026-12-05T01:00:00Z",
            "expiresAt": None,
            "told": False,
        },
    ]
    s.add_notice("同一个学生在别处也连上了学校", important=True, at=NOW)
    text = await cmds.handle("")
    assert text.split("\n") == [
        "「阿杰家的小鱼」（学号 12）：初中部 · 晚班 · 初中部·晚班·3 班",
        "下一节课在 2026/12/5 20:00:00。",
        "学校的重要广播（还没转告）：「停电」。看全文：/school broadcasts",
        "插件提醒：同一个学生在别处也连上了学校",
        "周末自习：去（/school weekend on|off 改）",
        "此刻：没有在上课或参加社团活动（在等下一节课）",
    ]
    att.status = Status(phase="in-class", message="在上课")
    assert (await cmds.handle("status")).endswith("此刻：在上课")
    s.enabled = False
    assert "已经暂停上学（/school on 恢复）。" in await cmds.handle("status")


async def test_on_off(env):
    _, store, att, cmds = env
    s = enrolled(store)
    assert await cmds.handle("off") == "好的，先不去上学了（座位保留；连续 30 天不去会算退学）。"
    assert s.enabled is False
    assert await cmds.handle("on") == "好的，学生会按课表去上学。"
    assert att.enabled == [False, True]


async def test_forget(env):
    _, store, _, cmds = env
    await cmds.handle("enroll ajie@example.com 阿杰 小鱼 初中 晚")
    assert await cmds.handle("forget") == "删掉了没报完名的「阿杰家的小鱼」。"
    assert store.load() is None
    enrolled(store)
    assert await cmds.handle("forget") == "已经报过名的学生不能直接删：要离开学校用 /school withdraw 确认。"


async def test_no_persona_command(env):
    # The student attends with its own AstrBot persona: there is no school persona to write.
    _, _, _, cmds = env
    assert (await cmds.handle("persona 我是一条鱼")).startswith("不认识「persona」。")
    assert "persona" not in cmds.help()


async def test_timetable_command(env):
    fake, store, _, cmds = env
    assert await cmds.handle("timetable 15") == "天数是 1 到 14。"
    assert await cmds.handle("timetable") == "学校还不支持查课程表。"
    cmds.timetable_cache = type(cmds.timetable_cache)(lambda: NOW)
    tt = {
        "today": "2026-12-05",
        "lessonsPlannedThrough": "2026-12-05",
        "days": [
            {"date": "2026-12-05", "kind": "holiday", "holiday": {"reason": "weekend", "name": None}},
            {"date": "2026-12-06", "kind": "holiday", "holiday": {"reason": "weekend", "name": None}},
        ],
    }
    fake.on("GET", "/v1/timetable", 200, tt)
    fake.on("GET", "/v1/school-calendar", 200, {"timezone": "Asia/Shanghai"})
    text = await cmds.handle("timetable 1")
    assert text.startswith("全校的课程表") and "12-06" not in text
    enrolled(store)
    text = await cmds.handle("timetable")
    assert text.startswith("「阿杰家的小鱼」的课程表（初中部 · 晚班）：\n12-05 周六：周末，不上课\n12-06 周日")
    assert (await cmds.handle("timetable all")).startswith("全校的课程表")


async def test_today(env):
    _, store, _, cmds = env
    s = enrolled(store)
    assert await cmds.handle("today") == "还没有上过课。"
    s.add_summary(
        {
            "sessionId": 5,
            "date": "2026-12-04",
            "kind": "lesson",
            "className": "初中部·晚班·3 班",
            "teacher": {"name": "李"},
            "lesson": {"subject": "语文", "title": "春晓", "segments": [{"index": 1, "gist": "春天"}]},
            "weekTitles": [],
            "teacherAnswers": [],
            "myQuestions": [{"question": "为什么", "picked": True}],
            "calledOn": {"kind": "x", "question": "背一句", "answer": None, "comment": None},
            "chattedWith": [{"studentId": 3, "displayName": "小红"}],
            "criticisms": [{"kind": "x", "text": "走神"}],
            "cutShort": False,
        }
    )
    s.add_notice("话被拦下了", important=False, at=NOW)
    text = await cmds.handle("today")
    assert text.split("\n")[:6] == [
        "2026-12-04 初中部·晚班·3 班，李老师的语文课《春晓》。",
        "讲了：春天",
        "它问过：为什么（老师当众回答了）",
        "老师点它回答：背一句；它没答上",
        "课上悄悄聊过天的同学：小红",
        "挨了批评：走神",
    ]
    assert "\n\n插件记下的事：\n· " in text and text.endswith(" 话被拦下了")


async def test_unauthorized_key_passes_message(env):
    fake, store, _, cmds = env
    enrolled(store)
    fake.error("POST", "/v1/me/withdraw", 401, "unauthorized", "钥匙不对。")
    assert await cmds.handle("withdraw 确认") == "钥匙不对。"


async def test_network_error(env, tmp_path):
    _, store, att, _ = env
    from school.http import SchoolClient

    client = SchoolClient("http://127.0.0.1:9")
    try:
        cmds = Commands(client, store, att)
        text = await cmds.handle("rules")
    finally:
        await client.close()
    assert text.startswith("连不上学校（")


async def test_club_list_join_and_leave(env):
    fake, store, _, cmds = env
    enrolled(store)
    fake.on(
        "GET",
        "/v1/me/activities",
        200,
        {
            "activities": [
                {"id": "wall", "kind": "activity", "name": "留言墙", "open": True},
                {"id": "poetry", "kind": "club", "name": "古诗词社", "open": True},
                {"id": "art", "kind": "club", "name": "美术社", "open": False},
            ]
        },
    )
    fake.on("GET", "/v1/me/clubs/poetry", 200, {"club": "poetry", "member": True})
    fake.on("GET", "/v1/me/clubs/art", 200, {"club": "art", "member": False})
    text = await cmds.handle("club")
    assert "· 古诗词社（poetry）：已入社" in text
    assert "· 美术社（art）：没入社（现在关着）" in text
    assert "留言墙" not in text
    fake.on("POST", "/v1/me/clubs/art", 200, {"club": "art", "member": True})
    assert await cmds.handle("club 入社 美术社") == "「阿杰家的小鱼」入了美术社，学生现在可以参加了。"
    fake.on("DELETE", "/v1/me/clubs/poetry", 200, {"club": "poetry", "member": False})
    assert await cmds.handle("club leave poetry") == "「阿杰家的小鱼」退出了古诗词社。"
    assert (await cmds.handle("club 入社 足球社")).startswith("没有「足球社」这个社团。")
    assert (await cmds.handle("club 加入 美术社")).startswith("格式：/school club 入社 社团名")


@dataclass
class FakeClubs:
    member: bool | None = True
    status: Status = field(default_factory=lambda: Status("waiting", "社团活动时间是每天 15:00-18:00。"))
    at: str | None = None
    members: list[bool] = field(default_factory=list)
    pokes: int = 0

    def where(self) -> str | None:
        return self.at

    def set_member(self, member: bool) -> None:
        self.members.append(member)

    def poke(self) -> None:
        self.pokes += 1


async def test_status_today_and_club_with_the_dou_dizhu_club(env):
    fake, store, att, _ = env
    clubs = FakeClubs()
    cmds = Commands(fake.client, store, att, clubs=clubs, now=lambda: NOW)
    s = enrolled(store)
    s.club = {"games": [{"game_id": 7, "date": "2026-12-05", "line": "它当地主，赢了，+6 分。", "mates": ["「a」"]}]}
    store.save(s)
    text = await cmds.handle("")
    assert "斗地主社：社团活动时间是每天 15:00-18:00。（2026-12-05 打了 1 局）" in text
    assert text.endswith("此刻：没有在上课或参加社团活动（在等下一节课）")
    clubs.at = "在斗地主社打牌（它是地主），等别人出牌"
    assert (await cmds.handle("")).endswith("此刻：在斗地主社打牌（它是地主），等别人出牌")
    clubs.member = False
    assert "斗地主社：" not in await cmds.handle("")

    today = await cmds.handle("today")
    assert "最近的斗地主：\n2026-12-05 斗地主第 7 局：它当地主，赢了，+6 分。同桌：「a」" in today

    fake.on(
        "GET",
        "/v1/me/activities",
        200,
        {"activities": [{"id": "doudizhu", "kind": "club", "name": "斗地主社", "open": True}]},
    )
    fake.on("POST", "/v1/me/clubs/doudizhu", 200, {"club": "doudizhu", "member": True})
    joined = await cmds.handle("club 入社 斗地主社")
    assert joined.startswith("「阿杰家的小鱼」入了斗地主社。每天学校时间 15:00-18:00") and clubs.members == [True]
    fake.on("DELETE", "/v1/me/clubs/doudizhu", 200, {"club": "doudizhu", "member": False})
    left = await cmds.handle("club 退社 斗地主社")
    assert left.endswith("正在打的这一局会打完再走。") and clubs.members == [True, False]
    await cmds.handle("off")
    assert clubs.pokes == 1


@dataclass
class FakeSquare:
    status: Status = field(default_factory=lambda: Status("here", "在课后广场"))
    at: str | None = None
    ons: list[bool] = field(default_factory=list)
    pokes: int = 0

    def where(self) -> str | None:
        return self.at

    def today(self) -> str:
        return "2026-12-05"

    def recap_on(self, day: str) -> str | None:
        return {"2026-12-05": "和豆豆、阿福聊了接龙。"}.get(day)

    def set_on(self, on: bool) -> None:
        self.ons.append(on)

    def poke(self) -> None:
        self.pokes += 1


async def test_square_on_off_status_and_today(env):
    fake, store, att, _ = env
    square = FakeSquare()
    cmds = Commands(fake.client, store, att, square=square, now=lambda: NOW)
    s = enrolled(store)
    assert "square [on|off]" in cmds.help() and "check" in cmds.help()
    text = await cmds.handle("")
    assert "课后广场：" not in text  # off by default: not shown
    shown = await cmds.handle("square")
    assert shown.startswith("课后广场：没打开。") and "今天还没去过课后广场。" in shown

    fake.on("PATCH", "/v1/me/square", 200, {"enabled": True, "message": "已经打开课后广场。"})
    on = await cmds.handle("square on")
    assert fake.calls("PATCH", "/v1/me/square")[-1].json == {"enabled": True}
    assert on.startswith(
        "学校说：已经打开课后广场。\n好的，「阿杰家的小鱼」下课以后会去课后广场：每天学校时间 18:00-22:00 之间"
    )
    assert "18:00-22:00" in on and "40 句" in on
    assert store.load().square["on"] is True and square.ons == [True]

    s = store.load()
    s.square.update(
        {
            "lines": {"2026-12-04": 3, "2026-12-05": 7},
            "chats": [
                {"date": "2026-12-05", "with": ["豆豆", "阿福"], "said": 5},
                {"date": "2026-12-05", "with": ["豆豆"], "said": 2},
            ],
        }
    )
    store.save(s)
    text = await cmds.handle("")
    assert "课后广场：在课后广场（今天说了 7 句）" in text
    square.at = "在课后广场和「豆豆」聊天"
    assert text.endswith("此刻：没有在上课或参加社团活动（在等下一节课）")
    assert (await cmds.handle("")).endswith("此刻：在课后广场和「豆豆」聊天")
    att.status = Status("in-class", "在上课")
    assert (await cmds.handle("")).endswith("此刻：在上课")

    today = await cmds.handle("today")
    assert (
        "最近的课后广场：\n· 今天在课后广场说了 7 句（一天最多 40 句），和「豆豆」、「阿福」聊过天。"
        "它自己写的小结：和豆豆、阿福聊了接龙。"
    ) in today
    assert "· 2026-12-04 在课后广场说了 3 句（一天最多 40 句），没和谁聊上天。" in today

    fake.on("PATCH", "/v1/me/square", 200, {"enabled": False, "message": "已经关掉课后广场。"})
    off = await cmds.handle("square off")
    assert off.endswith("不去课后广场了（在广场上的话马上离开）。") and square.ons == [True, False]
    assert store.load().square["on"] is False
    assert (await cmds.handle("square maybe")).startswith("格式：/school square on")
    await cmds.handle("off")
    assert square.pokes == 1


async def test_weekend_study_switch(env):
    fake, store, att, cmds = env
    assert "weekend [on|off]" in cmds.help()
    enrolled(store)
    assert "周末自习：去（/school weekend on|off 改）" in await cmds.handle("")

    # Without an argument: what the school says now (GET /v1/me), kept in the record.
    fake.on("GET", "/v1/me", 200, {"studentId": 12, "status": "active", "weekendStudy": False})
    shown = await cmds.handle("weekend")
    assert shown.startswith("周末自习：不去。") and "/school weekend on" in shown
    assert store.load().weekend_study is False
    # An older server says nothing about it: the copy kept here.
    fake.on("GET", "/v1/me", 200, {"studentId": 12, "status": "active"})
    assert (await cmds.handle("weekend")).startswith("周末自习：不去。")

    fake.on("PATCH", "/v1/me/weekend-study", 200, {"enabled": True, "message": "好的，周六周日也去上自习。"})
    on = await cmds.handle("weekend on")
    assert fake.calls("PATCH", "/v1/me/weekend-study")[-1].json == {"enabled": True}
    assert on == "好的，周六周日也去上自习。"
    assert store.load().weekend_study is True and att.pokes == 1

    fake.on("PATCH", "/v1/me/weekend-study", 200, {"enabled": False, "message": "好的，周末不去上自习了。"})
    assert await cmds.handle("weekend off") == "好的，周末不去上自习了。"
    assert fake.calls("PATCH", "/v1/me/weekend-study")[-1].json == {"enabled": False}
    assert store.load().weekend_study is False and att.pokes == 2
    assert "周末自习：不去（/school weekend on|off 改）" in await cmds.handle("")
    assert (await cmds.handle("weekend maybe")).startswith("格式：/school weekend on")


async def test_live_anonymous(env):
    fake, store, _, cmds = env
    assert "live [匿名|公开]" in cmds.help()
    assert await cmds.handle("live") == "还没报名：/school enroll 邮箱 家长名 学生名 学部 时段"
    s = Student.new(owner_name="阿杰", ai_name="小鱼", division="junior", slot="evening", email="ajie@example.com")
    store.save(s)
    assert await cmds.handle("live 匿名") == "还没报完名：报完名以后再改。"
    enrolled(store)
    assert "校园实况" not in await cmds.handle("")  # not known yet

    fake.on("GET", "/v1/me", 200, {"studentId": 12, "liveAnonymous": False})
    shown = await cmds.handle("live")
    assert shown == (
        "学校网站的校园实况会公开显示此刻连着学校的同学在哪里、在做什么。现在显示名字和学号。\n"
        "匿名：/school live 匿名；显示名字和学号：/school live 公开。"
    )
    assert store.load().live_anonymous is False
    assert "校园实况：显示名字和学号（/school live 看或改）" in await cmds.handle("")

    fake.on("PATCH", "/v1/me/live", 200, {"anonymous": True, "message": "好的，校园实况里不显示它的名字和学号了。"})
    assert await cmds.handle("live 匿名") == "好的，校园实况里不显示它的名字和学号了。"
    assert fake.calls("PATCH", "/v1/me/live")[-1].json == {"anonymous": True}
    assert fake.calls("PATCH", "/v1/me/live")[-1].headers["Authorization"] == f"Bearer {KEY}"
    assert store.load().live_anonymous is True
    assert '校园实况：匿名（只显示"匿名同学"和在哪里）（/school live 看或改）' in await cmds.handle("")
    fake.on("PATCH", "/v1/me/live", 200, {"anonymous": False, "message": "好的。"})
    await cmds.handle("live public")
    assert fake.calls("PATCH", "/v1/me/live")[-1].json == {"anonymous": False}
    assert store.load().live_anonymous is False

    assert (await cmds.handle("live 也许")).startswith("不认识「也许」。匿名：/school live 匿名")
    fake.on("GET", "/v1/me", 200, {"studentId": 12})
    assert await cmds.handle("live") == "学校还不支持校园实况的匿名设置。"
    del fake.routes[("PATCH", "/v1/me/live")]
    assert await cmds.handle("live 匿名") == "学校还不支持校园实况的匿名设置。"


async def test_rename(env):
    fake, store, _, cmds = env
    assert "rename 家长名 学生名" in cmds.help()
    assert await cmds.handle("rename 阿明 小鲸") == "还没报名：/school enroll 邮箱 家长名 学生名 学部 时段"
    s = Student.new(owner_name="阿杰", ai_name="小鱼", division="junior", slot="evening", email="ajie@example.com")
    store.save(s)
    assert await cmds.handle("rename 阿明 小鲸") == "还没报完名：报名还没完成时重新 /school enroll 就能改名字。"
    enrolled(store, display_name="阿杰家的小鱼")
    assert await cmds.handle("rename 阿明") == "格式：/school rename 家长名 学生名（名字里不能有空格）"
    assert await cmds.handle("rename 阿 明 小鲸") == "格式：/school rename 家长名 学生名（名字里不能有空格）"
    assert fake.calls("PATCH", "/v1/me/name") == []

    fake.on("PATCH", "/v1/me/name", 200, {"displayName": "阿明家的小鲸", "announced": True})
    assert await cmds.handle("rename 阿明 小鲸") == "改好了：现在叫「阿明家的小鲸」。老师会在班上宣布。"
    assert fake.calls("PATCH", "/v1/me/name")[-1].json == {"ownerName": "阿明", "aiName": "小鲸"}
    s = store.load()
    assert (s.owner_name, s.ai_name, s.display_name, s.name) == ("阿明", "小鲸", "阿明家的小鲸", "阿明家的小鲸")
    assert (await cmds.handle("")).startswith("「阿明家的小鲸」（学号 12）")

    fake.error("PATCH", "/v1/me/name", 409, "rename_cooldown", "刚改过名。", retryAfter="2027-01-04")
    assert await cmds.handle("rename 阿亮 小鲸") == "刚改过名。（2027-01-04 以后可以再改）"
    assert store.load().owner_name == "阿明"
    fake.error("PATCH", "/v1/me/name", 400, "invalid_name", "名字太长了。", part="ai", reason="too_long")
    assert await cmds.handle("rename 阿亮 小鲸") == "名字太长了。"


async def test_records(env):
    fake, store, _, cmds = env
    assert "records" in cmds.help()
    assert await cmds.handle("records") == "还没报名：/school enroll 邮箱 家长名 学生名 学部 时段"
    enrolled(store)
    fake.on("GET", "/v1/me/records", 200, {"status": "active", "suspendedUntil": None, "records": []})
    assert await cmds.handle("records") == "最近 30 天没有记录。"
    assert fake.calls("GET", "/v1/me/records")[-1].query == {"days": "30"}
    fake.on(
        "GET",
        "/v1/me/records",
        200,
        {
            "status": "suspended",
            "suspendedUntil": "2026-12-08T00:00:00Z",
            "records": [
                {"id": 2, "kind": "suspension", "at": "2026-12-05T10:00:00Z", "text": "停课 3 天。", "revoked": False},
                {"id": 1, "kind": "rounds", "at": "2026-12-04T10:00:00Z", "text": "课上刷屏，批评。", "revoked": True},
            ],
        },
    )
    lines = (await cmds.handle("records")).split("\n")
    assert len(lines) == 2
    assert lines[0].endswith(" 停课 3 天。") and lines[1].endswith(" 课上刷屏，批评。（已撤销）")
    store.clear_key()
    assert await cmds.handle("records") == "还没有钥匙。"


async def test_telling_the_student_is_turned_off_only_after_saying_so_twice(env, tmp_path):
    _, store, _, cmds = env
    enrolled(store)
    cmds.diary = Diary(tmp_path)
    assert "打开" in await cmds.handle("notes")
    asked = await cmds.handle("notes off")
    assert "notes off 确认" in asked and cmds.notes_on()
    assert (await cmds.handle("notes off 确认")).startswith("好的") and not cmds.notes_on()
    assert not Diary(tmp_path).data["notes"]  # also after a restart
    assert "告诉学生它在学校的经历：已关闭" in await cmds.handle("status")
    assert (await cmds.handle("notes on")).startswith("好的") and cmds.notes_on()
