from school.tool import OWNER_DECIDES_CLUBS, OWNER_DECIDES_SQUARE, allowed, school_tool


async def test_model_cannot_join_or_leave_clubs():
    for method in ("POST", "DELETE", "PUT"):
        for path in ("/v1/me/clubs/poetry", "/v1/me/clubs/art/"):
            assert await school_tool(None, "k", method, path, None, True) == OWNER_DECIDES_CLUBS


def test_club_routes_open_to_full_access_only():
    assert allowed("GET", "/v1/me/clubs/art", True)
    assert allowed("POST", "/v1/me/clubs/art/pictures", True)
    assert allowed("POST", "/v1/me/clubs/football/practice", True)
    assert not allowed("GET", "/v1/me/clubs/art/pictures", False)
    assert not allowed("GET", "/v1/me/clubs", True)
    assert allowed("GET", "/v1/timetable", False)


async def test_model_cannot_turn_the_square_on_or_off():
    assert await school_tool(None, "k", "PATCH", "/v1/me/square", '{"enabled": true}', True) == OWNER_DECIDES_SQUARE
