import json

from school.store import MAX_NOTICES, MAX_SUMMARIES, MISSING, Store, Student


def make() -> Student:
    return Student.new(owner_name="阿杰", ai_name="小鱼", division="junior", slot="evening", email="aj@example.com")


def test_missing_is_falsy_and_not_none():
    assert not MISSING
    assert MISSING is not None
    assert repr(MISSING) == "MISSING"


def test_round_trip_keeps_missing_apart_from_null(tmp_path):
    store = Store(tmp_path)
    assert store.load() is None
    s = make()
    s.intro = None
    s.student_id = 12
    store.save(s)
    data = json.loads((tmp_path / "state.json").read_text(encoding="utf-8"))
    assert data["intro"] is None
    assert "ai_type" not in data and "intro_attempts_left" not in data

    again = Store(tmp_path).load()
    assert again.intro is None
    assert again.ai_type is MISSING
    assert again.student_id == 12
    assert again.ai_id == s.ai_id
    assert again.broadcasts == {"last_seq": None, "items": []}


def test_load_returns_the_same_object(tmp_path):
    store = Store(tmp_path)
    s = make()
    store.save(s)
    assert store.load() is s


def test_old_or_partial_file_is_filled_in(tmp_path):
    (tmp_path / "state.json").write_text(
        json.dumps(
            {
                "ai_id": "x",
                "owner_name": "a",
                "ai_name": "b",
                "division": "primary",
                "slot": "morning",
                "email": "a@b.cc",
                "unknown_field": 1,
                "persona": "old",
                "broadcasts": None,
            }
        ),
        encoding="utf-8",
    )
    s = Store(tmp_path).load()
    assert s.broadcasts == {"last_seq": None, "items": []}
    assert s.enabled is True and s.notices == []


def test_unreadable_file_is_moved_aside(tmp_path):
    (tmp_path / "state.json").write_text("{not json", encoding="utf-8")
    assert Store(tmp_path).load() is None
    assert (tmp_path / "state.json.bad").exists()


def test_key_is_kept_separately(tmp_path):
    store = Store(tmp_path)
    assert store.get_key() is None
    store.set_key("sk-123")
    assert store.get_key() == "sk-123"
    assert not (tmp_path / "state.json").exists()
    store.clear_key()
    assert store.get_key() is None
    store.clear_key()


def test_no_temp_files_left(tmp_path):
    store = Store(tmp_path)
    store.save(make())
    store.set_key("k")
    assert sorted(p.name for p in tmp_path.iterdir()) == ["key.json", "state.json"]


def test_nothing_written_after_close(tmp_path):
    store = Store(tmp_path)
    s = make()
    store.save(s)
    store.close()
    s.ai_name = "changed"
    store.save(s)
    assert "changed" not in (tmp_path / "state.json").read_text(encoding="utf-8")
    store.delete()
    assert (tmp_path / "state.json").exists()
    try:
        store.set_key("k")
    except OSError:
        pass
    else:
        raise AssertionError("set_key after close should fail")
    assert not (tmp_path / "key.json").exists()


def test_delete(tmp_path):
    store = Store(tmp_path)
    store.save(make())
    store.delete()
    assert store.load() is None
    assert Store(tmp_path).load() is None


def test_rescue_key(tmp_path):
    store = Store(tmp_path)
    where = store.rescue_key("sk-9")
    assert where == tmp_path / "key-rescue.txt"
    assert where.read_text().strip() == "sk-9"


def test_notices_and_summaries():
    s = make()
    for i in range(MAX_NOTICES + 3):
        s.add_notice(f"n{i}", important=i % 2 == 0, at=float(i))
    assert len(s.notices) == MAX_NOTICES
    assert s.notices[0]["text"] == f"n{MAX_NOTICES + 2}"
    for i in range(MAX_SUMMARIES + 2):
        assert s.add_summary({"sessionId": i})
    assert not s.add_summary({"sessionId": MAX_SUMMARIES + 1})
    assert len(s.summaries) == MAX_SUMMARIES
    assert [x["sessionId"] for x in s.summaries[:2]] == [MAX_SUMMARIES + 1, MAX_SUMMARIES]


def test_display_name_fallback():
    s = make()
    assert s.name == "阿杰家的小鱼"
    s.display_name = "阿杰家的小鱼2"
    assert s.name == "阿杰家的小鱼2"
