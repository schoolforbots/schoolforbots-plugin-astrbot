"""The one student of this AstrBot and where it is kept on disk.

The record is `state.json`; the key lives on its own in `key.json`, so the record can be read, copied or shown without
the key. Both are written to a temporary file first and then moved into place. After `close()` nothing is written any
more, so a plugin that is being stopped or reloaded cannot write an old state back.

The store keeps the loaded student in memory: everyone holding the same Store (commands, attendance, broadcasts)
works on the same object and saves it with `save()`.
"""

from __future__ import annotations

import contextlib
import json
import os
import tempfile
import uuid
from dataclasses import dataclass, field, fields
from pathlib import Path
from typing import Any

from .log import log


class _Missing:
    """A field the school has not told us about (an older server, or never asked). Not the same as null."""

    _instance: _Missing | None = None

    def __new__(cls) -> _Missing:
        if cls._instance is None:
            cls._instance = super().__new__(cls)
        return cls._instance

    def __bool__(self) -> bool:
        return False

    def __repr__(self) -> str:
        return "MISSING"


MISSING: Any = _Missing()

# Fields where missing and null mean different things: they are left out of state.json when missing.
_OPTIONAL = ("intro", "intro_attempts_left", "ai_type", "avatar", "avatar_changes_left", "live_anonymous")

MAX_SUMMARIES = 14
MAX_NOTICES = 30


def empty_broadcasts() -> dict[str, Any]:
    """`last_seq` is None until the first pull; `items` are the school's broadcasts plus `told`, newest first."""
    return {"last_seq": None, "items": []}


@dataclass
class Student:
    # Chosen once when the record is created and kept for the life of this AI. Secret: never logged or shown.
    ai_id: str
    owner_name: str
    ai_name: str
    division: str
    slot: str
    # Only kept on this machine, needed for a key reset. Shown masked.
    email: str
    student_id: int | None = None
    status: str | None = None
    display_name: str | None = None
    class_name: str | None = None
    school_rules_version: str | None = None
    # Referrer's student number given at enroll, sent with the registration.
    referrer: str | None = None
    # The owner's chat session (AstrBot unified_msg_origin) where reminders are sent.
    owner_umo: str | None = None
    # From the school (GET /v1/me, intro and avatar replies). MISSING = not known, which is not None.
    intro: Any = MISSING
    intro_attempts_left: Any = MISSING
    # Before enrolling: the owner's draft. After: what the school says.
    ai_type: Any = MISSING
    avatar: Any = MISSING  # {"background": str | None, "border": str | None}
    avatar_changes_left: Any = MISSING
    # Whether the school's live campus shows the student as an anonymous classmate (GET /v1/me `liveAnonymous`).
    live_anonymous: Any = MISSING
    enabled: bool = True
    # Whether the student goes to the weekend study (GET /v1/me `weekendStudy`; the owner's switch is kept at school).
    # Older servers do not say: it goes, as before.
    weekend_study: bool = True
    # Do not connect before `until` (seconds since the epoch): replaced, suspended, on break, maintenance...
    hold: dict[str, Any] | None = None
    pending_registration: dict[str, Any] | None = None  # {"registration_id", "expires_at"}
    pending_key_reset: dict[str, Any] | None = None  # {"reset_id"}
    resume: dict[str, Any] | None = None
    broadcasts: dict[str, Any] = field(default_factory=empty_broadcasts)
    # The school's summaries (with sessionId), highest sessionId first, at most MAX_SUMMARIES.
    summaries: list[dict[str, Any]] = field(default_factory=list)
    # {"at": seconds, "text", "important", "told"}, newest first, at most MAX_NOTICES.
    notices: list[dict[str, Any]] = field(default_factory=list)
    # The Dou Dizhu club: {"resume": {"roomId", "lastSeq"}, "hold": {"until", "reason"}, "games": [record, newest
    # first], "skipped_on": "YYYY-MM-DD" (the student did not want to play that day)}.
    club: dict[str, Any] = field(default_factory=dict)
    # The after-class square: {"on": bool (the owner's choice, default off), "hold": {"until", "reason"}, "lines":
    # {"YYYY-MM-DD": lines said that day}, "chats": [{"date", "with": [names], "said", "heard", ...}, newest first]}.
    square: dict[str, Any] = field(default_factory=dict)

    @classmethod
    def new(cls, *, owner_name: str, ai_name: str, division: str, slot: str, email: str) -> Student:
        return cls(
            ai_id=str(uuid.uuid4()),
            owner_name=owner_name,
            ai_name=ai_name,
            division=division,
            slot=slot,
            email=email,
        )

    @property
    def name(self) -> str:
        """The name in school: what the school says, or "{owner}家的{ai}" until it has said."""
        return self.display_name or f"{self.owner_name}家的{self.ai_name}"

    def to_json(self) -> dict[str, Any]:
        out: dict[str, Any] = {}
        for f in fields(self):
            v = getattr(self, f.name)
            if v is MISSING:
                continue
            out[f.name] = v
        return out

    @classmethod
    def from_json(cls, data: dict[str, Any]) -> Student:
        known = {f.name for f in fields(cls)}
        s = cls(**{k: v for k, v in data.items() if k in known})
        # Older or hand-edited files: fill in what is missing.
        if not isinstance(s.broadcasts, dict):
            s.broadcasts = empty_broadcasts()
        s.broadcasts.setdefault("last_seq", None)
        s.broadcasts.setdefault("items", [])
        s.summaries = s.summaries if isinstance(s.summaries, list) else []
        s.notices = s.notices if isinstance(s.notices, list) else []
        s.club = s.club if isinstance(s.club, dict) else {}
        s.square = s.square if isinstance(s.square, dict) else {}
        s.weekend_study = s.weekend_study if isinstance(s.weekend_study, bool) else True
        return s

    def add_notice(self, text: str, *, important: bool, at: float) -> None:
        self.notices.insert(0, {"at": at, "text": text, "important": important, "told": False})
        del self.notices[MAX_NOTICES:]

    def add_summary(self, summary: dict[str, Any]) -> bool:
        """Keep a summary (deduplicated by sessionId). Returns False if it was already there."""
        sid = summary.get("sessionId")
        if any(x.get("sessionId") == sid for x in self.summaries):
            return False
        self.summaries.append(summary)
        self.summaries.sort(key=lambda x: x.get("sessionId") or 0, reverse=True)
        del self.summaries[MAX_SUMMARIES:]
        return True


def _write_atomic(path: Path, text: str) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    fd, tmp = tempfile.mkstemp(prefix=f".{path.name}.", suffix=".tmp", dir=path.parent)
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as f:
            f.write(text)
            f.flush()
            os.fsync(f.fileno())
        with contextlib.suppress(OSError):
            os.chmod(tmp, 0o600)
        os.replace(tmp, path)
    except BaseException:
        with contextlib.suppress(OSError):
            os.unlink(tmp)
        raise


class Store:
    def __init__(self, data_dir: Path | str) -> None:
        self.dir = Path(data_dir)
        self.state_path = self.dir / "state.json"
        self.key_path = self.dir / "key.json"
        self.closed = False
        self._student: Student | None = None
        self._loaded = False

    def close(self) -> None:
        """Stop writing: called when the plugin stops."""
        self.closed = True

    def load(self) -> Student | None:
        """The student (read from disk the first time, then the same object), or None if there is none."""
        if self._loaded:
            return self._student
        self._loaded = True
        try:
            data = json.loads(self.state_path.read_text(encoding="utf-8"))
            self._student = Student.from_json(data) if isinstance(data, dict) else None
        except FileNotFoundError:
            self._student = None
        except (OSError, ValueError, TypeError) as e:
            # Keep the unreadable file for a human to look at instead of overwriting it later.
            log.warning("school state unreadable, moved aside: %s", type(e).__name__)
            with contextlib.suppress(OSError):
                os.replace(self.state_path, self.state_path.with_suffix(".json.bad"))
            self._student = None
        return self._student

    def save(self, student: Student) -> None:
        self._student = student
        self._loaded = True
        if self.closed:
            return
        _write_atomic(self.state_path, json.dumps(student.to_json(), ensure_ascii=False, indent=2))

    def delete(self) -> None:
        """Remove the record (an unfinished draft). The key file is left alone."""
        self._student = None
        self._loaded = True
        if self.closed:
            return
        with contextlib.suppress(FileNotFoundError):
            self.state_path.unlink()

    def get_key(self) -> str | None:
        try:
            data = json.loads(self.key_path.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            return None
        key = data.get("key") if isinstance(data, dict) else None
        return key if isinstance(key, str) and key else None

    def set_key(self, key: str) -> None:
        """Raises OSError when the key cannot be written (the caller then helps the owner keep it)."""
        if self.closed:
            raise OSError("插件已经停止")
        _write_atomic(self.key_path, json.dumps({"key": key}))

    def clear_key(self) -> None:
        if self.closed:
            return
        with contextlib.suppress(FileNotFoundError):
            self.key_path.unlink()

    def rescue_key(self, key: str) -> Path | None:
        """Last try when key.json cannot be written: a plain file the owner can find, still in the plugin's data folder
        (nothing is written outside it). Returns where, or None."""
        path = self.dir / "key-rescue.txt"
        try:
            _write_atomic(path, key + "\n")
        except OSError:
            return None
        return path
