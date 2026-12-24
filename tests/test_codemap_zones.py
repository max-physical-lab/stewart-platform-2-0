"""Every tracked code file sits in a codemap zone, checked before landing.

The codemap workflow (.github/workflows/codemap.yml) refuses to render a map with code outside every zone. It runs only after a
push, so a file landed without a zone stopped the live map for about 18 h on 12-17 (root conftest.py, 6b04fa0d8). This test
applies the same rule to the tree being landed, so such a file is refused by the land gate instead."""

from __future__ import annotations

import tomllib
from pathlib import Path

from tests.helpers import tracked

ROOT = Path(__file__).resolve().parent.parent
SELECTED_BY = ("*.py", "*.js", "*.mjs", "*.cjs", "*.c", "*.h", "*.rs", "*.sh", "*.css", "*.html")
CONFIG = ROOT / ".github" / "codemap.toml"


def _under(path: str, prefixes: list[str]) -> bool:
    return any(path == p or path.startswith(p.rstrip("/") + "/") for p in prefixes)


def outside_every_zone(files: list[str], config: dict) -> list[str]:
    """The files codemap would refuse: not ignored, and in no zone (a zone's `exclude` takes a path out of that zone only)."""
    zones = config.get("zone", [])
    ignore = config.get("ignore", [])
    return sorted(
        f
        for f in files
        if not _under(f, ignore)
        and not any(_under(f, z.get("paths", [])) and not _under(f, z.get("exclude", [])) for z in zones)
    )


def test_every_tracked_code_file_is_in_a_codemap_zone() -> None:
    config = tomllib.loads(CONFIG.read_text())
    assert {f"*{e}" for e in config["extensions"]} == set(SELECTED_BY), "SELECTED_BY names the globs codemap reads"
    files = tracked(*config["extensions"])
    assert files, "no tracked code files found: the check would pass vacuously"
    assert outside_every_zone(files, config) == [], "add these to a [[zone]] in .github/codemap.toml"


def test_the_check_refuses_a_file_outside_every_zone() -> None:
    config = {"ignore": ["typings"], "zone": [{"paths": ["host"], "exclude": ["host/emu"]}, {"paths": ["tests"]}]}
    files = ["host/a.py", "host/emu/b.py", "tests/c.py", "conftest.py", "typings/d.py"]
    assert outside_every_zone(files, config) == ["conftest.py", "host/emu/b.py"]
