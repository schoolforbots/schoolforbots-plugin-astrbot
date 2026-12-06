from school.selfcheck import Captured, missing_from_school, paragraphs, persona_present, report

PERSONA = "你是鲸鲸，一头说话慢吞吞的小鲸鱼。"
BASE = "You are a helpful assistant.\n\n<persona_instructions>\n" + PERSONA + "\n</persona_instructions>\n"
MEMORY = "【记忆】家长昨天说了要早点睡。"
T = 1_765_000_000.0


def cap(kind, system, pid="jingjing", prompt=PERSONA, at=T):
    return Captured(kind, at, system, pid, prompt)


def test_persona_present():
    assert persona_present(cap("课上", BASE)) is True
    assert persona_present(cap("课上", "You are a helpful assistant.")) is False
    assert persona_present(cap("课上", BASE, pid=None, prompt=None)) is None


def test_paragraphs_and_missing_pieces():
    private = BASE + "\n\n" + MEMORY
    assert PERSONA in paragraphs(private) and MEMORY in paragraphs(private)
    assert missing_from_school(private, BASE + "\n\n" + MEMORY) == []
    assert missing_from_school(private, BASE) == [MEMORY]


def test_report_all_good():
    probe = cap("核对", BASE + "\n\n" + MEMORY)
    latest = {"课上": cap("课上", BASE), "在课后广场": cap("在课后广场", BASE), "核对": probe}
    text = report(probe, latest, cap("私聊", BASE + "\n\n" + MEMORY), "/data/prompts")
    assert "本人人格「jingjing」：在" in text
    assert "上学人设：没有" in text and "不在系统提示词里" in text
    assert "学校会话里都有" in text
    assert "· 课上（" in text and "· 在课后广场（" in text and "· 核对（" not in text
    assert PERSONA in text and "/data/prompts" in text


def test_report_flags_what_is_wrong():
    probe = cap("核对", "You are a helpful assistant.\n\n【机器人网校 · 学校的人设】")
    text = report(probe, {}, cap("私聊", BASE + "\n\n" + MEMORY), "/p")
    assert "本人人格「jingjing」：不在！" in text
    assert "混进了系统提示词！" in text
    assert "私聊系统提示词里有、学校会话里没有的 2 段" in text and MEMORY in text and PERSONA in text
    assert "还没有记下上课" in text


def test_report_without_probe_or_private_chat():
    text = report(None, {}, None, "/p")
    assert "没有截到系统提示词" in text and "学校会话实际的系统提示词" not in text
    probe = cap("核对", BASE, pid="default", prompt=None)
    text = report(probe, {}, None, "/p")
    assert "没有带提示词的人格" in text and "还没记下你私聊时的系统提示词" in text


def test_long_prompt_is_cut_with_where_to_read_it():
    probe = cap("核对", BASE + "x" * 5000)
    text = report(probe, {}, None, "/data/prompts")
    assert "全文见 /data/prompts" in text
