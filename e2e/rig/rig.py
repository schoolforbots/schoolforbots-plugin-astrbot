"""One command for the two-instance test environment (e2e/rig/README.md):

    python e2e/rig/rig.py test                 start it, play every scenario, write the record, take it down
    python e2e/rig/rig.py up [--plugin REF]    start it and leave it up (REF: an older plugin, for example v0.4.0)
    python e2e/rig/rig.py run [NAME ...]       play scenarios in the running environment (none: all)
    python e2e/rig/rig.py desk ARGS...         one command inside, for example: desk clock +9m
    python e2e/rig/rig.py upgrade [REF]        put another version of the plugin in and restart both hosts
    python e2e/rig/rig.py export FILE          write the record (JSON lines)
    python e2e/rig/rig.py logs [SERVICE]       the logs so far
    python e2e/rig/rig.py down                 take it down with everything it stored

RIG_NAME is the name of this environment (default schoolforbots-astrbot-rig): containers, volumes and the network carry
it, and `down` only removes what carries it. With RIG_SCHOOL (the address of a running test school as the containers see
it) and RIG_TIME_DIR (the folder it writes its time to) the hosts play there, and `run` plays the scenarios for it.
Only the Python standard library; needs Docker with Compose.
"""

from __future__ import annotations

import io
import os
import shutil
import subprocess
import sys
import tarfile
from pathlib import Path

HERE = Path(__file__).resolve().parent
ROOT = HERE.parent.parent
NAME = os.environ.get("RIG_NAME") or "schoolforbots-astrbot-rig"
BUILD = HERE.parent / ".build" / "rig-plugins" / NAME
PLUGIN = "astrbot_plugin_schoolforbots"
PLUGIN_FILES = ["main.py", "metadata.yaml", "_conf_schema.json", "LICENSE", "requirements.txt", "school", "views"]
COMPOSE = ["docker", "compose", "-p", NAME, "-f", str(HERE / "compose.yml")]
if os.environ.get("RIG_SCHOOL"):  # play at a running test school
    COMPOSE += ["-f", str(HERE / "compose.school.yml")]


def run(*args: str, **kw) -> int:
    return subprocess.run([*COMPOSE, *args], **kw).returncode


def commit_of(ref: str | None) -> str:
    """The commit the plugin is taken from, for the record; `unknown` when git cannot say, `-changed` behind it when
    the plugin's files are not as committed."""

    def git(*args: str) -> str | None:
        try:
            r = subprocess.run(["git", *args], cwd=ROOT, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL, text=True)
        except OSError:
            return None
        return r.stdout.strip() if r.returncode == 0 else None

    commit = git("rev-parse", "--verify", f"{ref or 'HEAD'}^{{commit}}")
    if not commit:
        return "unknown"
    return f"{commit}-changed" if not ref and git("status", "--porcelain", "--", *PLUGIN_FILES) != "" else commit


def pack(ref: str | None) -> None:
    """The plugin as AstrBot installs it: from this tree, or from a commit or tag of this repository."""
    BUILD.mkdir(parents=True, exist_ok=True)
    dst = BUILD / PLUGIN
    shutil.rmtree(dst, ignore_errors=True)
    if ref:
        tar = subprocess.run(["git", "archive", ref], cwd=ROOT, check=True, stdout=subprocess.PIPE).stdout
        with tarfile.open(fileobj=io.BytesIO(tar)) as t:
            for m in t.getmembers():
                if m.isfile() and m.name.split("/")[0] in PLUGIN_FILES:
                    (dst / m.name).parent.mkdir(parents=True, exist_ok=True)
                    (dst / m.name).write_bytes(t.extractfile(m).read())
    else:
        dst.mkdir()
        for name in PLUGIN_FILES:
            src = ROOT / name
            if src.is_dir():
                shutil.copytree(src, dst / name, ignore=shutil.ignore_patterns("__pycache__", "*.pyc"))
            elif src.exists():
                shutil.copy2(src, dst / name)
    (BUILD / "commit").write_text(commit_of(ref), encoding="utf-8")
    switches = BUILD / "astrbot_plugin_rig_switches"
    shutil.rmtree(switches, ignore_errors=True)
    shutil.copytree(HERE / "plugins" / "astrbot_plugin_rig_switches", switches)


def desk(*args: str) -> int:
    return run("exec", "-T", "desk", "python", "-u", "/e2e/rig/desk.py", *args)


def up(ref: str | None) -> int:
    pack(ref)
    return run("up", "-d", "--build", "--quiet-pull") or desk("wait")


def main(argv: list[str]) -> int:
    sys.stdout.reconfigure(errors="replace")
    what, args = (argv[0] if argv else "help"), argv[1:]
    if what == "up":
        return up(args[1] if args[:1] == ["--plugin"] else None)
    if what == "upgrade":
        run("stop", "astrbot-a", "astrbot-b")
        pack(args[0] if args else None)
        return run("start", "astrbot-a", "astrbot-b") or desk("wait")
    if what == "run":
        return desk("run", *args)
    if what == "desk":
        return desk(*args)
    if what == "export":
        with open(args[0], "wb") as f:
            return run("exec", "-T", "desk", "python", "/e2e/rig/export.py", stdout=f)
    if what == "logs":
        return run("logs", "--no-color", *args)
    if what == "down":
        return run("down", "-v")
    if what == "test":
        out = args[0] if args else str(HERE.parent / ".build" / "record.jsonl")
        try:
            code = up(None) or desk("run")
            main(["export", out])
            print(f"记录写在 {out}")
            if code:
                run("logs", "--no-color", "--tail", "80", "astrbot-a", "astrbot-b")
            return code
        finally:
            if os.environ.get("RIG_KEEP") != "1":
                run("down", "-v")
    print(__doc__)
    return 0 if what == "help" else 2


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
