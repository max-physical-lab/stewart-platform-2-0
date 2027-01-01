"""The tables a machine measured for itself, shared with every other checkout (tools/products-fetch.sh, `npm run bootstrap`).

A branch that changes the firmware or the ball set makes main's published products stale in one or two small tables only (source/assetsfresh.py
CHEAP: delivery JSON, ball lag JSON); measuring them again takes minutes, on every machine that tests the branch. The first machine that does it
leaves each table here, under a key of what the table was made from: the terms and the inputs its judge compares. So the same table serves every
commit with those inputs, and no other.

    uv run python -m tools.products_made take DIR   # the shared tables DIR lacks, written into DIR (a staged web/assets); the caller judges it
    uv run python -m tools.products_made remake     # this checkout's stale tables measured here, then shared; 1: still refused, with the reasons

Where: one branch of the origin, BRANCH, with no history in common with main: one file per table, about 5 KB packed, so that a clone that
fetches every branch hardly notices. A cloud session may push a branch but neither delete one nor upload a release asset. Every publish is a commit on
top (never forced; a push that lost the race is made again on the new tip), and leaves the KEEP newest tables of each product in its tree. The published
products of main (the release `products`) are neither read nor written here."""

from __future__ import annotations

import hashlib
import json
import subprocess
import sys
from datetime import UTC, datetime
from pathlib import Path

from core import paths
from hwc.ops import durable
from source import assetsfresh, provenance

BRANCH = "cloud/made"
REF = "refs/sp2/made"  # the branch's tip as last fetched, outside refs/remotes: no branch listing shows it
KEEP = 20  # tables kept per product
TRIES = 5  # pushes that may lose the race to another machine's before the table stays here


def _git(root: Path, *args: str, data: bytes | None = None) -> bytes:
    p = subprocess.run(["git", *args], cwd=root, input=data, capture_output=True)
    if p.returncode:
        raise RuntimeError(f"git {args[0]}: {p.stderr.decode(errors='replace').strip()[-300:]}")
    return p.stdout


def now() -> str:
    return datetime.now(UTC).strftime("%Y%m%dT%H%M%SZ")


def tip(root: Path) -> str | None:
    """The branch's newest commit, fetched; None while nobody has published."""
    if not _git(root, "ls-remote", "origin", f"refs/heads/{BRANCH}"):
        return None
    _git(root, "fetch", "-q", "--no-tags", "origin", f"+refs/heads/{BRANCH}:{REF}")
    return _git(root, "rev-parse", REF).decode().strip()


def key(product: str, assets: Path) -> str:
    """What `product` beside `assets` must have been made from to be fresh now: its terms, and the content of its recorded inputs (a built one is
    read beside `assets`, a source in this checkout, as the judge reads them)."""
    root = assets.absolute().parents[1]
    inputs = {
        name: provenance.content((root if name.startswith(provenance.BUILT_DIRS) else paths.ROOT) / name)
        for name in provenance.read(assets / "provenance.json")[product]["inputs"]
    }
    doc = [product, provenance.terms_now(product, assets), inputs]
    return hashlib.sha256(json.dumps(doc, sort_keys=True).encode()).hexdigest()[:24]


def wanted(assets: Path) -> list[str]:
    """The tables beside `assets` that are stale, when they are all that is and each has the record its key is read from; else none."""
    lines = assetsfresh.refusals(assets)
    if not assetsfresh.cheap(lines):
        return []
    records = provenance.read(assets / "provenance.json")
    names = [f"{name.removesuffix('.json')}.json" for name, _, _ in assetsfresh.CHEAP if any(name in x for x in lines)]
    return names if all(name in records for name in names) else []


def packed(table: str, record: dict) -> bytes:
    doc = {"sha256": hashlib.sha256(table.encode()).hexdigest(), "table": table, "record": record}
    return (json.dumps(doc, indent=1, sort_keys=True) + "\n").encode()


def _listed(root: Path, commit: str | None) -> list[str]:
    return _git(root, "ls-tree", "--name-only", commit).decode().split() if commit else []


def take(assets: Path, root: Path = paths.ROOT) -> list[str]:
    """Write into `assets` each stale table that is shared for its inputs, with its record; their names. The judge has the last word."""
    names = wanted(assets)
    commit = tip(root) if names else None
    taken = []
    for product in names:
        k = key(product, assets)
        found = [f for f in _listed(root, commit) if f.startswith(f"{product}-") and f.endswith(f"-{k}")]
        if not found:
            print(f"products-made: no {product} shared for these inputs ({k})", file=sys.stderr)
            continue
        doc = json.loads(_git(root, "show", f"{commit}:{found[-1]}"))
        if hashlib.sha256(doc["table"].encode()).hexdigest() != doc["sha256"]:
            print(f"products-made: {found[-1]} is not what its sha256 names: not taken", file=sys.stderr)
            continue
        records = provenance.read(assets / "provenance.json") | {product: doc["record"]}
        durable.replace_file(assets / product, doc["table"].encode(), fullsync=False)
        durable.replace_file(
            assets / "provenance.json", (json.dumps(records, indent=1, sort_keys=True) + "\n").encode(), fullsync=False
        )
        taken.append(product)
    return taken


def _commit(root: Path, parent: str | None, tables: dict[tuple[str, str], bytes]) -> str | None:
    """A commit on `parent` with `tables` ({(product, key): file}) added and all but the KEEP newest of each product gone; None: it has them all."""
    held = _listed(root, parent)
    new = {f"{p}-{now()}-{k}": b for (p, k), b in tables.items() if not any(f.endswith(f"-{k}") for f in held)}
    if not new:
        return None
    lines = _git(root, "ls-tree", parent).decode().splitlines() if parent else []
    for name, body in new.items():
        blob = _git(root, "hash-object", "-w", "--stdin", data=body).decode().strip()
        lines.append(f"100644 blob {blob}\t{name}")
    by_product: dict[str, list[str]] = {}
    for line in sorted(lines, key=lambda x: x.split("\t")[1]):  # by product, then by time: the name's order
        by_product.setdefault(line.split("\t")[1].split("-")[0], []).append(line)
    kept = [line for group in by_product.values() for line in group[-KEEP:]]
    tree = _git(root, "mktree", data=("\n".join(kept) + "\n").encode()).decode().strip()
    said = f"measured: {', '.join(sorted(p for p, _ in tables))}"
    return _git(root, "commit-tree", tree, *(["-p", parent] if parent else []), "-m", said).decode().strip()


def publish(products: list[str], assets: Path, root: Path = paths.ROOT) -> bool:
    """Share `products` beside `assets`; False, with the reason said, when the origin did not take them (they stay good here)."""
    records = provenance.read(assets / "provenance.json")
    tables = {(p, key(p, assets)): packed((assets / p).read_text(), records[p]) for p in products}
    why = ""
    for _ in range(TRIES):
        try:
            commit = _commit(root, tip(root), tables)
            if commit is not None:
                _git(root, "push", "-q", "origin", f"{commit}:refs/heads/{BRANCH}")
            print(f"products-made: {', '.join(products)} shared on {BRANCH}")
            return True
        except RuntimeError as e:
            why = str(e)
    print(
        f"products-made: {', '.join(products)} not shared, every other machine measures again: {why}", file=sys.stderr
    )
    return False


def remake(assets: Path = paths.ASSETS, root: Path = paths.ROOT) -> list[str]:
    """This checkout's stale tables measured here and shared; the judge's refusals that are left."""
    names = wanted(assets)
    left = assetsfresh.remedy()
    if not left and names:
        publish(names, assets, root)
    return left


def main(argv: list[str]) -> int:
    if len(argv) == 2 and argv[0] == "take":
        try:
            taken = take(Path(argv[1]))
        except RuntimeError as e:  # the origin did not answer: the caller's judge says what the copy lacks
            print(f"products-made: {BRANCH} could not be read: {e}", file=sys.stderr)
            return 1
        for product in taken:
            print(f"products-made: {product} taken from {BRANCH}")
        return 0
    if argv == ["remake"]:
        return assetsfresh.run(remake, "fresh")
    print("usage: python -m tools.products_made take DIR | remake", file=sys.stderr)
    return 64


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
