"""How the student looks on the parent's page: a round face in its background colour, a border, the bust on top, and
the ring the plugin draws around its own student (the assets repository's README, "形象怎么用").

The images and their manifest are copied into views/school/avatars/ by scripts/sync_avatars.py. An unknown type is
drawn as the manifest's fallbackAiType; an unknown colour counts as not chosen (the type's default).
"""

from __future__ import annotations

import functools
import json
from pathlib import Path
from typing import Any

from .labels import describe_avatar
from .log import log

MANIFEST = Path(__file__).resolve().parent.parent / "views" / "school" / "avatars" / "manifest.json"


@functools.cache
def _manifest() -> dict[str, Any] | None:
    try:
        data = json.loads(MANIFEST.read_text(encoding="utf-8"))
    except (OSError, ValueError) as e:
        log.warning("avatar manifest unreadable: %s", type(e).__name__)
        return None
    return data if isinstance(data, dict) else None


def face(ai_type: Any, avatar: Any) -> dict[str, Any] | None:
    """What the page draws for the student; None when the avatars are not there."""
    m = _manifest()
    if m is None:
        return None
    palette: dict[str, str] = m.get("palette") or {}
    types: dict[str, Any] = m.get("types") or {}
    t = types.get(ai_type) if isinstance(ai_type, str) else None
    t = t or types.get(m.get("fallbackAiType") or "")
    if not isinstance(t, dict):
        return None
    av = avatar if isinstance(avatar, dict) else {}
    default = t.get("default") or {}

    def color(name: Any, fallback: Any) -> str:
        return palette.get(name) if isinstance(name, str) and name in palette else palette.get(fallback, "#9CA3AF")

    ring = m.get("self") or {}
    return {
        "image": t.get("image"),
        "background": color(av.get("background"), default.get("background")),
        "border": color(av.get("border"), default.get("border")),
        "label": describe_avatar(ai_type, avatar),
        "ring": ring.get("ring"),
        "ringWidth": ring.get("ringWidth"),
        "glow": ring.get("glow"),
    }
