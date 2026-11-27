"""The gap between runs: one table of their stat lines, each one's difference from the first (sim-vs-real, or any two machines).

    uv run python -m host.legs.gap RUN_A RUN_B ... [--ledger design/out/legs-ledger.jsonl]

A run file's own stat line is used (the engine writes it after the run); a file without one (an old or cut run) is computed with
runstat and marked `*`. The runs should have been given the same command: a hash mismatch (record.recording_hash) is a warning, the
table is printed anyway. --ledger appends one JSON row per run, {date, run, machine, fw, cmd_sha1, stat}; a run already in the ledger is skipped."""

from __future__ import annotations

import argparse
import datetime
import json
import os
import sys

from . import record

HEAD = f"{'run':34s}{'machine':>12s}{'peak':>6s}{'delay ms':>10s}{'spread':>8s}{'rms deg':>9s}{'max deg':>9s}{'bias':>8s}"


def _name(path: str) -> str:
    return os.path.basename(path).removesuffix(".gz").removesuffix(".jsonl")


def _vals(stat: dict) -> list[float] | None:
    """[peak, delay ms, spread of the per-leg delays, rms, max, bias]; None: a run too slow for a delay."""
    if stat.get("slow"):
        return None
    d = stat["delay_leg_ms"]
    return [stat["peak"], stat["delay_ms"], max(d) - min(d), stat["rms"], stat["max"], stat["bias"]]


def table(runs: list[tuple[str, str, dict]]) -> list[str]:
    """Lines of the table for (name, machine, stat) of each run, then the difference of each other run from the first."""
    out = [HEAD]
    first = _vals(runs[0][2])
    for k, (name, machine, stat) in enumerate(runs):
        v = _vals(stat)
        if v is None:
            out.append(f"{name:34s}{machine:>12s}   (too slow: no delay)")
            continue
        out.append(f"{name:34s}{machine:>12s}{v[0]:6.0f}{v[1]:10.2f}{v[2]:8.2f}{v[3]:9.3f}{v[4]:9.3f}{v[5]:8.3f}")
        if k and first is not None:
            d = [a - b for a, b in zip(v, first)]
            out.append(f"{'  vs ' + runs[0][0][:28]:34s}{'':>12s}{d[0]:+6.0f}{d[1]:+10.2f}{d[2]:+8.2f}{d[3]:+9.3f}{d[4]:+9.3f}{d[5]:+8.3f}")
    return out


def _row(rec: record.Recording, stat: dict, sha: str) -> dict:
    h = rec.header
    wall = h.get("wall")
    date = datetime.datetime.fromtimestamp(wall, datetime.UTC).isoformat(timespec="seconds") if wall else None
    return {"date": date, "run": _name(rec.path), "machine": h.get("machine"), "fw": h.get("fw"), "cmd_sha1": sha, "stat": stat}


def append_ledger(path: str, rows: list[dict]) -> list[dict]:
    """Append the rows whose run is not in the ledger yet; returns those appended."""
    seen = set()
    if os.path.exists(path):
        with open(path) as f:
            seen = {json.loads(ln)["run"] for ln in f if ln.strip()}
    new = [r for r in rows if r["run"] not in seen]
    if new:
        os.makedirs(os.path.dirname(os.path.abspath(path)), exist_ok=True)
        with open(path, "a") as f:
            for r in new:
                f.write(json.dumps(r) + "\n")
    return new


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(prog="python -m host.legs.gap", description=(__doc__ or "").splitlines()[0])
    ap.add_argument("runs", nargs="+", help="run files (.jsonl or .jsonl.gz); the first is the reference")
    ap.add_argument("--ledger", default=None, help="append one JSON row per run to this file (e.g. design/out/legs-ledger.jsonl)")
    a = ap.parse_args(argv)
    recs = [record.read(p) for p in a.runs]
    stats = [r.stat or record.stat_of(r) for r in recs]
    shas = [record.recording_hash(r) for r in recs]
    rows = [(_name(r.path) + ("" if r.stat else "*"), r.header.get("machine") or "?", s) for r, s in zip(recs, stats)]
    print("\n".join(table(rows)))
    differ = [_name(r.path) for r, h in zip(recs, shas) if h != shas[0]]
    if differ:
        print(f"WARNING: not the same command as {_name(recs[0].path)}: {', '.join(differ)} (cmd_sha1 differs; the gap is not a like-for-like one)", file=sys.stderr)
    if a.ledger:
        new = append_ledger(a.ledger, [_row(r, s, h) for r, s, h in zip(recs, stats, shas)])
        print(f"ledger {a.ledger}: {len(new)} new row(s) of {len(recs)}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
