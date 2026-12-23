from school.checks import FOUND, MISSING, UNKNOWN, Checks, memory_result, persona_result
from school.diary import Diary


def test_results():
    assert persona_result("你是小鱼", "前面\n你是小鱼\n后面") == FOUND
    assert persona_result("你是小鱼", "别的") == MISSING and persona_result(None, "别的") == UNKNOWN
    assert memory_result("a", "a<RAG-Faiss-Memory>记得</RAG-Faiss-Memory>") == FOUND
    assert memory_result("a", "a<sfb-memory>记得</sfb-memory>") == FOUND
    # Marks that stood in the history already say nothing about this turn.
    assert memory_result("<sfb-memory>", "<sfb-memory>") == MISSING
    assert memory_result("a", "a 还有别的") == UNKNOWN and memory_result("a", "a", ["recall_memory"]) == UNKNOWN


def test_one_notice_for_an_activity_and_once_until_found_again(tmp_path):
    alerts = []
    c = Checks(Diary(tmp_path), alerts.append)
    c.seen("class", MISSING, MISSING)
    c.seen("class", FOUND, MISSING)  # the persona is judged on the first step
    assert alerts == []
    c.over("class")
    assert len(alerts) == 1 and "上课" in alerts[0] and "人格没有核对到" in alerts[0] and "记忆没有核对到" in alerts[0]
    assert "判断错" in alerts[0] and "/school check" in alerts[0] and "不是本人" not in alerts[0]
    # Another activity and a restart: the same reasons are not told again.
    c = Checks(Diary(tmp_path), alerts.append)
    c.seen("club", MISSING, UNKNOWN)
    c.over("club")
    assert len(alerts) == 1
    # Found again, then missing again: once more. One step with the memory is enough for a visit.
    c.seen("square", FOUND, MISSING)
    c.seen("square", FOUND, FOUND)
    c.over("square")
    c.seen("class", FOUND, UNKNOWN)
    c.over("class")
    assert len(alerts) == 2 and "记忆查不出" in alerts[1] and "人格" not in alerts[1].split("。")[0]


def test_the_private_chat_is_only_shown(tmp_path):
    alerts = []
    c = Checks(Diary(tmp_path), alerts.append)
    c.seen("main", MISSING, MISSING)
    c.over("main")
    assert alerts == [] and c.lines() == ["和你的私聊：人格没有核对到，记忆没有核对到"]
