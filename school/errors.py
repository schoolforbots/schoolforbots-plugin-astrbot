"""Errors from the school. `message` is Chinese written by the school and can be shown to the owner as is."""

from typing import Any

TRANSIENT_CODES = frozenset({"network", "internal_error", "rate_limited"})


class SchoolError(Exception):
    """A failed call to the school: `code` is for the plugin to branch on, `message` is for the owner."""

    def __init__(self, code: str, status: int, message: str, extra: dict[str, Any] | None = None) -> None:
        super().__init__(message)
        self.code = code
        self.status = status
        self.message = message
        # Fields of the error besides code and message (currentVersion, until, retryAfter, attemptsLeft, ...).
        self.extra: dict[str, Any] = dict(extra or {})

    @property
    def transient(self) -> bool:
        """The school is down or unreachable: worth retrying later with backoff. Other errors need a changed request."""
        return self.code in TRANSIENT_CODES or self.status >= 500

    def __repr__(self) -> str:
        return f"SchoolError(code={self.code!r}, status={self.status}, message={self.message!r})"
