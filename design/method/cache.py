"""Result cache shared by every study (design/method/cache.mjs, ported):
content-addressed, append-only. The engine fingerprint hashes what an
evaluation depends on — the built twin (web/assets) and the evaluator's own
source — so a rebuild or a code change starts a fresh file instead of
reusing stale results. Entries are keyed by (kind, design, fidelity): a ray,
a home check, a stiffness or a full-model result.
design/out/method-cache/py-<fingerprint>.jsonl (the JS's were <fingerprint>.jsonl)
"""

from __future__ import annotations

import hashlib
import json
from pathlib import Path

MISSING = object()  # get(key, MISSING): told apart from a cached null

ROOT = Path(__file__).resolve().parents[2]
KEYS_ONLY = ["design/method/spec.py"]  # shapes cache keys, no cached value
ASSETS = ["web/assets/model.glb", "web/assets/catalog.json", "web/assets/rig.json", "web/assets/joint_limits.json",
          "web/assets/servo.json", "web/sim/materials.json", "uv.lock"]


def sources() -> list[str]:
    """Every file an evaluation result depends on: the assets and the Python
    the workers import from this repo (tests/test_method_cache.py checks)."""
    from .worker import MODULES  # noqa: PLC0415 — the worker names its own imports
    return ASSETS + sorted(MODULES)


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
        return json.dumps(key, separators=(",", ":"))

    def size(self) -> int:
        return len(self._map)

    def get(self, key, default=None):
        return self._map.get(self._id(key), default)

    def set(self, key, v):
        k = self._id(key)
        self._map[k] = v
        self._out.write(json.dumps({"k": k, "v": v}, separators=(",", ":")) + "\n")
        self._out.flush()
