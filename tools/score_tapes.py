"""Score recorded tapes with the one score of a motion (host/base/tracking.py): commanded against measured, offline, any machine's tapes.

  uv run python -m tools.score_tapes DIR [--machine real] [--out FILE]

Each `*.tape.jsonl.gz` of DIR whose header machine starts with `--machine` (default `real`) is exported to a temporary document by the
recording's own exporter (host/served/tape_export.py), and its `meta.tracking` is read: how far the plate (the pose the encoders say, through the
host's FK) stood from the setpoint the host was commanding each tick, over the script's own stretch (the whole run when it has none). One JSON
line per tape goes to FILE (default stdout); the table by motion type goes to stderr.

What it measures: the measured pose is the encoders' FK, so it cannot see an error of the mechanism itself (a crank that slips, a rod that is
not the length the rig says); that is the camera's (docs/geometric-identification.md)."""

from __future__ import annotations

import argparse
import json
import statistics
import sys
import tempfile
from pathlib import Path

import numpy as np

from host.served import tape_export
from host.tapes import tape


def kind_of(header: dict) -> str:
    """The motion type a tape recorded, from its header: the balance trial's mode, else the script (a saved routine's name is its family), else the run kind."""
    meta = header.get("meta") or {}
    if meta.get("mode"):
        return f"mode {meta['mode']}"
    if meta.get("routine"):
        return "routine"
    return str(meta.get("script") or header.get("run_kind") or "unknown")


MAX_LAG_S = 0.3  # s: the longest delay looked for between the setpoint and the pose that follows it


def dynamics(doc: dict) -> dict:
    """What the score is read against, measured from the document's own samples: how fast the setpoint moved (its peak translation speed, mm/s), the
    delay that makes the pose follow the setpoint best (the shift of the setpoint, within MAX_LAG_S, that leaves the least rms translation distance), and the
    distance left at that shift. A delay is a number the samples give, not a cause: this says how much of the error a pure delay accounts for."""
    t = np.asarray(doc["t"], float)
    pose = np.array([b["pose"] for b in doc["base"]], float)[:, :3]
    sp_all = np.asarray(doc["extra"]["setpoint"], float)
    sp = sp_all[:, :3]
    dt = float(np.median(np.diff(t)))
    speed = np.linalg.norm(np.diff(sp, axis=0), axis=1) / np.diff(t)
    best = min(range(int(MAX_LAG_S / dt) + 1), key=lambda k: float(np.mean(np.sum((pose[k:] - sp[: len(sp) - k]) ** 2, axis=1))))
    left = np.linalg.norm(pose[best:] - sp[: len(sp) - best], axis=1)
    return {
        "sp_peak_mm_s": round(float(speed.max()), 1),
        "sp_span_mm": round(float(np.ptp(sp, axis=0).max()), 1),  # the farthest any translation axis of the setpoint went
        "sp_span_deg": round(float(np.ptp(sp_all[:, 3:], axis=0).max()), 1),  # the same for the rotation axes
        "lag_ms": round(best * dt * 1000, 1),
        "left_mm": {"max": round(float(left.max()), 3), "rms": round(float(np.sqrt((left**2).mean())), 3)},
    }


def score_tape(path: Path, out: Path) -> dict:
    """One tape's row: its name, motion type, how it ended, and the score its export computed (or why there is none)."""
    header = tape.header_of(str(path))
    row = {"name": str(header.get("name") or path.name), "kind": kind_of(header), "machine": header.get("machine"), "score": None}
    try:
        res = tape_export.export(path, out)
    except Exception as e:  # noqa: BLE001 one unreadable tape is a row that says so, not the end of the run
        return {**row, "error": f"{type(e).__name__}: {e}"}
    doc = json.loads(Path(res["path"]).read_text())
    return {**row, "ended": (doc.get("meta") or {}).get("ended"), "samples": res["samples"], "score": res["tracking"], "dynamics": dynamics(doc)}


def table(rows: list[dict]) -> str:
    """The rows' track_mm.max by motion type: how many, the median, the 90th percentile and the worst, with the worst's name; the median best delay
    (lag) and the largest distance left after it (left) beside them."""
    by: dict[str, list[dict]] = {}
    for r in rows:
        if r.get("score") and r["score"].get("measured", True):
            by.setdefault(r["kind"], []).append(r)
    lines = [f"{'motion type':<28}{'n':>4}{'med mm':>9}{'p90 mm':>9}{'max mm':>9}{'max deg':>9}{'lag ms':>8}{'left mm':>9}  worst"]
    for k, rs in sorted(by.items()):
        mx = sorted(r["score"]["track_mm"]["max"] for r in rs)
        worst = max(rs, key=lambda r: r["score"]["track_mm"]["max"])
        p90 = mx[min(len(mx) - 1, int(0.9 * len(mx)))]
        deg = max(r["score"]["track_deg"]["max"] for r in rs)
        lag = statistics.median(r["dynamics"]["lag_ms"] for r in rs if "dynamics" in r)
        left = max(r["dynamics"]["left_mm"]["max"] for r in rs if "dynamics" in r)
        lines.append(f"{k:<28}{len(rs):>4}{statistics.median(mx):>9.3f}{p90:>9.3f}{mx[-1]:>9.3f}{deg:>9.3f}{lag:>8.1f}{left:>9.3f}  {worst['name']}")
    return "\n".join(lines)


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=(__doc__ or "").splitlines()[0])
    ap.add_argument("dir", type=Path, help="a folder of *.tape.jsonl.gz")
    ap.add_argument("--machine", default="real", help="only tapes whose header machine starts with this (default real)")
    ap.add_argument("--out", type=Path, help="the rows, one JSON line each (default stdout)")
    ns = ap.parse_args(argv)
    rows = []
    with tempfile.TemporaryDirectory() as tmp:
        for path in sorted(ns.dir.expanduser().glob("*.tape.jsonl.gz")):
            if str(tape.header_of(str(path)).get("machine", "")).startswith(ns.machine):
                rows.append(score_tape(path, Path(tmp)))
    text = "\n".join(json.dumps(r) for r in rows)
    if ns.out:
        ns.out.write_text(text + "\n")
    else:
        print(text)
    print(table(rows), file=sys.stderr)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
