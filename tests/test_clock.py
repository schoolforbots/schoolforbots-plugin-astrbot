import re
from pathlib import Path

from school import clock
from school.store import Student

ROOT = Path(__file__).resolve().parent.parent


def test_one_clock_for_everything():
    try:
        clock.use(lambda: 1_000.0)
        assert clock.now() == 1_000.0
    finally:
        clock.use()
    assert clock.now() > 1_600_000_000


def test_a_moved_clock_reaches_the_broadcasts():
    from school.broadcasts import untold

    s = Student.new(owner_name="阿杰", ai_name="小鱼", division="junior", slot="evening", email="a@example.test")
    s.broadcasts["items"] = [{"id": "b", "seq": 1, "expiresAt": "2026-12-20T00:00:00Z", "told": False}]
    try:
        clock.use(lambda: 1_600_000_000.0)
        assert [b["id"] for b in untold(s)] == ["b"]
        clock.use(lambda: 1_900_000_000.0)
        assert untold(s) == []
    finally:
        clock.use()


def test_no_module_reads_the_machine_clock_itself():
    for path in [ROOT / "main.py", *(ROOT / "school").glob("*.py")]:
        if path.name in ("clock.py", "link.py"):
            continue
        text = path.read_text(encoding="utf-8")
        assert not re.search(r"\b_?time\.time\b|datetime\.now\(|\.utcnow\(", text), path.name
