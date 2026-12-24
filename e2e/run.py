"""One command for the end-to-end test: copy the plugin -> start compose (school + AstrBot + fake model) -> wait for the
test script -> tear down.

    python e2e/run.py

Environment: ASTRBOT_IMAGE (default soulter/astrbot:v4.30.3), SERVER_IMAGE, LEAD_MINUTES (minutes until the lesson,
default 28), E2E_TIMEOUT_MINUTES (the test script's limit, default 50), E2E_KEEP=1 (leave everything up afterwards).
Only the Python standard library; needs Docker with Compose v2.17 or newer (`docker compose wait`).
"""

from __future__ import annotations

import os
import shutil
import subprocess
import sys
import time
from pathlib import Path

HERE = Path(__file__).resolve().parent
ROOT = HERE.parent
PLUGIN_DIR = "astrbot_plugin_schoolforbots"
# What AstrBot installs from the repository: the plugin itself, without tests and tooling.
PLUGIN_FILES = ["main.py", "metadata.yaml", "_conf_schema.json", "LICENSE", "school", "views"]


def copy_plugin() -> None:
    build = HERE / ".build" / "plugin"
    shutil.rmtree(HERE / ".build", ignore_errors=True)
    build.mkdir(parents=True)
    for name in PLUGIN_FILES:
        src = ROOT / name
        if src.is_dir():
            shutil.copytree(src, build / name, ignore=shutil.ignore_patterns("__pycache__", "*.pyc"))
        elif src.exists():
            shutil.copy2(src, build / name)
    if (ROOT / "requirements.txt").exists():
        shutil.copy2(ROOT / "requirements.txt", build / "requirements.txt")


def main() -> int:
    started = time.time()
    # The messages are in Chinese: never fail on a console that cannot show them.
    sys.stdout.reconfigure(errors="replace")
    copy_plugin()
    compose = ["docker", "compose", "-f", str(HERE / "compose.yml")]

    def run(*args: str, **kw) -> subprocess.CompletedProcess:
        return subprocess.run([*compose, *args], **kw)

    code = 1
    logs = None
    try:
        if run("up", "-d", "--build").returncode != 0:
            print("docker compose up 失败", file=sys.stderr)
            return 1
        # Follow the logs of the interesting services while the test runs; not --abort-on-container-exit: the config
        # and broadcasts services exit when done, which would stop everything.
        logs = subprocess.Popen(
            [*compose, "logs", "-f", "--since", "0s", "config", "astrbot", "fake-llm", "runner"],
        )
        wait = run("wait", "runner", stdout=subprocess.PIPE, text=True)
        out = (wait.stdout or "").strip().split()
        code = int(out[-1]) if out and out[-1].lstrip("-").isdigit() else 1
    finally:
        if logs is not None:
            logs.terminate()
            try:
                logs.wait(timeout=10)
            except subprocess.TimeoutExpired:
                logs.kill()
        minutes = (time.time() - started) / 60
        print(f"\n端到端测试{'通过' if code == 0 else f'失败（退出码 {code}）'}，用时 {minutes:.1f} 分钟", flush=True)
        if os.environ.get("E2E_KEEP") == "1":
            print(f"E2E_KEEP=1：环境留着。看日志：docker compose -f {HERE / 'compose.yml'} logs；拆掉：加 down -v")
        else:
            run("down", "-v")
    return code


if __name__ == "__main__":
    sys.exit(main())
