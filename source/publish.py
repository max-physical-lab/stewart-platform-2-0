"""A measured delivery table, handed to this Mac's main checkout (#581).

`host.session.delivery` measures the delivery table (a product under web/assets, minutes on a lane) from the timing model's code. The product is gitignored and each
checkout judges it against its own code, so once a timing commit lands, the main checkout's record is stale for everyone who pulls its assets
(tools/assets-pull.sh, tools/felix-run.sh refuse to ship it, rc 69), and each worktree measured its own. The measurement is made once per timing
model; whoever makes it (a deploy's prepare, an `npm run delivery` in a worktree) leaves it where the others look: here, the main checkout of
the checkout this runs in (`git rev-parse --git-common-dir`), on this Mac.

A whole set of products the judge accepts is also kept on this Mac (keep_set: ~/.cache/sp2-products/sets), where any checkout takes it
with `sh tools/assets-pull.sh local`, after the checkout that made it is gone.

What is written is the table and its provenance record, the one entry of the assets' provenance record, not the file (the main checkout's other records stay
its own). It stays only when the main checkout's own judge (source.assetsfresh, run there) no longer refuses the delivery: a worktree on
other timing code writes a record the main checkout's code does not accept, and that is put back as it was. Never raises: the measurement is
what the caller asked for, this is what it leaves behind. Not called from host/session/delivery.py (its closure is the measurement's identity: an import there would stale every table):
`npm run delivery` and the deploy's repair_cmd (deploy/ops.json) run `python -m source.publish` after it."""

from __future__ import annotations

import fcntl
import hashlib
import json
import os
import shutil
import subprocess
import sys
from collections.abc import Callable
from pathlib import Path

from core import paths
from hwc.ops import durable
from source import kept, provenance

TABLE = "delivery.json"
MARKS = (TABLE, "check: delivery")  # what a delivery refusal of source.assetsfresh names


def main_checkout(root: Path) -> Path | None:
    """The main checkout `root` is a worktree of (or itself), or None when `root` is not in a git checkout."""
    try:
        out = subprocess.run(
            ["git", "rev-parse", "--path-format=absolute", "--git-common-dir"],
            cwd=root,
            capture_output=True,
            text=True,
            timeout=20,
        )
    except (OSError, subprocess.SubprocessError):
        return None
    return Path(out.stdout.strip()).parent if out.returncode == 0 and out.stdout.strip() else None


def judge(main: Path) -> list[str]:
    """The delivery refusals the main checkout's own judge gives now (its code, its venv: this process's environment must not point it at ours)."""
    env = {k: v for k, v in os.environ.items() if k not in ("UV_PROJECT_ENVIRONMENT", "VIRTUAL_ENV", "UV_NO_SYNC")}
    r = subprocess.run(
        ["uv", "run", "--frozen", "--no-sync", "python", "-m", "source.assetsfresh"],
        cwd=main,
        env=env,
        capture_output=True,
        text=True,
        timeout=300,
    )
    if r.returncode == 2 or (r.returncode not in (0, 1)):
        return [
            f"the main checkout's judge did not run (rc {r.returncode}): {r.stderr.strip().splitlines()[-1:] or ''}"
        ]
    return [line for line in r.stderr.splitlines() if any(m in line for m in MARKS)]


def _put(path: Path, data: bytes | None) -> None:
    if data is None:
        path.unlink(missing_ok=True)
    else:
        durable.replace_file(path, data, fullsync=False)


def _record(path: Path, product: str, entry: dict) -> None:
    """`entry` as `product`'s record in `path`'s provenance record, under provenance.record's lock and in its format (another producer's entry stays).
    Written here, not in source/provenance.py: that module is in the delivery measurement's code closure (host/machine/timing.py fingerprint), and an edit
    to it makes every delivery table stale."""
    with open(path.with_name(f".{path.stem}.lock"), "w") as lock:
        fcntl.flock(lock, fcntl.LOCK_EX)
        doc = provenance.read(path)
        doc[product] = entry
        durable.replace_file(path, (json.dumps(doc, indent=1, sort_keys=True) + "\n").encode(), fullsync=False)


def _ask(ask: Callable[[Path], list[str]], main: Path) -> list[str]:
    try:
        return ask(main)
    except Exception as e:  # noqa: BLE001 a judge that did not run is no acceptance
        return [f"the judge crashed: {type(e).__name__}: {e}"]


def delivery(assets: Path | None = None, root: Path | None = None, ask: Callable[[Path], list[str]] = judge) -> str:
    """Leave this checkout's delivery table (and its record) in the main checkout's web/assets; a one-line verdict. `ask`: the judge (tests)."""
    try:
        assets, root = Path(assets or paths.ASSETS), Path(root or paths.ROOT)
        main = main_checkout(root)
        if main is None:
            return "publish: not a git checkout: left where it is"
        theirs = main / assets.relative_to(root)
        if theirs.resolve() == assets.resolve():
            return "publish: this is the main checkout"
        record = provenance.read(assets / "provenance.json").get(TABLE)
        if record is None or not (assets / TABLE).is_file() or not theirs.is_dir():
            return f"publish: no {TABLE} with a record here, or no {theirs} to leave it in: left where it is"
        table, prov = theirs / TABLE, theirs / "provenance.json"
        if not _ask(ask, main):  # the main checkout's judge accepts what it holds: nothing to leave
            return f"publish: {main.name} already holds a fresh {TABLE}"
        was = (table.read_bytes() if table.is_file() else None, prov.read_bytes() if prov.is_file() else None)
        _put(table, (assets / TABLE).read_bytes())
        _record(prov, TABLE, record)
        refused = _ask(ask, main)
        if refused:
            _put(table, was[0])
            _put(prov, was[1])
            return f"publish: {main.name}'s judge refuses it (its timing code differs, or it did not run), put back: {refused[0][:200]}"
        return f"publish: {TABLE} left in {theirs}"
    except Exception as e:  # noqa: BLE001 never raises: the measurement stands whatever this does
        return f"publish: not done ({type(e).__name__}: {e})"


def keep_set(
    assets: Path | None = None, root: Path | None = None, refusals: Callable[[], list[str]] | None = None
) -> str:
    """Keep this checkout's whole product set (web/assets, cad/out) for other checkouts when the judge accepts it; a one-line verdict.
    Named by its content, so a set is held once; the KEEP newest stay. Never raises."""
    try:
        assets, root = Path(assets or paths.ASSETS), Path(root or paths.ROOT)
        if refusals is None:
            from source.assetsfresh import refusals  # lazy: the signature's numba closure

        from source.assetsfresh import cheap  # lazy: as above

        if (why := refusals()) and not cheap(why):  # (stale small tables ship: the host that switches renews them)
            return f"publish: the set is not kept, it is not fresh: {why[0][:160]}"
        out = root / "cad" / "out"
        held = [
            f"{under}/{p.relative_to(top)}:{provenance.sha(p)};"
            for under, top in (("web/assets", assets), ("cad/out", out))
            for p in sorted(top.rglob("*"))
            if p.is_file() and not p.name.startswith(".")
        ]
        name = hashlib.sha256("".join(held).encode()).hexdigest()[:24]
        store = Path(os.environ.get("SP2_PRODUCT_CACHE") or Path.home() / ".cache/sp2-products") / "sets"
        entry = store / name
        store.mkdir(parents=True, exist_ok=True)
        with kept.lock(
            store / f"{name}.lock", "publish"
        ):  # two checkouts with the same products: one copies, the other then finds it whole
            if not (entry / kept.WHOLE).is_file():
                shutil.rmtree(entry, ignore_errors=True)
                shutil.copytree(assets, entry / "web" / "assets", ignore=shutil.ignore_patterns(".*"))
                if out.is_dir():
                    shutil.copytree(out, entry / "cad" / "out", ignore=shutil.ignore_patterns(".*"))
            durable.replace_file(
                entry / kept.WHOLE, b"", fullsync=False
            )  # written last: without it the set is not whole
            os.utime(entry)
            kept.prune(store)
        return f"publish: set kept in {entry}"
    except Exception as e:  # noqa: BLE001 never raises: the products stand whatever this does
        return f"publish: set not kept ({type(e).__name__}: {e})"


def main(argv: list[str] | None = None) -> int:
    """`--require-set` (deploy/build-assets.sh): exit 1 when the whole set was not kept; else a publish never fails its caller."""
    argv = sys.argv[1:] if argv is None else argv
    print(delivery(), file=sys.stderr)
    said = keep_set()
    print(said, file=sys.stderr)
    return 1 if "--require-set" in argv and not said.startswith("publish: set kept") else 0


if __name__ == "__main__":
    sys.exit(main())
