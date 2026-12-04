import pytest
from fake_school import FakeSchool

from school.errors import SchoolError
from school.http import SchoolClient
from school.version import PLUGIN, USER_AGENT, VERSION


@pytest.fixture
async def fake():
    f = FakeSchool()
    await f.start()
    yield f
    await f.stop()


def test_version_and_identity():
    assert VERSION
    assert PLUGIN == {"type": "astrbot", "version": VERSION}
    assert USER_AGENT == f"schoolforbots-plugin-astrbot/{VERSION}"


def test_base_and_ws_url():
    assert SchoolClient("https://api.example.org/").base == "https://api.example.org"
    assert SchoolClient("https://api.example.org/").ws_url("/v1/class") == "wss://api.example.org/v1/class"
    assert SchoolClient("http://localhost:28080").ws_url("/v1/class") == "ws://localhost:28080/v1/class"


async def test_get_with_key_and_query(fake):
    fake.on("GET", "/v1/me/broadcasts", 200, {"broadcasts": [], "more": False})
    r = await fake.client.request("GET", "/v1/me/broadcasts", key="k-1", query={"after": 0, "limit": 20})
    assert r == {"broadcasts": [], "more": False}
    seen = fake.seen[0]
    assert seen.query == {"after": "0", "limit": "20"}
    assert seen.headers["Authorization"] == "Bearer k-1"
    assert seen.headers["User-Agent"] == USER_AGENT
    assert "Content-Type" not in seen.headers


async def test_post_without_body_has_no_content_type(fake):
    fake.on("POST", "/v1/me/withdraw", 200, {"status": "dropped"})
    await fake.client.request("POST", "/v1/me/withdraw", key="k")
    seen = fake.seen[0]
    assert "Content-Type" not in seen.headers
    assert seen.raw == b""


async def test_post_with_body_is_json(fake):
    fake.on("POST", "/v1/me/re-enroll", 200, {"status": "pending"})
    await fake.client.request("POST", "/v1/me/re-enroll", key="k", body={"schoolRulesVersion": "2026-11-11"})
    seen = fake.seen[0]
    assert seen.headers["Content-Type"] == "application/json"
    assert seen.json == {"schoolRulesVersion": "2026-11-11"}


async def test_empty_success_body_is_none(fake):
    fake.on("POST", "/x", 204)
    assert await fake.client.request("POST", "/x") is None


async def test_school_error_with_extra(fake):
    fake.error("POST", "/v1/registrations", 409, "school_rules_outdated", "校规更新了", currentVersion="2026-12-01")
    with pytest.raises(SchoolError) as ei:
        await fake.client.request("POST", "/v1/registrations", body={})
    e = ei.value
    assert (e.code, e.status, e.message) == ("school_rules_outdated", 409, "校规更新了")
    assert e.extra == {"currentVersion": "2026-12-01"}
    assert not e.transient


async def test_unknown_error_bodies(fake):
    fake.on("GET", "/a", 502, "<html>bad gateway</html>")
    fake.on("GET", "/b", 418, {"oops": True})
    with pytest.raises(SchoolError) as a:
        await fake.client.request("GET", "/a")
    assert (a.value.code, a.value.status, a.value.message) == ("internal_error", 502, "学校回答了 HTTP 502")
    assert a.value.transient
    with pytest.raises(SchoolError) as b:
        await fake.client.request("GET", "/b")
    assert (b.value.code, b.value.message) == ("unknown", "学校回答了 HTTP 418")


async def test_rate_limited_is_transient(fake):
    fake.error("GET", "/v1/me", 429, "rate_limited", "太快了")
    with pytest.raises(SchoolError) as ei:
        await fake.client.request("GET", "/v1/me", key="k")
    assert ei.value.transient


async def test_network_error_never_carries_the_key():
    client = SchoolClient("http://127.0.0.1:9")
    try:
        with pytest.raises(SchoolError) as ei:
            await client.request("GET", "/v1/me", key="secret-key-123", timeout=5)
    finally:
        await client.close()
    e = ei.value
    assert e.code == "network" and e.status == 0 and e.transient
    assert e.message.startswith("连不上学校（")
    assert "secret-key-123" not in repr(e) and "secret-key-123" not in str(e)
    assert e.__cause__ is None and e.__suppress_context__


async def test_status_file(fake):
    fake.on("GET", "/status.json", 200, {"status": "maintenance", "message": "升级", "since": "x", "updatedAt": "y"})
    fake.on("GET", "/bad.json", 200, {"nope": 1})
    fake.on("GET", "/gone.json", 500, {"status": "ok"})
    base = fake.client.base
    assert (await fake.client.status_file(base + "/status.json"))["status"] == "maintenance"
    assert await fake.client.status_file(base + "/bad.json") is None
    assert await fake.client.status_file(base + "/gone.json") is None
    assert await fake.client.status_file("http://127.0.0.1:9/status.json") is None
