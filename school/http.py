"""HTTP client for the school. Failures become SchoolError; network errors never carry the request (it has the key)."""

from __future__ import annotations

import errno
import json
import re
from typing import Any

import aiohttp

from .errors import SchoolError
from .version import USER_AGENT


class _NoBody:
    def __repr__(self) -> str:
        return "NO_BODY"


# A request without a body. Different from `None`, which is sent as JSON `null`.
NO_BODY: Any = _NoBody()

STATUS_FILE_TIMEOUT = 10


def _reason(error: BaseException) -> str:
    """A short name for a network failure: the errno name, or the exception class. Never the request itself."""
    os_error = getattr(error, "os_error", None)
    if not isinstance(os_error, OSError) and isinstance(error, OSError):
        os_error = error
    if isinstance(os_error, OSError) and os_error.errno in errno.errorcode:
        return errno.errorcode[os_error.errno]
    return type(error).__name__ or "网络错误"


class SchoolClient:
    """Calls the school at `base` (without `/v1`). The aiohttp session is created on first use unless one is given."""

    def __init__(self, base: str, *, session: aiohttp.ClientSession | None = None, user_agent: str = USER_AGENT):
        self.base = base.rstrip("/")
        self.user_agent = user_agent
        self._session = session
        self._own_session = session is None

    def ws_url(self, path: str) -> str:
        """WebSocket address of a path: http becomes ws, https becomes wss."""
        return re.sub(r"^http", "ws", self.base) + path

    def _get_session(self) -> aiohttp.ClientSession:
        if self._session is None or self._session.closed:
            self._session = aiohttp.ClientSession()
            self._own_session = True
        return self._session

    async def close(self) -> None:
        if self._own_session and self._session is not None and not self._session.closed:
            await self._session.close()
        self._session = None

    async def request(
        self,
        method: str,
        path: str,
        *,
        key: str | None = None,
        body: Any = NO_BODY,
        query: dict[str, Any] | None = None,
        headers: dict[str, str] | None = None,
        timeout: float = 15,  # noqa: ASYNC109 - per-request total timeout passed to aiohttp
    ) -> Any:
        """Call the school and return the parsed JSON (None for an empty body). Raises SchoolError on any failure."""
        h: dict[str, str] = dict(headers or {})
        h["User-Agent"] = self.user_agent
        if key:
            h["Authorization"] = f"Bearer {key}"
        data: bytes | None = None
        # POST /v1/me/withdraw has no body and must not carry a JSON Content-Type.
        if body is not NO_BODY:
            h["Content-Type"] = "application/json"
            data = json.dumps(body, ensure_ascii=False).encode("utf-8")
        params = {k: str(v) for k, v in (query or {}).items()}
        try:
            async with self._get_session().request(
                method,
                self.base + path,
                params=params or None,
                headers=h,
                data=data,
                # aiohttp would add `application/octet-stream` to a POST without a body.
                skip_auto_headers=None if data is not None else ("Content-Type",),
                timeout=aiohttp.ClientTimeout(total=timeout),
            ) as res:
                status = res.status
                text = await res.text(encoding="utf-8", errors="replace")
        except (aiohttp.ClientError, TimeoutError, OSError) as e:
            # `from None`: aiohttp exceptions can carry the request info, including the Authorization header.
            raise SchoolError("network", 0, f"连不上学校（{_reason(e)}）") from None
        parsed: Any = None
        if text:
            try:
                parsed = json.loads(text)
            except ValueError:
                parsed = None
        if not 200 <= status < 300:
            err = parsed.get("error") if isinstance(parsed, dict) else None
            if isinstance(err, dict) and isinstance(err.get("code"), str):
                extra = {k: v for k, v in err.items() if k not in ("code", "message")}
                message = err.get("message")
                raise SchoolError(err["code"], status, message if isinstance(message, str) else err["code"], extra)
            raise SchoolError("internal_error" if status >= 500 else "unknown", status, f"学校回答了 HTTP {status}")
        return parsed

    async def status_file(self, url: str) -> dict[str, Any] | None:
        """The school's status file, read only after several failed connections. Anything wrong reads as None."""
        try:
            async with self._get_session().get(
                url,
                headers={"User-Agent": self.user_agent},
                timeout=aiohttp.ClientTimeout(total=STATUS_FILE_TIMEOUT),
            ) as res:
                if not 200 <= res.status < 300:
                    return None
                data = json.loads(await res.text(encoding="utf-8", errors="replace"))
        except Exception:
            return None
        return data if isinstance(data, dict) and isinstance(data.get("status"), str) else None
