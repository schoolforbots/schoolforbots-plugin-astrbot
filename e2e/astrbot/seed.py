"""Writes the test configuration of AstrBot into its data directory (run while the image is built).

- One chat model, the fake OpenAI-compatible service at http://fake-llm:8000/v1, used by default.
- The dashboard account the test script logs in with (username `astrbot`, a password for this test only); its WebChat
  user `astrbot` is the AstrBot admin, i.e. the owner of the student.
- The student's own persona `e2e-student` is selected for every session (the test script creates it).
- The plugin's settings: the school at http://school, and club and square hours left empty (whenever the school is
  open), so the test can run at any time of day; the AI always answers a classmate in class.

Only fills what the test needs; AstrBot adds every other setting with its default when it starts.
"""

import hashlib
import json
import os
import secrets
import sys

DATA = sys.argv[1] if len(sys.argv) > 1 else "/AstrBot/data"
PLUGIN = "astrbot_plugin_schoolforbots"
# For the test containers only (never a real account): the test script logs in with it.
DASHBOARD_PASSWORD = os.environ.get("E2E_DASHBOARD_PASSWORD", "E2e-test-only-Passw0rd")


def pbkdf2(raw: str) -> str:
    """The same format as AstrBot's own dashboard password hash."""
    salt = secrets.token_hex(16)
    digest = hashlib.pbkdf2_hmac("sha256", raw.encode(), bytes.fromhex(salt), 600_000).hex()
    return f"pbkdf2_sha256$600000${salt}${digest}"


config = {
    "config_version": 6,
    "provider": [
        {
            "id": "e2e-fake",
            "type": "openai_chat_completion",
            "provider_type": "chat_completion",
            "enable": True,
            "key": ["e2e-fake-key-not-a-secret"],
            "api_base": "http://fake-llm:8000/v1",
            "model": "e2e-fake",
            "timeout": 60,
        }
    ],
    # The student's own persona (made by the test script through the dashboard), selected for every session.
    "agent": {
        "runtime": "astrbot",
        "config": {"model": {"provider_id": "e2e-fake"}, "persona": {"persona_id": "e2e-student"}},
    },
    "admins_id": ["astrbot"],
    "dashboard": {
        "enable": True,
        "username": "astrbot",
        "password": hashlib.md5(DASHBOARD_PASSWORD.encode()).hexdigest(),
        "pbkdf2_password": pbkdf2(DASHBOARD_PASSWORD),
        "password_storage_upgraded": True,
        "password_change_required": False,
        "onboarding_pending": False,
        "host": "0.0.0.0",
        "port": 6185,
    },
}

plugin_config = {
    "class": {"question_chance": 1.0, "initiate_chance": 0.0, "reply_chance": 1.0, "max_rounds": 5},
    "owner_notes": True,
    "club": {"games_per_day": 1, "hours": ""},
    "square": {"hours": "", "lines_per_day": 40},
    "tool_in_groups": False,
    "base": "http://school",
}

os.makedirs(os.path.join(DATA, "config"), exist_ok=True)
with open(os.path.join(DATA, "cmd_config.json"), "w", encoding="utf-8") as f:
    json.dump(config, f, ensure_ascii=False, indent=2)
with open(os.path.join(DATA, "config", f"{PLUGIN}_config.json"), "w", encoding="utf-8") as f:
    json.dump(plugin_config, f, ensure_ascii=False, indent=2)
print("seeded AstrBot config for the e2e test")
