"""Per-file facts of a source-scanning rule test, cached by the file's content hash (lint speed, #1022).

A repo-rule test that walks every tracked file re-parses ~1500 files (4 s) and walks them again, every run, though one run
changes a handful. It splits into two halves: `extract(rel, tree) -> fact` (a pure function of one file's text) and the rule that
combines the facts (a few dict operations). `scan` runs the first half only on the files whose bytes it has not seen:

    facts = scan(__file__, tracked(".py"), extract)            # {rel: fact}, JSON-able facts
    assert not rule(facts)                                     # the whole-repo rule, on every file's fact: stale-entry checks too

A warm run and a cold one give the same dict by construction (the cache holds only what `extract` returned for those bytes), so a
rule judges the whole repo either way: `tests/test_scanfacts.py` holds that. The cache is this machine's, shared by every checkout
(one JSON file per extractor), keyed also by the owner module's code: editing the extractor invalidates it, editing an
allow-list the rule reads (named in `data`, which `extract` must not read) does not.

SP2_SCAN_CACHE=off reads and writes nothing; SP2_SCAN_CACHE=<dir> moves it. Deleting the directory costs one cold run.
"""

from __future__ import annotations

import ast
import hashlib
import json
import os
import tempfile
from collections.abc import Callable, Iterable
from pathlib import Path
from typing import Any

ROOT = Path(__file__).resolve().parent.parent


def _dir() -> Path | None:
    v = os.environ.get("SP2_SCAN_CACHE", "")
    return None if v == "off" else Path(v) if v else Path.home() / ".cache" / "sp2-scan"


def code_key(owner: str, data: Iterable[str], extra: str = "") -> str:
    """The owner module's source without the top-level assignments named in `data`: what an extractor may depend on."""
    src = Path(owner).read_text(encoding="utf-8")
    drop = set(data)
    if drop:
        lines = src.splitlines(keepends=True)
        for node in ast.parse(src).body:
            names = [
                t.id
                for t in (
                    node.targets
                    if isinstance(node, ast.Assign)
                    else [node.target]
                    if isinstance(node, ast.AnnAssign)
                    else []
                )
                if isinstance(t, ast.Name)
            ]
            if names and set(names) <= drop and node.end_lineno:
                for i in range(node.lineno - 1, node.end_lineno):
                    lines[i] = ""
        src = "".join(lines)
    return hashlib.sha256((src + "\0" + extra).encode()).hexdigest()[:16]


def _sha(b: bytes) -> str:
    return hashlib.sha256(b).hexdigest()[:20]


def scan(
    owner: str,
    files: Iterable[str],
    extract: Callable[[str, Any], Any],
    *,
    text: bool = False,
    extra: str = "",
    data: Iterable[str] = (),
    root: Path = ROOT,
) -> dict[str, Any]:
    """{rel: extract(rel, ast.parse(source))} for every file (text=True: extract(rel, source), for files that are not Python); `extract` runs only
    on content not cached under this extractor's code (`extra`: whatever else it reads, as a string: a value read from another file)."""
    cache_dir = _dir()
    stem = f"{Path(owner).stem}.{extract.__name__.lstrip('_')}"
    key = code_key(owner, data, extra)
    path = cache_dir / f"{stem}.{key}.json" if cache_dir else None
    stored: dict[str, Any] = {}
    if path is not None and path.is_file():
        try:
            stored = json.loads(path.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            stored = {}
    out: dict[str, Any] = {}
    seen: dict[str, Any] = {}
    for rel in files:
        raw = (root / rel).read_bytes()
        h = _sha(raw)
        if h in stored:
            fact = stored[h]
        else:
            src = raw.decode("utf-8", errors="replace" if text else "strict")
            fact = json.loads(
                json.dumps(extract(rel, src if text else ast.parse(src, filename=rel)))
            )  # (what a warm run reads back: JSON's types)
        seen[h] = fact
        out[rel] = fact
    if (
        cache_dir is not None and path is not None and seen != stored
    ):  # (only what this run's files hold: a deleted or edited file's old entry leaves)
        try:
            cache_dir.mkdir(parents=True, exist_ok=True)
            for old in cache_dir.glob(f"{stem}.*.json"):  # (an older code key of this extractor: dead)
                if old != path:
                    old.unlink(missing_ok=True)
            fd, tmp = tempfile.mkstemp(dir=cache_dir, suffix=".tmp")
            with os.fdopen(fd, "w", encoding="utf-8") as fh:
                json.dump(seen, fh)
            os.replace(tmp, path)
        except OSError:
            pass  # (a read-only home: the run is just cold)
    return out
