"""A fake school for the tests: an aiohttp server that records requests and answers what a test set up."""

from __future__ import annotations

import json
from collections.abc import Callable
from dataclasses import dataclass, field
from typing import Any

from aiohttp import web
from aiohttp.test_utils import TestServer

from school.http import SchoolClient


@dataclass
class Seen:
    method: str
    path: str
    query: dict[str, str]
    headers: dict[str, str]
    raw: bytes

    @property
    def json(self) -> Any:
        return json.loads(self.raw) if self.raw else None


Answer = tuple[int, Any] | Callable[["Seen"], tuple[int, Any]]


@dataclass
class FakeSchool:
    routes: dict[tuple[str, str], Answer] = field(default_factory=dict)
    seen: list[Seen] = field(default_factory=list)
    server: TestServer | None = None
    client: SchoolClient | None = None

    def on(self, method: str, path: str, status: int | Answer, body: Any = None) -> None:
        self.routes[(method, path)] = status if callable(status) else (status, body)

    def error(self, method: str, path: str, status: int, code: str, message: str, **extra: Any) -> None:
        self.on(method, path, status, {"error": {"code": code, "message": message, **extra}})

    def calls(self, method: str, path: str) -> list[Seen]:
        return [s for s in self.seen if s.method == method and s.path == path]

    async def _handle(self, request: web.Request) -> web.StreamResponse:
        seen = Seen(request.method, request.path, dict(request.query), dict(request.headers), await request.read())
        self.seen.append(seen)
        answer = self.routes.get((request.method, request.path))
        if answer is None:
            return web.json_response({"error": {"code": "not_found", "message": "没有这个接口"}}, status=404)
        status, body = answer(seen) if callable(answer) else answer
        if body is None:
            return web.Response(status=status)
        if isinstance(body, str):
            return web.Response(status=status, text=body)
        return web.json_response(body, status=status)

    async def start(self) -> SchoolClient:
        app = web.Application()
        app.router.add_route("*", "/{tail:.*}", self._handle)
        self.server = TestServer(app)
        await self.server.start_server()
        self.client = SchoolClient(str(self.server.make_url("")))
        return self.client

    async def stop(self) -> None:
        if self.client is not None:
            await self.client.close()
        if self.server is not None:
            await self.server.close()
