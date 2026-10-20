"""Smoke test: every Python module of the repo's packages imports.

A module nobody imports can rot unseen (catching/tilt.py imported a deleted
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
import pkgutil
import subprocess
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parent.parent
SELECTED_BY = ("*.py",)  # every module: source/affected.py selects this for any Python change
PACKAGES = ("balance", "bench", "catching", "design", "host", "ident", "mech", "returning", "source", "space", "twin")
NOT_PACKAGES = ("tests", "tools")  # tracked .py files outside PACKAGES: pytest's own; tools/ scripts run by path (clouddash's sampler on the box)

# module -> (text its ImportError must carry, why). Each entry is a debt: delete it when fixed.
KNOWN_BROKEN: dict[str, tuple[str, str]] = {}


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
    out = subprocess.run(["git", "ls-files", "*.py"], cwd=ROOT, capture_output=True, text=True, check=True).stdout
    return [Path(f) for f in out.splitlines() if (ROOT / f).is_file()]


@pytest.fixture(autouse=True)
def _headless_plots(monkeypatch: pytest.MonkeyPatch) -> None:
    """The plotting modules import matplotlib: no display, so no GUI backend to open."""
    monkeypatch.setenv("MPLBACKEND", "Agg")


@pytest.mark.parametrize("name", modules())
def test_imports(name: str) -> None:
    if is_main(name):
        ast.parse((ROOT / (name.replace(".", "/") + ".py")).read_text(), name)
    elif name in KNOWN_BROKEN:
        missing, why = KNOWN_BROKEN[name]
        try:
            importlib.import_module(name)
        except ImportError as e:  # any other exception is a different breakage: it fails the test
            assert missing in str(e), f"{name} fails to import for another reason than the listed one ({missing!r}): {e}"
            pytest.xfail(why)
        pytest.fail(f"{name} imports now: drop it from KNOWN_BROKEN")
    else:
        importlib.import_module(name)


def test_every_tracked_module_is_walked() -> None:
    """The walk misses a directory without __init__.py, or a package it could not enter: nothing tracked may escape."""
    walked = set(modules())
    files = tracked_py()
    tops = {f.parts[0] for f in files} - set(NOT_PACKAGES)
    assert tops == set(PACKAGES), f"tracked .py outside PACKAGES (add the package) or a listed package without any: {sorted(tops ^ set(PACKAGES))}"
    missed = []
    for f in files:
        if f.parts[0] in NOT_PACKAGES:
            continue
        parts = f.with_suffix("").parts
        name = ".".join(parts[:-1] if parts[-1] == "__init__" else parts)
        if name not in walked:
            missed.append(name)
    assert not missed, f"tracked modules the walk did not find (a directory without __init__.py?): {missed}"


def test_known_broken_is_current() -> None:
    """An entry for a module that is gone (renamed, deleted) would excuse nothing: it must name a walked module."""
    stale = sorted(set(KNOWN_BROKEN) - set(modules()))
    assert not stale, f"KNOWN_BROKEN names modules that do not exist: {stale}"
