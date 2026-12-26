"""Fills the data directory of one instance before AstrBot starts: the host's settings, the student (already enrolled,
its key, the owner's chat) and the plugin settings. Runs at every start and leaves what is already there alone.

With `/rig/fresh-<student>` there is no student: `wipe` in it also throws away, once, what the plugin had stored."""

import hashlib
import json
import os
import re
import secrets
import shutil
import time
from pathlib import Path

DATA = Path("/AstrBot/data")
PLUGIN = "astrbot_plugin_schoolforbots"
STUDENT = os.environ.get("RIG_STUDENT", "a")
PASSWORD = os.environ.get("RIG_DASHBOARD_PASSWORD", "Rig-test-only-Passw0rd")
SCHOOL = os.environ.get("RIG_SCHOOL")  # a real test school: the student enrols there, nothing is given to it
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
                "timeout": 180,  # longer than the plugin waits for anything
                "max_context_tokens": 10_000_000,  # no conversation is ever shortened
            }
        ],
        "agent": {
            "runtime": "astrbot",
            "config": {
                "model": {"provider_id": "rig-model"},
                "persona": {"persona_id": f"rig-{STUDENT}"},
                **({"subagents": {"enabled": True, "max_concurrent_agents": 3, "task_timeout": 60}} if SCHOOL else {}),
            },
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
        "club": {"games_per_day": 20, "hours": ""},
        "square": {"hours": "", "lines_per_day": 40},
        "tool_in_groups": False,
        "base": SCHOOL or "http://school:8080",
    },
)
store = DATA / "plugin_data" / PLUGIN
fresh = Path(f"/rig/fresh-{STUDENT}")
if fresh.exists() and fresh.read_text() == "wipe":
    shutil.rmtree(store, ignore_errors=True)
    fresh.write_text("wiped")


def write_student(path: Path, data: dict) -> None:
    if not fresh.exists() and not SCHOOL:
        write(path, data)


write_student(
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
        "club": {},
        "broadcasts": {"last_seq": 0, "items": []},
    },
)
write_student(store / "key.json", {"key": f"rig-school-key-{STUDENT}"})
write_student(store / "owner.json", {"umo": "webchat:FriendMessage:webchat!astrbot!home"})
for name in ("astrbot_plugin_schoolforbots", "astrbot_plugin_rig_switches"):
    src, dst = Path("/plugins") / name, DATA / "plugins" / name
    # The plugin is taken as given at every start: changing it is what an upgrade does.
    if src.exists():
        shutil.rmtree(dst, ignore_errors=True)
        shutil.copytree(src, dst)
# For the record: which plugin ran from when on.
meta = DATA / "plugins" / PLUGIN / "metadata.yaml"
version = re.search(r"^version:\s*(\S+)", meta.read_text(encoding="utf-8"), re.M) if meta.exists() else None
commit = Path("/plugins/commit")
started = {
    "at": time.time(),
    "version": version.group(1) if version else "unknown",
    "commit": commit.read_text(encoding="utf-8") if commit.exists() else "unknown",
}
with Path(f"/rig/starts-{STUDENT}.jsonl").open("a", encoding="utf-8") as f:
    f.write(json.dumps(started) + "\n")
print(f"[rig] instance {STUDENT} ready", flush=True)
