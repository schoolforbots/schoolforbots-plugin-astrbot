from school.commands import CLASSMATE_ANSWERS, MY_ANSWER_MAX_CHARS, render_summary

ME = 242


def person(sid: int, name: str) -> dict:
    return {"studentId": sid, "displayName": name}


def answer(i: int, askers: list[tuple[int, str, str]] | None) -> dict:
    """The i-th answered group; askers are (studentId, name, question), earliest first."""
    first = askers[0] if askers else (100 + i, f"同学{i}", f"问题{i}")
    a = {
        "segment": i,
        "askedBy": person(first[0], first[1]),
        "question": first[2],
        "answer": f"回答{i}",
    }
    if askers is not None:
        a["askers"] = [{**person(sid, name), "question": q} for sid, name, q in askers]
    return a


def summary(answers: list[dict], my_questions: list[dict]) -> dict:
    return {
        "date": "2026-12-09",
        "className": "小学部晚班 6 班",
        "teacher": {"name": "王"},
        "kind": "lesson",
        "lesson": {"subject": "语文", "title": "春晓", "segments": []},
        "teacherAnswers": answers,
        "myQuestions": my_questions,
        "calledOn": None,
        "chattedWith": [],
        "criticisms": [],
    }


def twelve_with_mine_at_eighth(second_in_group: bool = True) -> dict:
    answers = [answer(i, [(100 + i, f"同学{i}", f"问题{i}")]) for i in range(1, 13)]
    mine = [(146, "同学甲", "早一点的问题"), (ME, "我", "我的问题")] if second_in_group else [(ME, "我", "我的问题")]
    answers[7] = answer(8, mine)
    return summary(answers, [{"question": "我的问题", "picked": True}])


def test_own_answer_written_wherever_it_is():
    text = render_summary(twelve_with_mine_at_eighth(), me=ME, for_student=True)
    assert "它问：我的问题——老师当众答了：回答8" in text
    # no longer listed again as just "answered"
    assert "它问过" not in text


def test_classmates_only_named_and_capped():
    text = render_summary(twelve_with_mine_at_eighth(), me=ME, for_student=True)
    assert text.count("问了老师一个问题") == CLASSMATE_ANSWERS
    # classmates' own words are not passed to the student
    for i in range(1, 13):
        assert f"问题{i}" not in text
    assert "早一点的问题" not in text


def test_long_answer_clipped():
    s = twelve_with_mine_at_eighth()
    s["teacherAnswers"][7]["answer"] = "长" * (MY_ANSWER_MAX_CHARS + 50)
    text = render_summary(s, me=ME, for_student=True)
    assert "长" * MY_ANSWER_MAX_CHARS + "……" in text
    assert "长" * (MY_ANSWER_MAX_CHARS + 1) not in text


def test_unanswered_question_still_listed():
    s = twelve_with_mine_at_eighth()
    s["myQuestions"].append({"question": "没被答的", "picked": False})
    text = render_summary(s, me=ME, for_student=True)
    assert "它问过：没被答的" in text
    assert "我的问题（老师当众回答了）" not in text


def test_older_school_without_askers_matches_by_text():
    answers = [answer(i, None) for i in range(1, 6)]
    answers[4]["question"] = "我的问题"
    s = summary(answers, [{"question": "我的问题", "picked": True}])
    text = render_summary(s, me=ME, for_student=True)
    assert "它问：我的问题——老师当众答了：回答5" in text


def test_owner_version_unchanged():
    text = render_summary(twelve_with_mine_at_eighth())
    assert "「同学1」问：问题1——老师答：回答1" in text
    assert "回答8" not in text
    assert "它问过：我的问题（老师当众回答了）" in text


def test_a_classmate_chatted_with_twice_is_listed_once():
    mates = [person(3, "小红"), person(4, "小红")]  # two of the same name are two
    text = render_summary({**summary([], []), "chattedWith": [*mates, mates[0]]})
    assert text.endswith("课上悄悄聊过天的同学：小红、小红")


def test_two_classmates_of_the_same_name_each_have_their_number():
    s = summary([answer(1, None)], [])
    s["teacherAnswers"][0]["askedBy"] = person(42, "小鱼")
    s["chattedWith"] = [person(42, "小鱼"), person(77, "小鱼"), {"displayName": "小鱼"}]
    text = render_summary(s, me=ME, for_student=True)
    assert "「小鱼 #0042」问了老师一个问题" in text
    assert "课上悄悄聊过天的同学：小鱼 #0042、小鱼 #0077、小鱼" in text  # no number given: only the name
    # The owner reads the school's words as they are.
    assert "课上悄悄聊过天的同学：小鱼、小鱼、小鱼" in render_summary(s)
