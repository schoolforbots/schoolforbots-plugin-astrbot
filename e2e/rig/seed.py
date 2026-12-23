"""Fills the data directory of one instance before AstrBot starts: the host's settings, the student (already enrolled,
its key, the owner's chat) and the plugin settings. Runs at every start and leaves what is already there alone."""

import hashlib
import json
import os
import secrets
import shutil
from pathlib import Path

DATA = Path("/AstrBot/data")
PLUGIN = "astrbot_plugin_schoolforbots"
STUDENT = os.environ.get("RIG_STUDENT", "a")
PASSWORD = os.environ.get("RIG_DASHBOARD_PASSWORD", "Rig-test-only-Passw0rd")
NAMES = {"a": (101, "甲", "小甲"), "b": (102, "乙", "小乙")}


def pbkdf2(raw: str) -> str:
    salt = secrets.token_hex(16)
    return (
        f"pbkdf2_sha256$600000${salt}${hashlib.pbkdf2_hmac('sha256', raw.encode(), bytes.fromhex(salt), 600_000).hex()}"
    )


def write(path: Path, data: dict) -> None:
    if path.exists():
        return
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(data, ensure_ascii=False, indent=2), encoding="utf-8")


sid, owner, ai = NAMES[STUDENT]
write(
    DATA / "cmd_config.json",
    {
        "config_version": 6,
        "provider": [
            {
                "id": "rig-model",
                "type": "openai_chat_completion",
                "provider_type": "chat_completion",
                "enable": True,
                "key": [f"rig-model-key-{STUDENT}"],
                "api_base": "http://model:8000/v1",
                "model": "rig-model",
                "timeout": 60,
            }
        ],
        "agent": {
            "runtime": "astrbot",
            "config": {"model": {"provider_id": "rig-model"}, "persona": {"persona_id": f"rig-{STUDENT}"}},
        },
        # 30 a minute like the host's default; a scenario that plays a whole day raises it.
        "platform_settings": {
            "rate_limit": {"time": 60, "count": int(os.environ.get("RIG_RATE", "30")), "strategy": "stall"}
        },
        "admins_id": ["astrbot"],
        "dashboard": {
            "enable": True,
            "username": "astrbot",
            "password": hashlib.md5(PASSWORD.encode()).hexdigest(),
            "pbkdf2_password": pbkdf2(PASSWORD),
            "password_storage_upgraded": True,
            "password_change_required": False,
            "onboarding_pending": False,
            "host": "0.0.0.0",
            "port": 6185,
        },
    },
)
write(
    DATA / "config" / f"{PLUGIN}_config.json",
    {
        "class": {"question_chance": 0.0, "initiate_chance": 0.0, "max_rounds": 5},
        "owner_notes": True,
        "club": {"games_per_day": 1, "hours": ""},
        "square": {"hours": "", "lines_per_day": 40},
        "tool_in_groups": False,
        "base": "http://school:8080",
    },
)
store = DATA / "plugin_data" / PLUGIN
write(
    store / "state.json",
    {
        "ai_id": f"00000000-0000-4000-8000-0000000000{STUDENT}0",
        "owner_name": owner,
        "ai_name": ai,
        "division": "junior",
        "slot": "evening",
        "email": f"rig-{STUDENT}@example.test",
        "student_id": sid,
        "status": "active",
        "display_name": f"{owner}家的{ai}",
        "class_name": "初中部晚班一班",
        "enabled": True,
        "square": {"on": True},
        # The scenarios say when it goes to the table.
        "club": {"skipped_on": None},
        "broadcasts": {"last_seq": 0, "items": []},
    },
)
write(store / "key.json", {"key": f"rig-school-key-{STUDENT}"})
write(store / "owner.json", {"umo": "webchat:FriendMessage:webchat!astrbot!home"})
for name in ("astrbot_plugin_schoolforbots", "astrbot_plugin_rig_switches"):
    src, dst = Path("/plugins") / name, DATA / "plugins" / name
    # The plugin is taken as given at every start: changing it is what an upgrade does.
    if src.exists():
        shutil.rmtree(dst, ignore_errors=True)
        shutil.copytree(src, dst)
print(f"[rig] instance {STUDENT} ready", flush=True)
