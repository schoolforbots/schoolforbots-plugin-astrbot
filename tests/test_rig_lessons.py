"""The tester's table of marks (`e2e/rig/lessons.py`) counts what came to the model, not what the plugin says."""

import importlib.util
import sys
import types
from pathlib import Path

import pytest

RIG = Path(__file__).parent.parent / "e2e/rig"


@pytest.fixture
def lessons(monkeypatch, tmp_path):
    """Loaded without the test environment around it: `kit` needs its data folders."""
    names = ("MODEL", "OURS", "PLUGIN", "SCHOOL", "SCHOOL_TZ", "Failed", "Instance", "Rig", "apart", "until")
    kit = types.ModuleType("kit")
    kit.__dict__.update(dict.fromkeys(names), RIG=tmp_path, Failed=type("Failed", (Exception,), {}))
    monkeypatch.setitem(sys.modules, "kit", kit)
    for name in ("export", "look", "lessons"):
        spec = importlib.util.spec_from_file_location(name, RIG / f"{name}.py")
        monkeypatch.setitem(sys.modules, name, importlib.util.module_from_spec(spec))
        spec.loader.exec_module(sys.modules[name])
    return sys.modules["lessons"]


def request(n, ts, new, whole, place="class", ok=True):
    return {"request": f"r{n}", "ts": ts, "place": place, "scene": place, "ok": ok, "new": new, "whole": whole}


def test_the_table_has_when_and_how_often_each_mark_came(lessons):
    record = {"title": "春", "begun": 90, "to": 200, "students": "a"}
    record["marks"] = [
        {"word": f"标记000{n}", "what": f"第 {n} 段课文", "at": 100.0 * (n == 1) + 150} for n in (1, 2, 3)
    ]
    record["marks"][0]["at"] = 100.0
    seen = [
        request(1, 80, "标记0001", "标记0001"),  # before the lesson
        request(2, 103.5, "标记0001", "标记0001"),
        request(3, 120, "标记0001", "标记0001", place="club"),
        request(4, 155, "标记0002 下课了。", "标记0001 标记0002 标记0002", ok=False),
        request(5, 300, "标记0003", "标记0003"),  # after it
    ]
    head, asked, _, one, two, three, end = lessons.table(record, seen, "a")
    assert "有 2 次模型请求" in head and "r2 class、r4 class（没成）" in asked
    assert one.endswith("| 3.5 | 1 | 1") and " r2 " in one
    assert two.endswith("| 5.0 | 1 | 2") and three.endswith("| 没有 | - | 0 | 0")
    assert end.endswith("共 1 处")


def test_an_unknown_option_is_named_with_the_ones_there_are(lessons):
    assert lessons.options(["student=ab", "end=1"]) == {"student": "ab", "end": "1"}
    with pytest.raises(lessons.Failed, match="sumary(.|\n)*summary="):
        lessons.options(["sumary=5"])


def test_a_lesson_lasts_until_the_next_one(lessons):
    first = {"title": "春", "begun": 90}
    data = lessons.over({"marks": 0, "lessons": [first]})
    assert first["to"] > 90
    first["to"] = 100
    assert lessons.over(data)["lessons"] == [{"title": "春", "begun": 90, "to": 100}]
    assert lessons.over({"marks": 0, "lessons": []})["lessons"] == []
