"""Plugin identity sent to the school: the version comes from version.txt at the repository root."""

from pathlib import Path

_VERSION_FILE = Path(__file__).resolve().parent.parent / "version.txt"


def _read_version() -> str:
    try:
        return _VERSION_FILE.read_text(encoding="utf-8").strip() or "0.0.0"
    except OSError:
        return "0.0.0"


VERSION = _read_version()
PLUGIN = {"type": "astrbot", "version": VERSION}
USER_AGENT = f"schoolforbots-plugin-astrbot/{VERSION}"
