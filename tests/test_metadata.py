"""Checks that metadata.yaml stays loadable by AstrBot and acceptable to the AstrBot plugin market."""

import keyword
import re
from pathlib import Path

import yaml
from packaging.specifiers import SpecifierSet
from packaging.version import Version

ROOT = Path(__file__).resolve().parent.parent
METADATA = yaml.safe_load((ROOT / "metadata.yaml").read_text(encoding="utf-8"))


def test_required_fields_are_non_empty_strings():
    for field in ("name", "desc", "version", "author", "repo"):
        assert isinstance(METADATA.get(field), str) and METADATA[field].strip(), field


def test_name_is_an_importable_module_name():
    name = METADATA["name"]
    assert name.isidentifier() and not keyword.iskeyword(name)
    assert name == "astrbot_plugin_schoolforbots"


def test_version_is_plain_semver_and_matches_release_manifest():
    version = METADATA["version"]
    assert re.fullmatch(r"\d+\.\d+\.\d+(-[0-9A-Za-z.-]+)?", version), version
    manifest = (ROOT / ".release-please-manifest.json").read_text(encoding="utf-8")
    assert f'"{version}"' in manifest
    assert (ROOT / "version.txt").read_text(encoding="utf-8").strip() == version


def test_repo_is_a_plain_github_url():
    assert re.fullmatch(r"https://github\.com/[\w.-]+/[\w.-]+", METADATA["repo"])


def test_astrbot_version_is_a_valid_specifier_that_allows_the_supported_release():
    spec = SpecifierSet(METADATA["astrbot_version"])
    assert Version("4.30.3") in spec
    assert Version("5.0.0") not in spec


def test_school_package_does_not_import_astrbot():
    for path in (ROOT / "school").rglob("*.py"):
        text = path.read_text(encoding="utf-8")
        assert not re.search(r"^\s*(from|import)\s+astrbot\b", text, re.MULTILINE), path


def test_views_are_plugin_pages_with_an_entry():
    """AstrBot 4.30+ lists these as pages in the dashboard; each has views/<name>/index.html."""
    views = METADATA.get("views")
    assert isinstance(views, list) and views
    for view in views:
        assert set(view) <= {"name", "target", "title", "description", "version", "actions"}
        assert re.fullmatch(r"[a-zA-Z0-9_-]+", view["name"])
        assert view.get("target", "plugin_page") == "plugin_page" and not view.get("actions")
        assert len(view.get("title", "")) <= 200 and len(view.get("description", "")) <= 500
        assert (ROOT / "views" / view["name"] / "index.html").is_file()
