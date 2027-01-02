"""Where each generated asset came from: provenance JSON (generated in web/assets/), one entry
per product, written by its producer as it writes the product —

    {"producer", "rerun", "commit" (git describe --dirty), "roots",
     "code" (the hash of the producer's import closure, source/closure.py),
     "inputs" {repo path: content hash}, "terms" {the constants it depends on},
     "platform" (source/float_env.py key(): where it was made; informational, never part of staleness)}

Readers `check` a product before use: inputs or terms that differ from now
refuse it (stale for certain). A code difference does not: the closures run
to 20–40 files, and an output-neutral edit there must not throw away an hour
of motion space — an intended change of output bumps a term instead (as
space/space.py SEARCH does). `uv run python -m source.provenance` lists every
product's state, code drift included. A product without an entry (made
before provenance, 2026-10-19) is taken as it is; its next run records one.
The products themselves are not touched: their bits stay the producers'.

An input's hash is what a producer reads of it: a C source without its comments ("c1:<hash>"; a comment-only firmware
commit restaled delivery JSON, an hour on felix); a JSON file's data without its DOC_KEYS ("note": prose no
producer reads, tests/test_provenance.py), recorded "j1:<hash>"; any other file's bytes. So a reworded note
stales nothing (7685960b reworded cad/plate_design.json's and staled every build). A record made before
(a bare hash: the JSON file's bytes) holds while the bytes do; `--upgrade` rewrites such a record to j1 when
the bytes still match (the same content, re-expressed), so the note can then change freely.

    build              twin/build.py: the STEPs, cad/plate_design.json, twin/materials.json;
                       plant/plant.py Plant refuses it stale (masses built from other materials)
    display GLB  twin/display.py: the render model (model GLB) made small for the pages, and its preview; its input is model GLB, its terms
                       twin/displayterms.py (source/assetsfresh.py display_check)
    joint_limits JSON  space/__main__.py limits: terms space/terms.py limits_terms() (ZONE, SLACK, CLEAR,
                       STEP, TOL); space/limits_load.py refuses it swept under others (Limits checks the geometry: its signatures)
    delivery JSON      host/session/delivery.py measures; host/machine/timing.py timing() is its terms, checked by
                       source/assetsfresh.py delivery_check()
"""

from __future__ import annotations

import fcntl
import hashlib
import json
import os
import re
import subprocess
import sys
from functools import cache
from pathlib import Path
from typing import Any

from . import closure
from . import float_env
from core import paths
import hwc
from hwc.ops import durable
from core.rig import physics

ROOT = closure.ROOT
PATH = paths.ASSETS / "provenance.json"


@cache
def _sha(path: str, mtime_ns: int, size: int) -> str:
    h = hashlib.sha256()
    with open(path, "rb") as f:
        for block in iter(lambda: f.read(1 << 20), b""):
            h.update(block)
    return h.hexdigest()[:16]


def sha(path: Path) -> str | None:
    """A file's content hash (16 hex; None: missing), kept while its mtime and size hold."""
    try:
        st = Path(path).stat()
    except FileNotFoundError:
        return None
    return _sha(str(Path(path).resolve()), st.st_mtime_ns, st.st_size)


DOC_KEYS = frozenset({"note"})  # a JSON input's prose: in no hash
SEMANTIC = "j1:"  # a JSON input's hash over its data without DOC_KEYS (canonical: sorted keys, no spaces)


def _strip(x):
    if isinstance(x, dict):
        return {k: _strip(v) for k, v in x.items() if k not in DOC_KEYS}
    return [_strip(v) for v in x] if isinstance(x, list) else x


@cache
def _data(path: str, raw: str) -> str:  # (raw: the bytes' hash, the cache key that follows an edit)
    data = json.loads(Path(path).read_text())
    if Path(path).name == "rig.json":
        data = physics(data)  # (#948)
    doc = json.dumps(_strip(data), sort_keys=True, separators=(",", ":"))
    return SEMANTIC + hashlib.sha256(doc.encode()).hexdigest()[:16]


C_SEMANTIC = (
    "c1:"  # a C source's hash without its comments (each replaced by a space, as C's phase 3 does) or trailing blanks
)
_C_TOKENS = re.compile(r'"(?:\\.|[^"\\\n])*"|\'(?:\\.|[^\'\\\n])*\'|/\*.*?\*/|//[^\n]*', re.S)


def strip_c(text: str) -> str:
    """C source without its comments: string and character literals kept, each comment one space; trailing blanks and
    blank lines dropped (neither changes what compiles)."""
    out = _C_TOKENS.sub(lambda t: t.group() if t.group()[0] in "\"'" else " ", text)
    return "\n".join(line.rstrip() for line in out.splitlines() if line.strip())


def code_token(path: Path) -> str:
    """A C source's content as the compiler reads it: no comments, no spacing, no name (a moved file is the same code)."""
    said = "\n".join(" ".join(line.split()) for line in strip_c(Path(path).read_text()).splitlines())
    return hashlib.sha256(said.encode()).hexdigest()[:16]


@cache
def _code(path: str, raw: str) -> str:  # (raw: the bytes' hash, the cache key that follows an edit)
    return C_SEMANTIC + hashlib.sha256(strip_c(Path(path).read_text()).encode()).hexdigest()[:16]


def content(path: Path) -> str | None:
    """What a producer depends on in an input (None: missing): a JSON file's data without its prose (the rig's: as the
    physics reads it, core/rig.py), a C source without its comments, else its bytes."""
    raw = sha(path)
    suffix = Path(path).suffix
    if raw is None or suffix not in (".json", ".c", ".h"):
        return raw
    return (_data if suffix == ".json" else _code)(str(Path(path).resolve()), raw)


BUILT_DIRS = (
    "web/assets/",
    "cad/out/",
)  # built products: an input under these is read from the checkout whose products are judged


def _judged_root(path: Path | None) -> Path | None:
    """The checkout a product file belongs to, when it sits in <checkout>/web/assets (None: a path elsewhere, read against this checkout).
    A peer's copy staged as <stage>/web/assets is judged by its own <stage>/web/assets and <stage>/cad/out (#166)."""
    a = _at(path).absolute().parent
    return a.parents[1] if a.name == "assets" and a.parent.name == "web" else None


def _holds(name: str, was: str | None, root: Path | None = None) -> bool:
    """`name`'s recorded hash still describes it: an older JSON record (no j1: prefix) by the bytes, any other by content. A built
    input (BUILT_DIRS) is read under `root` (the judged checkout), a source under this checkout."""
    p = _path(name, root if root is not None and name.startswith(BUILT_DIRS) else None)
    if was is not None and name.endswith(".json") and not was.startswith(SEMANTIC):
        return sha(p) == was
    return content(p) == was


HWC = Path(hwc.__file__).resolve().parent
_INSTALLED = "/site-packages/"


def _name(path) -> str:
    """Repo-relative where it can be (a worktree's copy reads as the same input; so does
    web/assets linked to another checkout's: the name is the path's, not the link's target). A file of the installed hwc
    is hwc/<file>: its environment's folder changes with every lock, the file does not."""
    p = Path(os.path.normpath(Path(path).absolute()))
    if p.is_relative_to(HWC):
        return p.relative_to(HWC.parent).as_posix()
    if _INSTALLED + "hwc/" in p.as_posix():  # another environment's
        return p.as_posix().rpartition(_INSTALLED)[2]
    return p.relative_to(ROOT).as_posix() if p.is_relative_to(ROOT) else str(p.resolve())


def _path(f, root: Path | None = None) -> Path:
    """A file as given, or a recorded repo-relative name, under `root` (default: this checkout); hwc's, from the hwc installed here."""
    p = Path(f)
    if p.parts[0] == "hwc":
        return HWC.parent / p
    return p if p.is_absolute() else (ROOT if root is None else root) / p


def digests(files, raw: bool = False) -> dict:
    """{repo-relative name: content hash} of each file (a path, or a name as recorded); `raw`: the bytes' hash even for
    JSON (a term that pins generated files bit for bit: host/session/delivery.py timing)."""
    return {_name(_path(f)): (sha if raw else content)(_path(f)) for f in files}


def code(roots) -> str:
    """The hash of the repo files `roots` (repo-relative) import, transitively."""
    return closure.fingerprint(sorted(closure.imports(list(roots))))


def commit() -> str | None:
    try:
        out = subprocess.run(
            ["git", "-C", str(ROOT), "describe", "--always", "--dirty", "--abbrev=12"],
            capture_output=True,
            text=True,
            timeout=20,
        )
    except (OSError, subprocess.SubprocessError):
        return None
    return out.stdout.strip() or None


def _plain(x):
    return json.loads(json.dumps(x))


def _at(path) -> Path:
    return PATH if path is None else Path(path)  # the module's PATH as it is now (tests move it)


def read(path: Path | None = None) -> dict:
    try:
        return json.loads(_at(path).read_text())
    except FileNotFoundError:
        return {}


def _save(path: Path, doc: dict) -> None:
    """Write `doc` by rename (the caller holds the lock)."""
    durable.replace_file(
        path, (json.dumps(doc, indent=1, sort_keys=True) + "\n").encode(), fullsync=False
    )  # a build product's record


def record(product: str, producer: str, rerun: str, roots, inputs, terms=None, path: Path | None = None) -> dict:
    """Record `product` as made now by `producer` (`rerun`: the command that
    remakes it) from `inputs` (files) under `terms`; written under a lock, by
    rename (producers in parallel each keep their own entry)."""
    entry = {
        "producer": producer,
        "rerun": rerun,
        "commit": commit(),
        "roots": sorted(roots),
        "code": code(roots),
        "inputs": digests(inputs),
        "terms": _plain(terms or {}),
        "platform": float_env.key(),
    }
    path = _at(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    with open(path.with_name(f".{path.stem}.lock"), "w") as lock:
        fcntl.flock(lock, fcntl.LOCK_EX)
        doc = read(path)
        doc[product] = entry
        _save(path, doc)
    return entry


def stale(product: str, inputs=None, terms=None, path: Path | None = None) -> list[str]:
    """What differs from `product`'s record now: input files, then terms (by
    key); nothing for a product without one. `inputs` None: the recorded ones."""
    entry = read(path).get(product)
    if entry is None:
        return []
    was = {_name(f) if _INSTALLED in f else f: h for f, h in entry["inputs"].items()}
    names = set(was) if inputs is None else {_name(_path(f)) for f in inputs}
    root = _judged_root(path)
    out = [f for f in sorted(names | set(was)) if f not in names or not _holds(f, was.get(f), root)]
    if terms is not None:
        t, w = _plain(terms), entry["terms"]
        out += [f"term {k}" for k in sorted(set(t) | set(w)) if t.get(k) != w.get(k)]
    return out


def check(product: str, inputs=None, terms=None, path: Path | None = None) -> None:
    """Refuse a stale `product` (RuntimeError: what changed, the command that remakes it)."""
    if changed := stale(product, inputs, terms, path):
        entry = read(path)[product]
        raise RuntimeError(
            f"{_at(path).parent.name}/{product} is stale ({', '.join(changed)} changed since {entry['commit']} made it): run `{entry['rerun']}`"
        )


def upgrade(path: Path | None = None) -> list[str]:
    """Rewrite older JSON input records (the bytes' hash) to j1 where the bytes still match; a record that no longer
    matches is left as it is (stale stays stale). Returns "product: input" for each rewritten one. The inputs are read
    from the checkout that holds `path` (<checkout>/web/assets/provenance.json), not the one this code runs from: run
    it before that checkout moves to a new commit, and only where the code that reads the file knows j1 (a running
    deploy on older code would read j1 as stale)."""
    path = _at(path).absolute()
    root = path.parents[2] if path.parent.name == "assets" and path.parent.parent.name == "web" else ROOT
    done = []
    with open(path.with_name(f".{path.stem}.lock"), "w") as lock:
        fcntl.flock(lock, fcntl.LOCK_EX)
        doc = read(path)
        for product, entry in sorted(doc.items()):
            for name, was in sorted(entry["inputs"].items()):
                if name.endswith(".json") and was and not was.startswith(SEMANTIC) and sha(_path(name, root)) == was:
                    entry["inputs"][name] = content(_path(name, root))
                    done.append(f"{product}: {name}")
        if done:
            _save(path, doc)
    return done


TERMS = {  # product -> "module:function" giving its terms now: the module that owns them, imported where they are asked for
    "joint_limits.json": "space.terms:limits_terms",
    "delivery.json": "host.machine.timing:timing",
    "ball_lag.json": "host.machine.balllag:lag_terms",  # the fit's protocol, balls and drive (host/session/balllag.py)
    "clearance.npz": "space.clearstamp:clearance_terms",  # the code its tables were made by (#216)
    "build": "twin.buildterms:build_terms",  # the build code's VERSION (#336)
    "model_display.glb": "twin.displayterms:display_terms",  # the display model's bounds and maker (#488)
}


ASSET_TERMS = frozenset(
    {"delivery.json"}
)  # terms that read the product's own built inputs: taken from the directory judged (`assets`)


def terms_now(product: str, assets: Path | None = None) -> dict[str, Any] | None:
    """The terms `product` depends on now (TERMS), or None when it has none. `assets`: the built assets directory a product's own inputs
    are read from (ASSET_TERMS): a peer's copy is judged by its own files, not this checkout's."""
    if product not in TERMS:
        return None
    mod, fn = TERMS[product].split(":")
    f = getattr(__import__(mod, fromlist=[fn]), fn)
    if product in ASSET_TERMS and assets is not None:
        return f(Path(assets))
    return f()


def report(path: Path | None = None) -> list[str]:
    out = []
    for product, entry in sorted(read(path).items()):
        changed = stale(product, None, terms_now(product, _at(path).parent), path)
        drift = code(entry["roots"]) != entry["code"]
        state = "stale: " + ", ".join(changed) if changed else "fresh"
        out.append(
            f"{product:18s} {state}{'; code changed since' if drift else ''} {entry['commit']} ({entry['producer']}; `{entry['rerun']}`)"
        )
    return out


def stale_lines(lines: list[str]) -> list[str]:
    """report()'s lines that say a product is stale (the others say `fresh`): the one reading of the report's format."""
    return [ln for ln in lines if " stale: " in ln]


if __name__ == "__main__":  # uv run python -m source.provenance [--upgrade] [provenance JSON]
    args = sys.argv[1:]
    if args[:1] == ["--upgrade"]:
        print("\n".join(upgrade(Path(args[1]) if len(args) > 1 else None)) or "nothing to upgrade")
    else:
        print("\n".join(report(Path(args[0]) if args else None)) or "no provenance recorded")
