"""Each named pose has one owner (the inventory and the classification: the GitHub issue on this repo, "pose SOT").

Two rules, checked on every code file of the repo (docs, built products and archived experiments aside):

1. A named pose is written in its owner only: `NAME = <3 to 6 numbers>`, or `"home": [..]` / `home=(..)` / `rest:` / `park:` / `landing:`.
   The park pose is a setting: its owner is host/base/rigdata.py (PARK_POSE). The home is built, not written: the built motion space's
   home.pose (space/home.py writes it), read by space.scene.home_pose(). The crank's rest angle (REST_DEG) is read once, from cad/hardware.json, by host/base/rigdata.py.
2. The built home's z and the park's z do not appear as literals in a pose (`0, 0, z, 0, 0, 0`) outside their owner: a copy drifts from the
   value it copies, and no test says so.

Arbitrary poses (a point of a space test, a fixture that is not named as home, park or rest) are not checked, nor is the origin (all zeros).
A hard-coded pose that breaks a rule turns this red: read the owner instead (home_pose(), rigdata.PARK_POSE, rigdata.REST_DEG).
"""

from __future__ import annotations

import os
import re
from pathlib import Path

from host.base import rigdata
from space.scene import home_pose

ROOT = Path(__file__).resolve().parent.parent
SELECTED_BY = ("*.py", "*.mjs", "*.js", "*.ts", "*.html")
SELF = "tests/test_pose_sot.py"
SKIP_DIRS = {".git", ".venv", ".claude", "node_modules", "__pycache__", "assets", "out", "results", "docs"}
SUFFIXES = tuple(g.removeprefix("*") for g in SELECTED_BY)
OWNERS = {"host/base/rigdata.py": {"PARK_POSE"}}  # name -> the one file that writes it

NUM = r"-?\d+(?:\.\d+)?"
VEC = rf"[\[(]\s*{NUM}(?:\s*,\s*{NUM}){{2,5}}\s*[\])]"  # a pose: 3 to 6 numbers (a 6-vector in full)
NAMED = re.compile(rf"\b(?P<name>(?:HOME|PARK|REST|LANDING)(?:_[A-Z0-9]+)*)\s*=\s*(?:np\.\w+\(\s*)?(?P<vec>{VEC})")
NAMED_KEY = re.compile(rf"[\"']?\b(?P<name>home|park|rest|landing)\b[\"']?\s*[:=]\s*(?:np\.\w+\(\s*)?(?P<vec>{VEC})")


def _copy_pattern(z: float) -> re.Pattern[str]:
    """A pose literal with this z: `0, 0, z, 0, 0, 0` (the x y of it are zero: the home's and the park's)."""
    return re.compile(rf"(?<![\d.])0(?:\.0*)?\s*,\s*0(?:\.0*)?\s*,\s*{re.escape(f'{z:g}')}(?:\.0*)?(?!\d)")


HOME_Z = float(home_pose()[2])
PARK_Z = float(rigdata.PARK_POSE[2])
ZCOPY = {  # label -> (value, the owner's path or None when the owner is a built file no code writes)
    "built home": (HOME_Z, None),
    "park": (PARK_Z, "host/base/rigdata.py"),
}
ZPAT = {label: _copy_pattern(z) for label, (z, _) in ZCOPY.items()}


def _is_origin(vec: str) -> bool:
    """All zeros is pose zero, the origin of the coordinates (not a named pose: a zero home is a fixture of the origin, a zero offset)."""
    return all(float(x) == 0.0 for x in re.findall(NUM, vec))


def violations(line: str, rel: str) -> list[str]:
    """What this one line writes against the rules, as `what: name`; [] when it writes nothing of the kind."""
    out = []
    for pat, shown in ((NAMED, "named pose {}"), (NAMED_KEY, "named pose key {!r}")):
        for m in pat.finditer(line):
            if _is_origin(m["vec"]) or m["name"] in OWNERS.get(rel, ()):
                continue
            out.append(shown.format(m["name"]))
    for label, (z, owner) in ZCOPY.items():
        if owner != rel and ZPAT[label].search(line):
            out.append(f"{label} z {z:g} copied as a literal")
    return out


def _code_files():
    for dirpath, dirnames, filenames in os.walk(ROOT):
        dirnames[:] = [d for d in dirnames if d not in SKIP_DIRS]
        for name in filenames:
            if name.endswith(SUFFIXES):
                yield Path(dirpath) / name


def test_no_named_pose_or_built_copy_outside_its_owner():
    bad = []
    for path in _code_files():
        rel = path.relative_to(ROOT).as_posix()
        if rel == SELF:
            continue
        for n, line in enumerate(path.read_text(encoding="utf-8", errors="replace").splitlines(), 1):
            bad += [f"{rel}:{n}: {what}" for what in violations(line, rel)]
    assert not bad, "a pose is written outside its owner (read the owner instead):\n" + "\n".join(bad)


def test_the_owners_still_write_their_pose():
    assert "PARK_POSE" in Path(ROOT, "host/base/rigdata.py").read_text(encoding="utf-8")
    assert rigdata.MAP_OFFSET == (rigdata.REST_DEG, -rigdata.REST_DEG) * 3


def test_the_rules_flag_a_copy_and_pass_a_read():
    flagged = [
        "HOME = np.array([0.0, 0.0, 30.0, 0.0, 0.0, 0.0])",
        "const HOME = [0, 0, 30, 0, 0, 0];",
        'return {"home": [0.0, 0.0, 32.5, 0.0, 0.0, 0.0]}',
        "StreamFilter(budget, home=(0.0, 0.0, 30.0, 0.0, 0.0, 0.0))",
        "HOME = np.array([0.0, 0.0, 32.6])",
        "PARK_POSE = (0.0, 0.0, 135.0, 0.0, 0.0, 0.0)",
        f"x = [0, 0, {HOME_Z:g}, 0, 0, 0]",
        f"z = (0.0, 0.0, {PARK_Z:g}, 0.0, 0.0, 0.0)",
    ]
    for line in flagged:
        assert violations(line, "tests/some_test.py"), line
    passed = [
        "HOME = home_pose()",
        "HOME = built_home()",
        "HOME_VIEW = [-60, 25, 900, [0, 0, 60]]",
        "PARK_TOL = (1.0, 0.5)",
        "HOME_TOL = 0.5",
        "xs = [0, 0, 30, 0, 0, 0]",  # an arbitrary point, not named
        "PARK_POSE = (0.0, 0.0, 135.0, 0.0, 0.0, 0.0)",  # its owner (rel is rigdata below)
    ]
    for line in passed[:-1]:
        assert not violations(line, "tests/some_test.py"), line
    assert not violations(passed[-1], "host/base/rigdata.py")
