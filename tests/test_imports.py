"""Smoke test: every Python module of the repo's packages imports.

A module nobody imports can rot unseen (one such module imported a deleted
module and called deleted methods for weeks: nothing imported it). This only
imports; it runs nothing. A `__main__` module is the command line itself and
runs it on import (space/__main__.py exits through sys.exit), so it is only
parsed; every other module must be import-safe, and all of them are.

Modules import in this process, in the order pytest gives: a circular import
that only works after another module was imported first is not found here.
"""

from __future__ import annotations

import ast
import importlib
import importlib.util
import pkgutil
from pathlib import Path

import pytest

from tests.helpers import tracked

ROOT = Path(__file__).resolve().parent.parent
SELECTED_BY = ("*.py",)  # every module: source/affected.py selects this for any Python change
PACKAGES = (
    "assets",
    "bench",
    "control",
    "core",
    "estimates",
    "evals",
    "hw",
    "plant",
    "host",
    "ident",
    "kin",
    "mech",
    "source",
    "space",
    "twin",
    "vision",
)
OPT_IN: dict[str, str] = {}  # pyproject's opt-in `rl` group: parsed where it is not installed
NOT_PACKAGES = (
    "tests",
    "tools",
    "firmware",
    "design",
    "docs",
    "conftest.py",
)  # tracked .py files outside PACKAGES: pytest's own (tests/; the root conftest.py, which carries the jobdesk gate and pytest loads from the checkout root, is no package module); tools/ and design/ scripts run by path; docs/process/*.raw/ keeps the script that made a raw record, run by path; firmware/g474/extra.py is a PlatformIO SCons script (needs its Import)
RECORDS = (
    "bench/results",
)  # a dated record directory keeps the script that made it, run by path (a hyphenated date is no module name), as docs/process/*.raw/ does


def _walk_failed(name: str) -> None:
    # Called from walk_packages' except block: re-raise. By default it skips the subtree of a
    # package that does not import (an ImportError) and its modules would never be tried.
    raise


def modules() -> list[str]:
    names = []
    for pkg in PACKAGES:
        assert (ROOT / pkg / "__init__.py").is_file(), f"{pkg} is not a package any more: update PACKAGES"
        names.append(pkg)
        names += [m.name for m in pkgutil.walk_packages([str(ROOT / pkg)], prefix=f"{pkg}.", onerror=_walk_failed)]
    return sorted(names)  # xdist: every worker must collect the same ids in the same order


def is_main(name: str) -> bool:
    return name.rsplit(".", 1)[-1] == "__main__"


def tracked_py() -> list[Path]:
    return [Path(f) for f in tracked(".py")]


@pytest.fixture(autouse=True)
def _headless_plots(monkeypatch: pytest.MonkeyPatch) -> None:
    """The plotting modules import matplotlib: no display, so no GUI backend to open."""
    monkeypatch.setenv("MPLBACKEND", "Agg")


@pytest.mark.parametrize("name", modules())
def test_imports(name: str) -> None:
    if is_main(name) or (name in OPT_IN and importlib.util.find_spec(OPT_IN[name]) is None):
        ast.parse((ROOT / (name.replace(".", "/") + ".py")).read_text(), name)
    else:
        importlib.import_module(name)


def test_every_tracked_module_is_walked() -> None:
    """The walk misses a directory without package __init__ file, or a package it could not enter: nothing tracked may escape."""
    walked = set(modules())
    files = tracked_py()
    tops = {f.parts[0] for f in files} - set(NOT_PACKAGES)
    assert tops == set(PACKAGES), (
        f"tracked .py outside PACKAGES (add the package) or a listed package without any: {sorted(tops ^ set(PACKAGES))}"
    )
    missed = []
    for f in files:
        if f.parts[0] in NOT_PACKAGES or any(f.as_posix().startswith(r + "/") for r in RECORDS):
            continue
        parts = f.with_suffix("").parts
        name = ".".join(parts[:-1] if parts[-1] == "__init__" else parts)
        if name not in walked:
            missed.append(name)
    assert not missed, f"tracked modules the walk did not find (a directory without __init__.py?): {missed}"
