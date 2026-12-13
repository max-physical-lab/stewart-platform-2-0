"""calcli: the calibration file from the shell. host/cal/calstore.py is the one writer; this only asks it things and makes its writes.

    uv run python -m host.tools.calcli [--path P] [--rig R] status
    uv run python -m host.tools.calcli [--path P] history [--sha S]
    uv run python -m host.tools.calcli [--path P] diff A B
    uv run python -m host.tools.calcli [--path P] restore REV --by NAME --reason R --expect-rev N
    uv run python -m host.tools.calcli [--path P] [--rig R] restamp --by NAME
    uv run python -m host.tools.calcli [--path P] trim-discard --by NAME
    uv run python -m host.tools.calcli [--path P] adopt --by NAME
    uv run python -m host.tools.calcli [--path P] bench [-n 200]
    uv run python -m host.tools.calcli [--path P] [--rig R] show      the identified legs the store's accepted fit gives (the simulated machine's), or CAD

Every write names its --by (in the rev's reason; the store records this host and pid). `restamp` moves the geometry stamp to the rig's
numbers. `restore` takes the rev `status` showed (--expect-rev) and is refused if the file moved since. `--rig` is rig JSON (default:
rig JSON (generated in web/assets/), core/rig.py rig_of). Nothing here opens a serial port. Every write goes through CalStore, which refuses it while a hub holds this calibration file
(the hub's marker beside it, CalStore.held_path): the hub has the calibration in memory, so its calrun.* verbs are the write then."""

from __future__ import annotations

import argparse
import json
import shutil
import sys
import tempfile
import time
from pathlib import Path

import numpy as np

from core.rig import rig_of
from host.emu import geomsim
from host.link import calgeom
from host.cal import calhist
from host.link.calmodel import CalibrationError
from host.cal.calstore import CalStore, Conflict


def _refuse(msg: str) -> int:
    print(msg, file=sys.stderr)
    return 2


def _short(v) -> str:
    s = json.dumps(v, ensure_ascii=False, sort_keys=True)
    return s if len(s) <= 120 else s[:117] + "..."


def _print_diff(d: dict) -> None:
    for k, (a, b) in d.items():
        print(f"  {k}: {_short(a)} -> {_short(b)}")


def _rig(path: Path | None) -> dict | None:
    """rig JSON: the given file, else the assets' (the geometry the host's own real link is checked against). None when the assets are not
    built: status says so, restamp refuses (a stamp needs a rig to take)."""
    try:
        return json.loads(path.read_text(encoding="utf-8")) if path is not None else rig_of()
    except OSError:  # (a missing rig JSON, given or default: status and restamp say so instead of a traceback)
        return None


def _geom_line(doc: dict, rig: dict | None) -> str:
    stamp = doc.get("geom")
    if not isinstance(stamp, dict):
        return "  geom     no stamp (the first real write stamps it)"
    if rig is None:
        return "  geom     stamped; no rig.json to compare with (build the assets, or pass --rig)"
    diff = calgeom.geom_diff(stamp, calgeom.geom_of(rig))
    crank = stamp.get("crank_len_mm", [None])[0]
    what = f"{crank:g} mm" if isinstance(crank, (int, float)) else "no crank length"
    if diff:
        return f"  geom     stamped for crank_len {what}; the rig differs: " + "; ".join(diff) + " (restamp, or use the matching rig)"
    return f"  geom     stamped for crank_len {what}: matches the rig"


def cmd_status(st: CalStore, rig: dict | None) -> int:
    doc = st.read()
    if not doc:
        print(f"{st.path}: no calibration yet")
        return 0
    print(st.path)
    print(_geom_line(doc, rig))
    if "rev" in doc:
        print(f"  format   store, rev {doc['rev']}")
    else:
        last = calhist.last_rev(st.history_dir)
        print("  format   flat, no rev (written by a program that does not know the store)")
        if last:
            print(f"  FOREIGN  history reaches rev {last}: `calcli diff` then `calcli adopt --by NAME`")
    if "pending" in doc:
        p = doc["pending"]
        print(f"  pending  {p.get('op')} {p.get('id')} by {p.get('actor')} ({p.get('state')}, round {p.get('round')})")
    if doc.get("trim_pending"):
        legs = doc["trim_pending"].get("legs", [])
        print(f"  trim_pending  zero of legs {legs} is past MAX_ZERO: re-zero from the truth, or `calcli trim-discard --by NAME`")
    if "last_abort" in doc:
        a = doc["last_abort"]
        print(f"  last_abort  {a.get('id')} at {a.get('at')}: {a.get('why')} (rolled back: {a.get('rolled_back')})")
    for k, w in sorted(doc.get("host_writes", {}).items()):
        print(f"  host_writes  {k}: rev {w['rev']} by {w['actor']} at {w['at']}")
    if w := doc.get("write"):
        print(f"  last write  rev {w['rev']} {w['actor']} on {w.get('host')} pid {w.get('pid')}: {w['reason']}")
    return 0


def cmd_history(st: CalStore, sha: str | None) -> int:
    rows = calhist.history(st.history_dir, max(st.rev(), calhist.last_rev(st.history_dir)))
    if sha:
        rows = [e for e in rows if e.sha256.startswith(sha)]
        if not rows:
            return _refuse(f"no rev has sha256 starting {sha!r}")
    for e in rows:
        label = f"import {e.import_seq}" if e.import_seq is not None else f"rev {e.rev}"
        print(f"{label:>12}  {e.at}  {e.actor:<18} {e.reason}  [{', '.join(e.keys)}]  {e.sha256[:12]}")
    return 0


def cmd_diff(st: CalStore, a: int, b: int) -> int:
    live = max(st.rev(), calhist.last_rev(st.history_dir))
    _print_diff(calhist.diff(calhist.snapshot(st.history_dir, live, a), calhist.snapshot(st.history_dir, live, b)))
    return 0


def cmd_restore(st: CalStore, rev: int, by: str, reason: str, expect_rev: int) -> int:
    try:
        doc = st.restore(rev, "cal:restore", f"{reason} (by {by})", expect_rev=expect_rev)
    except (Conflict, CalibrationError, KeyError) as e:
        return _refuse(str(e))
    print(f"restored rev {rev} as rev {doc['rev']}")
    return 0


def cmd_restamp(st: CalStore, rig: dict | None, by: str) -> int:
    """The file's geometry stamp becomes the rig's (the numbers were made for this rig)."""
    if rig is None:
        return _refuse("restamp_needs_rig: no rig.json to stamp the file with (build the assets, or pass --rig): nothing was written")
    print(f"  stamped  {_short(st.read().get('geom'))}")
    print(f"  rig      {_short(calgeom.geom_of(rig))}")
    try:
        doc = CalStore(st.path, calgeom.geom_of(rig)).update("cal:restamp", f"restamp the geometry (by {by})", lambda d: None)
    except (Conflict, CalibrationError) as e:
        return _refuse(str(e))
    print(f"restamped at rev {doc['rev']}: {_short(doc.get('geom'))}")
    return 0


def cmd_trim_discard(st: CalStore, by: str) -> int:
    if not st.read().get("trim_pending"):
        print("no trim_pending: nothing to discard")
        return 0
    doc = st.update("cal:trim-discard", f"discard trim_pending (by {by})", lambda d: d.pop("trim_pending", None))
    print(f"discarded trim_pending at rev {doc['rev']}")
    return 0


def cmd_adopt(st: CalStore, by: str) -> int:
    doc, dig = st.read_with_digest()  # (the digest is of the bytes the operator reviews: adopt takes in exactly those, or refuses)
    if not doc:
        return _refuse(f"{st.path}: nothing to adopt")
    last = calhist.last_rev(st.history_dir)
    if "rev" in doc and int(doc["rev"]) >= last and calhist.last_digest(st.history_dir) == dig:
        print("the file is the store's own (no foreign write): nothing to adopt")
        return 0
    if last:
        print(f"what the file holds against history rev {last} (the write being taken in):")
        _print_diff(calhist.diff(calhist.snapshot(st.history_dir, last, last), doc))
    try:
        out = st.adopt("adopt", f"adopt the file as it is (by {by})", lambda d: None, expect_digest=dig)
    except (Conflict, CalibrationError) as e:
        return _refuse(str(e))
    print(f"adopted as rev {out['rev']}")
    return 0


def cmd_bench(st: CalStore, n: int) -> int:
    """update() on a scratch copy of the file: the store's write cost on this machine (the live file is not touched)."""
    if not st.path.exists():
        return _refuse(f"{st.path}: nothing to copy for the benchmark")
    times: list[float] = []
    with tempfile.TemporaryDirectory() as tmp:
        copy = Path(tmp) / st.path.name
        shutil.copy2(st.path, copy)
        scratch = CalStore(copy)

        def mark(d: dict, i: int) -> None:
            d["trim_pending"] = {"bench": i}

        for i in range(n):
            t0 = time.perf_counter()
            scratch.update("cal:trim-discard", "bench", lambda d, i=i: mark(d, i))
            times.append((time.perf_counter() - t0) * 1e3)
    times.sort()
    print(f"update() on a copy, {n} writes: p50 {times[n // 2]:.2f} ms  p99 {times[min(n - 1, int(n * 0.99))]:.2f} ms")
    return 0


def cmd_migrate_zeros(st: CalStore) -> int:
    """The one-shot migration of the legacy zeros marker (host/tools/zerosmigrate.py): prints what it did; a second run changes nothing.
    A store that does not exist yet has no marker to migrate: nothing is written (the hub's launch runs this on every start)."""
    from host.tools import zerosmigrate  # lazy: the migration's writer

    if not st.path.exists():
        print(json.dumps({"ok": True, "changed": False, "why": "no calibration file yet"}))
        return 0
    try:
        out = zerosmigrate.migrate(st)
    except Conflict as e:
        return _refuse(f"migrate-zeros: the file moved while it ran ({e}); run it again")
    print(json.dumps({"ok": True, **out}))
    return 0


def cmd_show(st: CalStore, rig: dict | None) -> int:
    if rig is None:
        return _refuse("show_needs_rig: no rig.json to check the identified legs against (build the assets, or pass --rig)")
    try:
        ident = geomsim.load(rig, st.path)
    except ValueError as e:
        return _refuse(str(e))
    if ident is None:
        print(f"no accepted identification in {st.path}: CAD")
        return 0
    print(f"identified legs: {ident['source']['store']} (rev {ident['source']['rev']}, fit at {ident['source']['at']})")
    print(f"  largest deviation per entry: {np.abs(ident['legs']).max():.4g} (mm, rad)")
    return 0


def _by(p: argparse.ArgumentParser) -> None:
    p.add_argument("--by", required=True, help="the operator's or the agent's name, recorded with the rev")


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(prog="host.tools.calcli", description="the calibration file: status, history, restore, restamp (host/cal/calstore.py)")
    ap.add_argument("--path", type=Path, default=None, help="the calibration file (default: SP2_CALIBRATION, else the state dir's)")
    ap.add_argument("--rig", type=Path, default=None, help="rig.json the geometry is checked against (default: web/assets/rig.json)")
    sub = ap.add_subparsers(dest="cmd", required=True)
    sub.add_parser("status")
    _by(sub.add_parser("restamp"))
    sub.add_parser("history").add_argument("--sha", help="which rev a run header's calibration_sha names")
    d = sub.add_parser("diff")
    d.add_argument("a", type=int)
    d.add_argument("b", type=int)
    r = sub.add_parser("restore")
    r.add_argument("rev", type=int)
    _by(r)
    r.add_argument("--reason", required=True)
    r.add_argument("--expect-rev", type=int, required=True, help="the rev `status` showed: refused if the file has moved on since")
    _by(sub.add_parser("trim-discard"))
    _by(sub.add_parser("adopt"))
    sub.add_parser("bench").add_argument("-n", type=int, default=200)
    sub.add_parser("show")
    sub.add_parser("migrate-zeros")  # the rewrite of a legacy zeros marker to the zeros state (every hub start runs it: deploy/hooks/launch.sh; idempotent)
    x = ap.parse_args(argv)
    if getattr(x, "by", "x").strip() == "":  # (argparse: --by is only on some subcommands; its absence is the default name)
        return _refuse("--by needs a name")
    st = CalStore(x.path)
    try:
        if x.cmd == "show":
            return cmd_show(st, _rig(x.rig))
        if x.cmd == "migrate-zeros":
            return cmd_migrate_zeros(st)
        if x.cmd == "status":
            return cmd_status(st, _rig(x.rig))
        if x.cmd == "restamp":
            return cmd_restamp(st, _rig(x.rig), x.by)
        if x.cmd == "history":
            return cmd_history(st, x.sha)
        if x.cmd == "diff":
            return cmd_diff(st, x.a, x.b)
        if x.cmd == "restore":
            return cmd_restore(st, x.rev, x.by, x.reason, x.expect_rev)
        if x.cmd == "trim-discard":
            return cmd_trim_discard(st, x.by)
        if x.cmd == "adopt":
            return cmd_adopt(st, x.by)
        return cmd_bench(st, x.n)
    except (Conflict, CalibrationError) as e:
        return _refuse(str(e))


if __name__ == "__main__":
    raise SystemExit(main())
