"""A pyproject.toml / uv.lock diff that only adds the hwc dependency (the shared browser toolset, pinned by git rev) is
not a change to every test: every other entry of both files is as it was, and the new lock packages are hwc's own
requirements. `narrow` takes the changed files and, then, drops the two files and names HWC_DEP instead, which the
test files that use hwc declare (SELECTED_BY = ("hwc-dependency",), source/affected.py). Any other change to either
file (or to tests/conftest.py) is left global."""

from __future__ import annotations

import re
import subprocess
import tomllib
from pathlib import Path

HWC_DEP = "hwc-dependency"  # a pseudo path: what changed, for SELECTED_BY
FILES = ("pyproject.toml", "uv.lock")


def _name(dep) -> str:
    return re.split(r"[ <>=!~;\[]", dep if isinstance(dep, str) else dep["name"], maxsplit=1)[0]


def _without_hwc_pyproject(d: dict) -> None:
    d["project"]["dependencies"] = [x for x in d["project"]["dependencies"] if _name(x) != "hwc"]
    tool = d.get("tool", {})
    tool.get("uv", {}).get("sources", {}).pop("hwc", None)
    for path in (("uv", "sources"), ("uv",)):  # what is left empty is as if it were never there
        parent = tool
        for key in path[:-1]:
            parent = parent.get(key, {})
        if not parent.get(path[-1], True):
            del parent[path[-1]]
    if not tool:
        d.pop("tool", None)


def _without_hwc_lock(d: dict) -> dict:
    packages = {p["name"]: p for p in d["package"]}
    packages.pop("hwc", None)
    for p in packages.values():
        p["dependencies"] = [x for x in p.get("dependencies", []) if x["name"] != "hwc"]
        if (reqs := p.get("metadata", {}).get("requires-dist")) is not None:
            p["metadata"]["requires-dist"] = [x for x in reqs if x["name"] != "hwc"]
    return packages


def _only_hwc(root: Path, ref: str, f: str) -> bool:
    shown = subprocess.run(["git", "show", f"{ref}:{f}"], cwd=root, capture_output=True, text=True)
    if shown.returncode or not (root / f).is_file():
        return False
    old, new = tomllib.loads(shown.stdout), tomllib.loads((root / f).read_text())
    if f == "pyproject.toml":
        _without_hwc_pyproject(old)
        _without_hwc_pyproject(new)
        return old == new
    o, n = _without_hwc_lock(old), _without_hwc_lock(new)
    return all(n.get(k) == v for k, v in o.items())


def narrow(root: Path, base: str, changed: set[str]) -> set[str]:
    """`changed` (repo paths, deleted ones too) with the hwc-only diff of pyproject.toml / uv.lock turned into HWC_DEP."""
    hit = changed & set(FILES)
    if not hit or "tests/conftest.py" in changed or not all(_only_hwc(root, base.split("..")[0], f) for f in hit):
        return changed
    return (changed - set(FILES)) | {HWC_DEP}
