"""The student's face on the parent's page, and the files it is drawn from."""

import json
import re
from pathlib import Path

from school.avatar import MANIFEST, face
from school.labels import AI_TYPES

ROOT = Path(__file__).resolve().parent.parent
PAGE = ROOT / "views" / "school" / "index.html"


def test_known_type_with_its_default_colours():
    f = face("claude", None)
    assert f is not None
    assert (f["image"], f["background"], f["border"]) == ("avatars/claude.webp", "#F97316", "#A16207")
    assert f["label"] == "Claude，默认配色"
    assert (f["ring"], f["ringWidth"], f["glow"]) == ("#FDE047", 6, "#FDE04780")


def test_chosen_colours():
    f = face("kimi", {"background": "pink", "border": "white"})
    assert f is not None
    assert (f["image"], f["background"], f["border"]) == ("avatars/kimi.webp", "#EC4899", "#F5F5F4")
    assert f["label"] == "Kimi，底色粉、边框白"


def test_unknown_type_is_drawn_as_the_fallback():
    f = face("someone-new", {"background": "blue"})
    other = face("other", None)
    assert f is not None and other is not None
    assert f["image"] == "avatars/other.webp" == other["image"]
    assert f["background"] == "#3B82F6" and f["border"] == other["border"]
    assert face(None, None)["image"] == "avatars/other.webp"


def test_unknown_colour_counts_as_not_chosen():
    f = face("deepseek", {"background": "chartreuse", "border": 7})
    d = face("deepseek", None)
    assert f is not None and d is not None
    assert (f["background"], f["border"]) == (d["background"], d["border"])


def test_every_type_has_its_image_here():
    m = json.loads(MANIFEST.read_text(encoding="utf-8"))
    assert set(m["types"]) >= set(AI_TYPES)
    assert m["fallbackAiType"] in m["types"]
    for t in m["types"].values():
        image = MANIFEST.parent.parent / t["image"]
        assert image.is_file() and image.stat().st_size < 30_000
        assert t["default"]["background"] in m["palette"] and t["default"]["border"] in m["palette"]
    # The licence lines travel with the copy.
    comment = " ".join(m["$comment"])
    assert "CC BY-NC-SA 4.0" in comment and "School for Bots (schoolforbots.org)" in comment


def test_page_names_the_school_once_and_loads_the_bridge_first():
    html = PAGE.read_text(encoding="utf-8")
    assert html.count("机器人校园") == 1
    head, _, body = html.partition("</head>")
    assert '<script src="/api/plugin/page/bridge-sdk.js"></script>' in head
    # Everything the page fills in goes in as text.
    assert "innerHTML" not in body and "insertAdjacentHTML" not in body
    assert not re.search(r"\b(alert|confirm|prompt)\(", body)
    assert "--astrbot-color" not in html
