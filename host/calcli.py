"""calcli: the calibration file from the shell. host/calstore.py is the one writer; this only asks it things and makes its writes.

    uv run python -m host.calcli [--path P] [--rig R] status
    uv run python -m host.calcli [--path P] history [--sha S]
    uv run python -m host.calcli [--path P] diff A B
    uv run python -m host.calcli [--path P] restore REV --by NAME --reason R
    uv run python -m host.calcli [--path P] signoff --by NAME --basis legmap-step|operator [--note N]
    uv run python -m host.calcli [--path P] [--rig R] restamp --by NAME
    uv run python -m host.calcli [--path P] trim-discard --by NAME
    uv run python -m host.calcli [--path P] adopt --by NAME
    uv run python -m host.calcli [--path P] bench [-n 200]

Every write names its --by (in the rev's reason; the store records this host and pid). The sign-off is the operator's own act: it needs an
interactive terminal and the rev typed back (`signoff_needs_tty`), and agents' tools have no TTY, so they cannot sign. `restamp` (the
geometry stamp to the rig's numbers, once checked by eye) takes the same terminal and typed rev (`restamp_needs_tty`). `--rig` is
rig.json (default: web/assets/rig.json, host/realtwin.py rig_of). Nothing here opens a serial port."""

from __future__ import annotations

import argparse
import json
import shutil
import sys
import tempfile
import time
from pathlib import Path

from . import calhist, calsign
from .calib import CalibrationError
from .calstore import CalStore, Conflict
from .realtwin import rig_of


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
    """rig.json: the given file, else the assets' (the geometry the host's own real link is checked against). None when the assets are not
    built: status says so, restamp refuses (a stamp needs a rig to take)."""
    try:
        return json.loads(path.read_text(encoding="utf-8")) if path is not None else rig_of()
    except OSError:  # (a missing rig.json, given or default: status and restamp say so instead of a traceback)
        return None


def _geom_line(doc: dict, rig: dict | None) -> str:
    stamp = doc.get("geom")
    if not isinstance(stamp, dict):
        return "  geom     no stamp (the first real write stamps it)"
    if rig is None:
        return "  geom     stamped; no rig.json to compare with (build the assets, or pass --rig)"
    diff = calsign.geom_diff(stamp, calsign.geom_of(rig))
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
    v = calsign.file_verdict(st.path, st.path.read_bytes(), doc)
    print(st.path)
    print(_geom_line(doc, rig))
    if "rev" in doc:
        print(f"  format   store, rev {doc['rev']}")
    else:
        last = calhist.last_rev(st.history_dir)
        print("  format   flat, no rev (written by a program that does not know the store)")
        if last:
            print(f"  FOREIGN  history reaches rev {last}: `calcli diff` then `calcli adopt --by NAME`")
    print(f"  verdict  {'ok' if v.ok else 'REFUSED'}  {v.msg}")
    for w in v.warnings:
        print(f"  warning  {w}")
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


def cmd_restore(st: CalStore, rev: int, by: str, reason: str) -> int:
    try:
        doc = st.restore(rev, "cal:restore", f"{reason} (by {by})")
    except (Conflict, CalibrationError, KeyError) as e:
        return _refuse(str(e))
    print(f"restored rev {rev} as rev {doc['rev']}: the sign-off is cleared (sign off again); the owner must restart (the rev it holds is stale)")
    return 0


def cmd_signoff(st: CalStore, by: str, basis: str, note: str) -> int:
    if not sys.stdin.isatty():
        return _refuse("signoff_needs_tty: the sign-off is the operator's own act, given in an interactive terminal; this process has no "
                       "TTY, so nothing was written")
    doc = st.read()
    # what the operator confirms is shown before the rev is asked for: the leg map and the step that measured it
    print(f"  leg_map     {_short(doc.get('leg_map'))}")
    print(f"  legmap step {_short((doc.get('steps') or {}).get('legmap'))}")
    print(f"  wiring      legmap {_short(doc.get('legmap'))} sign {_short(doc.get('sign'))}")
    rev = st.rev()
    try:
        typed = input(f"sign off {st.path} at rev {rev} as {by} (basis {basis}); type the rev to confirm: ")
    except EOFError:
        typed = ""
    if typed.strip() != str(rev):
        return _refuse(f"signoff_needs_tty: {typed.strip()!r} is not the rev being signed ({rev}): nothing was written")
    try:
        doc = calsign.signoff(st, by, basis, note, expect_rev=rev)
    except (Conflict, CalibrationError) as e:
        return _refuse(str(e))
    v = calsign.verdict(doc)
    print(f"signed off at rev {doc['rev']}: {v.msg}")
    return 0 if v.ok else _refuse(f"the sign-off is written but does not hold for the wiring ({v.code}): the real machine stays refused")


def cmd_restamp(st: CalStore, rig: dict | None, by: str) -> int:
    """The file's geometry stamp becomes the rig's. Only after a person has checked the numbers were made for this rig: a stamp is what lets
    the real machine's gate pass, so it takes the same terminal and typed rev as a sign-off."""
    if rig is None:
        return _refuse("restamp_needs_rig: no rig.json to stamp the file with (build the assets, or pass --rig): nothing was written")
    if not sys.stdin.isatty():
        return _refuse("restamp_needs_tty: the geometry stamp is the operator's own act, given in an interactive terminal; this process has no "
                       "TTY, so nothing was written")
    doc = st.read()
    print(f"  stamped  {_short(doc.get('geom'))}")
    print(f"  rig      {_short(calsign.geom_of(rig))}")
    rev = st.rev()
    try:
        typed = input(f"restamp {st.path} at rev {rev} to this rig as {by}; type the rev to confirm: ")
    except EOFError:
        typed = ""
    if typed.strip() != str(rev):
        return _refuse(f"restamp_needs_tty: {typed.strip()!r} is not the rev being restamped ({rev}): nothing was written")
    try:
        doc = CalStore(st.path, calsign.geom_of(rig)).update("cal:restamp", f"restamp the geometry (by {by})", lambda d: None, expect_rev=rev)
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
    doc = st.read()
    if not doc:
        return _refuse(f"{st.path}: nothing to adopt")
    last = calhist.last_rev(st.history_dir)
    if "rev" in doc and int(doc["rev"]) >= last and calhist.last_digest(st.history_dir) == calhist.digest(st.path.read_bytes()):
        print("the file is the store's own (no foreign write): nothing to adopt")
        return 0
    if last:
        print(f"what the file holds against history rev {last} (the write being taken in):")
        _print_diff(calhist.diff(calhist.snapshot(st.history_dir, last, last), doc))

    def drop_signoff(d: dict) -> None:  # (a foreign write's sign-off is not the operator's: it goes, and is made again at a terminal)
        d.pop("signoff", None)
    out = st.adopt("adopt", f"adopt the file as it is, sign-off cleared (by {by})", drop_signoff)
    print(f"adopted as rev {out['rev']}: sign off again (`calcli signoff`)")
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


def _by(p: argparse.ArgumentParser) -> None:
    p.add_argument("--by", required=True, help="the operator's or the agent's name, recorded with the rev")


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(prog="host.calcli", description="the calibration file: status, history, restore, sign-off (host/calstore.py)")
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
    s = sub.add_parser("signoff")
    _by(s)
    s.add_argument("--basis", required=True, choices=calsign.BASES)
    s.add_argument("--note", default="")
    _by(sub.add_parser("trim-discard"))
    _by(sub.add_parser("adopt"))
    sub.add_parser("bench").add_argument("-n", type=int, default=200)
    x = ap.parse_args(argv)
    if getattr(x, "by", "x").strip() == "":
        return _refuse("--by needs a name")
    st = CalStore(x.path)
    try:
        if x.cmd == "status":
            return cmd_status(st, _rig(x.rig))
        if x.cmd == "restamp":
            return cmd_restamp(st, _rig(x.rig), x.by)
        if x.cmd == "history":
            return cmd_history(st, x.sha)
        if x.cmd == "diff":
            return cmd_diff(st, x.a, x.b)
        if x.cmd == "restore":
            return cmd_restore(st, x.rev, x.by, x.reason)
        if x.cmd == "signoff":
            return cmd_signoff(st, x.by, x.basis, x.note)
        if x.cmd == "trim-discard":
            return cmd_trim_discard(st, x.by)
        if x.cmd == "adopt":
            return cmd_adopt(st, x.by)
        return cmd_bench(st, x.n)
    except (Conflict, CalibrationError) as e:
        return _refuse(str(e))


if __name__ == "__main__":
    raise SystemExit(main())
