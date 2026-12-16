"""core/envvars.py is the one registry of the SP2_* environment variables: every name that non-test code or a script
names is registered with its meaning, and every registered name is still named. Tests may read names the registry leaves out. The shell tools of hw-console
(hwc/ops/sh) read a knob as `hwc_env KEY` (HWC_KEY, else <PREFIX>_KEY; this project's prefix is SP2), so those keys name SP2_<KEY> with no
SP2_ text in the tool.
"""

from __future__ import annotations

import re
import subprocess
from pathlib import Path

from core.envvars import REGISTRY
from hwc import ops

ROOT = Path(__file__).resolve().parent.parent
SCANNED = (
    "*.py",
    "*.sh",
    "*.mjs",
    "*.js",
    "*.in",
    "*.command",
    "*.yml",
    "tools/hooks/*",
)  # code, scripts, launchd templates, CI, git hooks
SELECTED_BY = (
    "*.py",
    "*.sh",
    "*.mjs",
    "*.js",
    "*.in",
    "*.command",
    "*.yml",
    "tools/hooks/*",
)  # = SCANNED, written out: source/affected.py reads a literal
EXCLUDED = (":!tests/", ":!docs/", ":!core/envvars.py")  # the registry's own keys are the names, not uses
NAME = re.compile(r"\bSP2_[A-Z0-9_]*[A-Z0-9]\b")  # no trailing _: a prefix such as SP2_PLAT_ is not a name


def scanned_files() -> list[str]:
    out = subprocess.run(
        ["git", "ls-files", "-z", "--", *SCANNED, *EXCLUDED], cwd=ROOT, capture_output=True, text=True, check=True
    ).stdout
    return [f for f in out.split("\0") if f]


KNOB = re.compile(r"\bhwc_env ([A-Z][A-Z0-9_]*)")


def hwc_knobs() -> dict[str, set[str]]:
    """Each SP2_<KEY> the installed hwc's shell tools read as a knob (`hwc_env KEY`) -> the tools."""
    names: dict[str, set[str]] = {}
    for f in sorted(ops.SH.glob("*.sh")):
        for key in KNOB.findall(f.read_text()):
            names.setdefault(f"SP2_{key}", set()).add(f"hwc/ops/sh/{f.name}")
    return names


def used() -> dict[str, set[str]]:
    """Each SP2_* name in non-test code and scripts (and the knobs of hwc's shell tools) -> the files that name it."""
    names: dict[str, set[str]] = {k: set(v) for k, v in hwc_knobs().items()}
    for f in scanned_files():
        for name in NAME.findall((ROOT / f).read_text(errors="replace")):
            names.setdefault(name, set()).add(f)
    return names


def test_scan_sees_the_tree() -> None:
    """A glob that matches nothing guards nothing: the scan finds names the tree is known to read."""
    assert {"SP2_STATE_DIR", "SP2_LANE_MAIN", "SP2_PLACE"} <= set(used())


def test_every_used_name_is_registered() -> None:
    missing = {n: sorted(fs) for n, fs in used().items() if n not in REGISTRY}
    assert not missing, f"unregistered SP2_* names (add them to core/envvars.py with their meaning): {missing}"


def test_every_registered_name_is_used() -> None:
    unused = sorted(set(REGISTRY) - set(used()))
    assert not unused, f"registered but named by no non-test file (drop them from core/envvars.py): {unused}"


def test_entries_are_names_with_one_line_meanings() -> None:
    bad = [n for n, m in REGISTRY.items() if not NAME.fullmatch(n) or not m.strip() or "\n" in m]
    assert not bad, bad


def test_selected_by_is_what_is_scanned() -> None:
    """source/affected.py reads SELECTED_BY as a literal, so it is written out; it must stay the scanned globs."""
    assert SELECTED_BY == SCANNED
