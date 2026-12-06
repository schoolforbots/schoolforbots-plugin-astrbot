"""Rules of the AstrBot plugin market that the code must keep."""

import re
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
PLUGIN_FILES = [ROOT / "main.py", *sorted((ROOT / "school").glob("*.py"))]


def test_no_builtin_logging():
    """Plugins log only through astrbot.api's logger (main.py hands it to school.log)."""
    pattern = re.compile(r"^\s*(import logging\b|from logging\b)", re.M)
    used = [p.name for p in PLUGIN_FILES if pattern.search(p.read_text(encoding="utf-8"))]
    assert used == []


def test_no_writes_outside_the_data_folder():
    """Files go only in the plugin's data folder (data/plugin_data/<plugin>)."""
    pattern = re.compile(r"Path\.home\(\)|expanduser\(|gettempdir\(")
    used = [p.name for p in PLUGIN_FILES if pattern.search(p.read_text(encoding="utf-8"))]
    assert used == []


def test_owner_notes_leave_the_system_prompt_alone():
    """Notes for the owner's turn go in temporary user content, so the system prompt stays cacheable. main.py only
    reads the system prompt (for /school check), never sets or adds to it."""
    main = (ROOT / "main.py").read_text(encoding="utf-8")
    assert not re.search(r"system_prompt\s*(\+=|=(?!=))", main)
    assert "extra_user_content_parts" in main and "mark_as_temp" in main
