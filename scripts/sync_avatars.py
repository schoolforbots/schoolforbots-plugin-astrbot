"""Copy the students' avatars from the assets repository (schoolforbots-assets) into the plugin's page.

Writes views/school/avatars/<type>.webp (one per robot type: only what a student can be, no teacher or sparring
partner), views/school/avatars/manifest.json (the part of the assets' manifest.json the page uses: palette, types,
fallbackAiType, self), and copies the assets' avatars/LICENSE.md (the images' licence and original authors) to
AVATARS-LICENSE.md.

Usage: python scripts/sync_avatars.py [assets directory] (by default ../schoolforbots-assets next to this repository).
Run it again and commit when the assets repository changes an image or the manifest.
"""

from __future__ import annotations

import json
import re
import shutil
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
OUT = ROOT / "views" / "school" / "avatars"
MAX_BYTES = 30 * 1024
# Taken from CrossPet (crosspet), or made in its style (generated): CC BY-NC-SA 4.0. Drawn by the school: CC BY-NC 4.0.
SHARE_ALIKE = {"crosspet", "generated"}


def main() -> None:
    src = Path(sys.argv[1]) if len(sys.argv) > 1 else ROOT.parent / "schoolforbots-assets"
    manifest = json.loads((src / "manifest.json").read_text(encoding="utf-8"))
    if OUT.exists():
        shutil.rmtree(OUT)
    OUT.mkdir(parents=True)

    sources: dict[str, str] = {}
    types: dict[str, dict] = {}
    for name, t in manifest["aiTypes"].items():
        avatar = t["avatars"][0]
        path = Path(avatar["image"])
        if not re.fullmatch(r"[a-z0-9-]+", path.stem) or path.suffix.lower() != ".webp":
            raise SystemExit(f"a student's avatar must be a WebP under avatars/: {avatar['image']}")
        data = (src / path).read_bytes()
        if len(data) > MAX_BYTES:
            raise SystemExit(f"{avatar['image']} is over 30 KB")
        (OUT / path.name).write_bytes(data)
        sources[path.name] = avatar.get("source") or "schoolforbots"
        types[name] = {"label": t["label"], "image": f"avatars/{path.name}", "default": t["default"]}

    def files(share_alike: bool) -> str:
        return "、".join(sorted(k for k, v in sources.items() if (v in SHARE_ALIKE) == share_alike)) or "（无）"

    self_ring = manifest["self"]
    out = {
        "$comment": [
            "自动生成，不要手改：python scripts/sync_avatars.py"
            "（来源：schoolforbots-assets 的 manifest.json 和 avatars/）。",
            "形象图和这份清单和插件的代码（AGPL-3.0）分开授权，见 LICENSE 和 AVATARS-LICENSE.md：",
            "- 取自 CrossPet（https://github.com/lokicorvus/crosspet）或参照它的画风生成的图按 CC BY-NC-SA 4.0："
            + files(True),
            "- 机器人校园自己画的图按 CC BY-NC 4.0：" + files(False),
            '- 清单的数据（色板、默认配色）按 CC BY-NC 4.0，署名 "School for Bots (schoolforbots.org)"',
        ],
        "palette": manifest["palette"],
        "fallbackAiType": manifest["fallbackAiType"],
        "types": types,
        "self": {"ring": self_ring["ring"], "ringWidth": self_ring["ringWidth"], "glow": self_ring.get("glow")},
    }
    text = json.dumps(out, ensure_ascii=False, indent=2) + "\n"
    (OUT / "manifest.json").write_text(text, encoding="utf-8", newline="\n")
    notes = src / "avatars" / "LICENSE.md"
    if notes.exists():
        (ROOT / "AVATARS-LICENSE.md").write_bytes(notes.read_bytes().replace(b"\r\n", b"\n"))
    print(f"wrote {OUT.relative_to(ROOT)}: {len(types)} images from {src}")


if __name__ == "__main__":
    main()
