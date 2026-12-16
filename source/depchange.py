"""What a pyproject.toml / uv.lock change can affect, read from the two files' contents (source/affected.py `select`).

A dependency change is not a change to every test. The lock's package set is diffed between the base and now: a package
added, removed, or moved to another version or source is changed; the tests that import it (its top-level import
name, `IMPORT_NAMES` where the distribution is named otherwise: opencv-python-headless -> cv2) are the ones it can break.
`PATHS` adds repo files a package is known to shape without an import (hwc, the shared viewer: web/*.js). The same for
a requirement or a `[tool.uv.sources]` pin that pyproject.toml itself changed.

The rest of pyproject.toml is read by section: LINT (ruff, pyright, vulture, the project's name and version) selects only
the SMOKE tests (and the tests that name the file, as for any file); a dependency section is the lock's business, above;
everything else (pytest's markers and addopts, requires-python, uv's own settings, a section this module does not know)
and a changed lock header (requires-python, resolution markers) selects every test, as does a missing file. Deterministic:
the same two texts give the same answer (the installed distributions only add import names to the table).
"""

from __future__ import annotations

import fnmatch
import importlib.metadata as md
import json
import re
import tomllib
from collections.abc import Mapping
from dataclasses import dataclass, field
from functools import cache

from .repoindex import PKG

FILES = ("pyproject.toml", "uv.lock")
SMOKE = (
    "tests/test_repo_rules.py",
)  # what a change to a lint or type-check setting runs, besides the tests that name the file
IMPORT_NAMES = {
    "opencv-python": ("cv2",),
    "opencv-python-headless": ("cv2",),
    "opencv-contrib-python": ("cv2",),
    "opencv-contrib-python-headless": ("cv2",),
    "pillow": ("PIL",),
    "pyyaml": ("yaml",),
    "scikit-learn": ("sklearn",),
    "cadquery-ocp": ("OCP",),
    "cadquery-ocp-novtk": ("OCP",),
    "pyserial": ("serial",),
    "pytest-xdist": ("xdist",),
    "python-dateutil": ("dateutil",),
    "protobuf": ("google",),
    "msgpack-python": ("msgpack",),
}
PATHS = {
    "hwc": ("web/*.js", "web/*.mjs", "web/*.html", "deploy/*.sh", "tools/*.sh")
}  # fnmatch ('*' crosses '/'): files a package shapes with no import of it
DECLARED = {
    "hwc": "hwc-dependency"
}  # a pseudo path a test file names in SELECTED_BY = (…) to be selected by that package's change
DEPENDENCY = (
    ("project", "dependencies"),
    ("project", "optional-dependencies"),
    ("dependency-groups",),
    ("tool", "uv", "sources"),
    ("tool", "uv", "dev-dependencies"),
    ("tool", "uv", "override-dependencies"),
    ("tool", "uv", "constraint-dependencies"),
)
LINT = (
    ("tool", "ruff"),
    ("tool", "basedpyright"),
    ("tool", "pyright"),
    ("tool", "vulture"),
    ("project", "name"),
    ("project", "version"),
    ("project", "description"),
)
LOCK_FORMAT = ("package", "version", "revision")  # the other top-level keys of uv.lock are the resolution's own
MISSING = object()


@dataclass(frozen=True)
class Impact:
    everything: bool = False  # every test
    smoke: bool = False  # the SMOKE tests
    packages: frozenset[str] = field(default_factory=frozenset)  # distribution names (normalized) that changed

    def touched(self, repo_files) -> set[str]:
        """The pseudo and repo paths these packages change: PKG + each import name, DECLARED's, and PATHS' files."""
        out = {PKG + n for p in self.packages for n in import_names(p)} | {
            DECLARED[p] for p in self.packages if p in DECLARED
        }
        return out | {f for p in self.packages for g in PATHS.get(p, ()) for f in repo_files if fnmatch.fnmatch(f, g)}


def norm(name: str) -> str:
    return re.sub(r"[-_.]+", "-", name).lower()


@cache
def _installed() -> dict[str, frozenset[str]]:
    out: dict[str, set[str]] = {}
    for top, dists in md.packages_distributions().items():
        for d in dists:
            out.setdefault(norm(d), set()).add(top)
    return {d: frozenset(v) for d, v in out.items()}


def import_names(dist: str) -> frozenset[str]:
    """The top-level names `import` can reach distribution `dist` by: the table, what is installed, the name itself."""
    d = norm(dist)
    return frozenset(IMPORT_NAMES.get(d, ())) | _installed().get(d, frozenset()) | {d.replace("-", "_")}


def lock_packages(text: str) -> tuple[dict[str, tuple[str, str]], dict]:
    """({normalized name: (version, source)} without the project itself, the lock's other top-level keys)."""
    doc = tomllib.loads(text)
    pkgs = {
        norm(p["name"]): (p.get("version", ""), json.dumps(p.get("source"), sort_keys=True))
        for p in doc.get("package", [])
        if "virtual" not in p.get("source", {})
    }
    return pkgs, {k: v for k, v in doc.items() if k not in LOCK_FORMAT}


def _requirements(doc: dict) -> set[tuple[str, str, str]]:
    """(where, distribution name, requirement string) of every dependency pyproject.toml declares; a uv source as
    ("source", name, its table)."""
    proj, uv = doc.get("project", {}), doc.get("tool", {}).get("uv", {})
    lists = {
        "dependencies": proj.get("dependencies", []),
        **{f"extra:{k}": v for k, v in proj.get("optional-dependencies", {}).items()},
        **{f"group:{k}": v for k, v in doc.get("dependency-groups", {}).items()},
        **{k: uv.get(k, []) for k in ("dev-dependencies", "override-dependencies", "constraint-dependencies")},
    }
    out = {
        (where, norm(m.group()), r)
        for where, reqs in lists.items()
        for r in reqs
        if isinstance(r, str) and (m := re.match(r"[A-Za-z0-9][A-Za-z0-9._-]*", r))
    }
    return out | {("source", norm(k), json.dumps(v, sort_keys=True)) for k, v in uv.get("sources", {}).items()}


def _delta(a, b, path=()):
    """The key paths at which two parsed TOML values differ (the first level where one side is missing or not a table)."""
    if isinstance(a, dict) and isinstance(b, dict):
        for k in a.keys() | b.keys():
            yield from _delta(a.get(k, MISSING), b.get(k, MISSING), (*path, k))
    elif a != b:
        yield path


def _under(path: tuple, sections) -> bool:
    return any(path[: len(s)] == s for s in sections)


def _pyproject(old: str, new: str) -> tuple[bool, bool, set[str]]:
    """(everything, smoke, changed distribution names) of a pyproject.toml change."""
    a, b = tomllib.loads(old), tomllib.loads(new)
    paths = list(_delta(a, b))
    everything = any(not _under(p, DEPENDENCY + LINT) for p in paths)
    smoke = any(_under(p, LINT) for p in paths)
    names = {n for _, n, _ in _requirements(a) ^ _requirements(b)}
    return everything, smoke, names


def impact(old: Mapping[str, str | None], new: Mapping[str, str | None]) -> Impact:
    """The effect of pyproject.toml and uv.lock going from the texts in `old` to those in `new` (file name -> text, None: absent)."""
    if any((old.get(f) is None) != (new.get(f) is None) for f in FILES):
        return Impact(everything=True)
    everything, smoke, names = False, False, set()
    if (o := old.get("pyproject.toml")) is not None and (n := new.get("pyproject.toml")) is not None and o != n:
        everything, smoke, names = _pyproject(o, n)
    if (o := old.get("uv.lock")) is not None and (n := new.get("uv.lock")) is not None and o != n:
        (po, ho), (pn, hn) = lock_packages(o), lock_packages(n)
        everything |= ho != hn
        names |= {k for k in po.keys() | pn.keys() if po.get(k) != pn.get(k)}
    return Impact(everything, smoke, frozenset(names))
