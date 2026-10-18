"""Result cache shared by every study (design/method/cache.mjs, ported):
content-addressed, append-only. The engine fingerprint hashes what an
evaluation depends on — the built twin (web/assets) and the evaluator's own
source — so a rebuild or a code change starts a fresh file instead of
reusing stale results. Entries are keyed by (kind, design, fidelity): a ray,
a home check, a stiffness or a full-model result.
design/out/method-cache/py-<fingerprint>.jsonl (the JS's were <fingerprint>.jsonl)
"""

from __future__ import annotations

import ast
import hashlib
import json
from pathlib import Path

MISSING = object()  # get(key, MISSING): told apart from a cached null

ROOT = Path(__file__).resolve().parents[2]
KEYS_ONLY = ["design/method/spec.py"]  # shapes cache keys, no cached value
ASSETS = ["web/assets/model.glb", "web/assets/catalog.json", "web/assets/rig.json", "web/assets/joint_limits.json",
          "web/assets/servo.json", "web/sim/materials.json", "uv.lock"]


ROOTS = ("design/method/worker.py", "design/method/evaluator.py")  # the workers, and what the evaluator caches (as the JS's SOURCES)


def imports(roots=ROOTS) -> set[str]:
    """This repo's modules `roots` import (and themselves), transitively (at any depth of the
    code: the worker imports where it uses), by reading their source."""
    seen, todo = set(), list(roots)
    while todo:
        f = todo.pop()
        if f in seen or not (ROOT / f).exists():
            continue
        seen.add(f)
        tree, pkg = ast.parse((ROOT / f).read_text()), Path(f).parent
        for node in ast.walk(tree):
            if isinstance(node, ast.ImportFrom):
                base = pkg
                for _ in range(node.level - 1):
                    base = base.parent
                mod = ".".join([*(base.parts if node.level else ()), *(node.module or "").split(".")]).strip(".")
                names = [mod] + [f"{mod}.{a.name}" for a in node.names]
            elif isinstance(node, ast.Import):
                names = [a.name for a in node.names]
            else:
                continue
            for m in names:
                for cand in (m.replace(".", "/") + ".py", m.replace(".", "/") + "/__init__.py"):
                    if (ROOT / cand).exists():
                        todo.append(cand)
    return seen


def sources() -> list[str]:
    """Every file an evaluation result depends on: the assets and the Python
    the workers and the evaluator import from this repo, but KEYS_ONLY."""
    return ASSETS + sorted(imports() - set(KEYS_ONLY))


def fingerprint(files=None) -> str:
    h = hashlib.sha256()
    for f in files or sources():
        p = ROOT / f
        if not p.exists():
            raise FileNotFoundError(f"{f}: missing (run `npm run assets`?)")
        h.update(f.encode())
        h.update(p.read_bytes())
    return h.hexdigest()[:16]


class Cache:
    """dict-backed store mirrored to a JSONL file; key: any JSON-able value."""

    def __init__(self, fp: str | None = None, folder: Path = ROOT / "design" / "out" / "method-cache"):
        self.fp = fp or fingerprint()
        folder.mkdir(parents=True, exist_ok=True)
        self.file, self._map = folder / f"py-{self.fp}.jsonl", {}
        if self.file.exists():
            text = self.file.read_text()
            for line in text.split("\n"):
                if not line:
                    continue
                try:
                    e = json.loads(line)
                    self._map[e["k"]] = e["v"]
                except (json.JSONDecodeError, KeyError):
                    pass  # a torn last line from an interrupted run
            if text and not text.endswith("\n"):
                with self.file.open("a") as f:
                    f.write("\n")  # the next entry on a line of its own
        self._out = self.file.open("a")

    @staticmethod
    def _id(key) -> str:
        return json.dumps(key, separators=(",", ":"), default=_plain)

    def size(self) -> int:
        return len(self._map)

    def get(self, key, default=None):
        return self._map.get(self._id(key), default)

    def set(self, key, v):
        k = self._id(key)
        self._map[k] = v
        self._out.write(json.dumps({"k": k, "v": v}, separators=(",", ":"), default=_plain) + "\n")
        self._out.flush()


def _plain(o):
    """numpy scalars and arrays as JSON values."""
    if hasattr(o, "tolist"):
        return o.tolist()
    raise TypeError(f"not JSON: {type(o).__name__}")
