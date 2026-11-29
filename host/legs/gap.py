"""The gap between runs: one table of their stat lines, each one's difference from the first (sim-vs-real, or any two machines).

    uv run python -m host.legs.gap RUN_A RUN_B ... [--ledger F | --no-ledger]

A run file's own stat line is used (the engine writes it after the run); a file without one (an old or cut run) is computed (tapestat)
and marked `*`. A `*.shadow.json` (host/shadow/replay.py) is its windows, one row each, machine "shadow" (a window keeps no peak and no
per-leg delays: those columns read `-`). The runs should have been given the same command: runs are grouped by their command root
(tapestat.identity: a replay keeps its original's root); a run of another root is a warning, the table is printed anyway. Each run's drop
accounting is noted (a lossy run; a tape/0 file, whose drops are unknown). Every tape run is appended to the ledger (default:
<state>/legs-ledger.jsonl) unless it is there already, or --no-ledger."""


from __future__ import annotations

import argparse
import json
import sys

from host import tape, tapestat


def root_warning(recs: list[tape.Recording]) -> str | None:
    """A warning when a run's command root is not the first run's: the gap is then not like-for-like."""
    roots = [tapestat.identity(r)["cmd_root"] for r in recs]
    differ = [tapestat.name(r.path) for r, root in zip(recs, roots) if root != roots[0]]
    if not differ:
        return None
    return (f"WARNING: not the same command as {tapestat.name(recs[0].path)}: {', '.join(differ)} "
            "(cmd_root differs; the gap is not a like-for-like one)")


def drop_notes(recs: list[tape.Recording]) -> list[str]:
    """One note per run whose drops are known to be lost lines, or unknown (tape/0)."""
    out = []
    for r in recs:
        flag = tapestat.lossy(r)
        if flag is True:
            out.append(f"NOTE: {tapestat.name(r.path)}: lossy (lines dropped or a write failed: its stat may be off)")
        elif flag is None:
            out.append(f"NOTE: {tapestat.name(r.path)}: drops unknown (tape/0)")
    return out


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(prog="python -m host.legs.gap", description=(__doc__ or "").splitlines()[0])
    ap.add_argument("runs", nargs="+", help="run files (.jsonl or .jsonl.gz); the first is the reference")
    ap.add_argument("--ledger", default=None, help="the ledger file (default: <state>/legs-ledger.jsonl)")
    ap.add_argument("--no-ledger", action="store_true", help="do not append to the ledger")
    a = ap.parse_args(argv)
    runs = [p for p in a.runs if not p.endswith(".shadow.json")]
    recs = [tape.read(p) for p in runs]
    stats = [r.stat or tapestat.stat_of(r) for r in recs]
    rows = [(tapestat.name(r.path) + ("" if r.stat else "*"), r.header.get("machine") or "?", s) for r, s in zip(recs, stats)]
    for p in a.runs:
        if p.endswith(".shadow.json"):
            with open(p) as f:
                wins = json.load(f)["windows"]
            rows += [(f"{tapestat.name(p)}#{k}", "shadow", tapestat.window_stat(w)) for k, w in enumerate(wins)]
    print("\n".join(tapestat.table(rows)))
    if (warn := root_warning(recs)) is not None:
        print(warn, file=sys.stderr)
    for note in drop_notes(recs):
        print(note, file=sys.stderr)
    if not a.no_ledger:
        path = a.ledger or tapestat.ledger_path()
        new = tapestat.append_ledger(path, [tapestat.ledger_row(r, s) for r, s in zip(recs, stats)])
        print(f"ledger {path}: {len(new)} new row(s) of {len(recs)}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
