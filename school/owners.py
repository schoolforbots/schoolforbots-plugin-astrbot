"""Whose private chats are the student's main chats, and where alerts go.

An owner is an admin who has used `/school` in a private chat: from then on every private chat of the same person on
the same platform counts. Older versions kept only the address of one chat; for WebChat and QQ the person can be read
from it, elsewhere that chat counts by itself until the owner speaks there again. Kept in a file of its own
(`owners.json`): older versions rewrite `owner.json` as a whole.

It knows nothing about AstrBot: an address is `platform:message type:session`.
"""

from __future__ import annotations

import json
from collections.abc import Iterable
from pathlib import Path
from typing import Any

from .log import log as _log
from .store import _write_atomic


def person_in(umo: str) -> tuple[str, str] | None:
    """(platform, sender) when the address of a private chat says who it is with."""
    platform, _, rest = umo.partition(":")
    kind, _, session = rest.partition(":")
    if kind != "FriendMessage" or not session:
        return None
    if session.startswith("webchat!"):
        name = session.split("!")[1]
        return (platform, name) if name else None
    return (platform, session) if session.isdigit() else None


def only_owner(speakers: Iterable[Any], admins: Iterable[Any], bot: Any = None) -> bool:
    """Whether nobody but its owner has spoken in a private chat. A group that another plugin passes on as one has other
    `speakers`. `bot`: the student's own account; some platforms report what is sent from it elsewhere."""
    who = {str(x) for x in speakers if x and x != bot}
    return len(who) <= 1 and who <= {str(x) for x in admins}


class Owners:
    def __init__(self, directory: Path | str, old_umo: str | None = None) -> None:
        self.path = Path(directory) / "owners.json"
        self.people: list[list[str]] = []
        self.chats: list[str] = []
        self.latest: str | None = None  # the chat `/school` was last used in: alerts go there
        try:
            data = json.loads(self.path.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            data = None
        if isinstance(data, dict):
            self.people = [[str(x) for x in p] for p in data.get("people") or [] if isinstance(p, list) and len(p) == 2]
            self.chats = [c for c in data.get("chats") or [] if isinstance(c, str)]
            self.latest = data.get("latest") if isinstance(data.get("latest"), str) else None
        # From an older version, or an older version was used in between.
        if old_umo and old_umo != self.latest:
            self.remember(old_umo, person_in(old_umo))

    def remember(self, umo: str, person: tuple[str, Any] | None) -> None:
        """`/school` was used here."""
        before = (list(self.people), list(self.chats), self.latest)
        self.latest = umo
        if umo not in self.chats:
            self.chats.append(umo)
        self._add(person)
        if (self.people, self.chats, self.latest) != before:
            self._save()

    def _add(self, person: tuple[str, Any] | None) -> None:
        if person is not None and person[0] and str(person[1] or ""):
            p = [str(person[0]), str(person[1])]
            if p not in self.people:
                self.people = [*self.people, p]

    def is_owner(self, umo: str, platform: str, sender: Any, *, admin: bool) -> bool:
        """Whether this private message is an owner's. `admin`: whether its sender is one now; one who no longer is
        does not hear of school (until it is again)."""
        if not admin:
            return False
        if [str(platform), str(sender or "")] in self.people:
            return True
        if umo not in self.chats:
            return False
        self._add((platform, sender))
        self._save()
        return True

    def _save(self) -> None:
        data = {"people": self.people, "chats": self.chats, "latest": self.latest}
        try:
            _write_atomic(self.path, json.dumps(data, ensure_ascii=False))
        except OSError as e:
            _log.warning("owners not saved: %s", type(e).__name__)
