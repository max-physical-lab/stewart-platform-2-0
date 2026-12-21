"""Score recorded tapes with the one score of a motion (host/base/tracking.py): commanded against measured, offline, any machine's tapes.

  uv run python -m bench.score_tapes DIR [--machine real] [--out FILE]

Each tape (`*.tape.mcap`, `*.tape.jsonl.gz`) of DIR whose header machine starts with `--machine` (default `real`) is exported to a temporary document by the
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

from host.base import tracking
from host.link import reads as rd
from host.served import tape_export
from host.tapes import tape, tapename
from host.tapes.runlog import RunLog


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
    distance left at that shift. A delay is a number the samples give, not a cause: this says how much of the error a pure delay accounts for. Over the
    samples the score counts: a pose made of a read past its age limit is left out (#635)."""
    t = np.asarray(doc["t"], float)
    pose = np.array([b["pose"] for b in doc["base"]], float)[:, :3]
    sp_all = np.asarray(doc["extra"]["setpoint"], float)
    sp = sp_all[:, :3]
    dt = float(np.median(np.diff(t)))
    speed = np.linalg.norm(np.diff(sp, axis=0), axis=1) / np.diff(t)
    age = tape_export.read_age_s(doc)
    fresh = np.ones(len(t), bool) if age is None else age <= rd.READ_FRESH

    def apart(k: int) -> np.ndarray:  # (mm, the pose against the setpoint k samples before it)
        return np.linalg.norm(pose[k:] - sp[: len(sp) - k], axis=1)[fresh[k:]]

    best = min(
        range(int(MAX_LAG_S / dt) + 1), key=lambda k: float(np.mean(apart(k) ** 2)) if fresh[k:].any() else np.inf
    )
    left = apart(best)
    return {
        "sp_peak_mm_s": round(float(speed.max()), 1),
        "sp_span_mm": round(
            float(np.ptp(sp, axis=0).max()), 1
        ),  # the farthest any translation axis of the setpoint went
        "sp_span_deg": round(float(np.ptp(sp_all[:, 3:], axis=0).max()), 1),  # the same for the rotation axes
        "lag_ms": round(best * dt * 1000, 1),
        "left_mm": {"max": round(float(left.max()), 3), "rms": round(float(np.sqrt((left**2).mean())), 3)},
    }


SPIKE_MM = 5.0  # mm: a sample this far from its setpoint is a spike (the table counts them)


def spikes(doc: dict, run: RunLog, n: int = 5, apart_s: float = 1.0) -> list[dict]:
    """The `n` largest FK-vs-setpoint distances of a script's stretch, at least `apart_s` s apart, and what each says about its worst leg (the one
    whose read stands farthest from the angle sent): `apparent_deg` that distance; `age_ms` how old its newest read was; `lag_deg` how far the command moved
    while the read aged; `follow_deg` how far the read stood from the command when it was taken. apparent <= lag + follow, so the larger of the two says
    what the error is: lag >= follow, a read that came late (`cause` "late read"); else the drive did not follow ("not followed")."""
    t = np.asarray(doc["t"], float)
    err = np.linalg.norm(
        np.array([b["pose"] for b in doc["base"]], float)[:, :3] - np.asarray(doc["extra"]["setpoint"], float)[:, :3],
        axis=1,
    )
    lo, T = doc["meta"].get("script_t"), doc["meta"].get("script_T")
    inside = np.ones(len(t), bool) if lo is None or T is None else (t >= lo) & (t <= lo + T)
    picked: list[int] = []
    for i in np.argsort(-np.where(inside, err, -1.0)):
        if inside[i] and all(abs(t[i] - t[j]) > apart_s for j in picked):
            picked.append(int(i))
        if len(picked) == n:
            break
    out = []
    for i in picked:
        k = np.array([int(np.argmin(np.abs(run.tick_t - run.tick_t[0] - t[i])))])
        apparent = np.degrees(np.abs(run.read_q[k] - run.sent[k]))[0]
        leg = int(apparent.argmax())
        lag, follow = (x[0, leg] for x in run.read_cranks(k))
        out.append(
            {
                "t": round(float(t[i]), 2),
                "mm": round(float(err[i]), 1),
                "leg": leg + 1,
                "apparent_deg": round(float(apparent[leg]), 1),
                "age_ms": round(float(run.read_ages(k)[0, leg]) * 1000, 1),
                "lag_deg": round(float(lag), 1),
                "follow_deg": round(float(follow), 1),
                "cause": "late read" if lag >= follow else "not followed",
            }
        )
    return out


def score_tape(path: Path, out: Path) -> dict:
    """One tape's row: its name, motion type, how it ended, and the score its export computed (or why there is none)."""
    header = tape.header_of(str(path))
    row = {
        "name": str(header.get("name") or path.name),
        "kind": kind_of(header),
        "machine": header.get("machine"),
        "score": None,
    }
    try:
        res = tape_export.export(
            path, out, manifest_dir=out
        )  # (the tape's manifest too goes to the temporary folder: nothing is written beside the tapes)
        doc = json.loads(Path(res["path"]).read_text())
        run, _ = RunLog.read_tape(
            path, frames=False
        )  # (a legs-run's tick has no theta/sent/stamp: this raises where the export does not)
        return {
            **row,
            "ended": (doc.get("meta") or {}).get("ended"),
            "samples": res["samples"],
            "score": res["tracking"],
            **(
                {"dynamics": dynamics(doc)} if res["tracking"].get("measured", True) else {}
            ),  # (no sample to measure it from)
            "spikes": spikes(doc, run),
            "ball": tracking.kept_ball(
                ((doc.get("meta") or {}).get("ball") or {}).get("score")
            ),  # (a balance trial's: tracking.BALL_HELP; none on older tapes)
        }
    except Exception as e:  # noqa: BLE001 one unreadable tape is a row that says so, not the end of the run
        return {**row, "error": f"{type(e).__name__}: {e}"}


def table(rows: list[dict]) -> str:
    """The rows' track_mm.max by motion type: how many, the median, the 90th percentile and the worst, with the worst's name; the median best delay
    (lag) and the largest distance left after it (left) beside them."""
    by: dict[str, list[dict]] = {}
    for r in rows:
        if r.get("score") and r["score"].get("measured", True):
            by.setdefault(r["kind"], []).append(r)
    lines = [
        f"{'motion type':<28}{'n':>4}{'med mm':>9}{'p90 mm':>9}{'max mm':>9}{'max deg':>9}{'lag ms':>8}{'left mm':>9}  worst"
    ]
    for k, rs in sorted(by.items()):
        mx = sorted(r["score"]["track_mm"]["max"] for r in rs)
        worst = max(rs, key=lambda r: r["score"]["track_mm"]["max"])
        p90 = mx[min(len(mx) - 1, int(0.9 * len(mx)))]
        deg = max(r["score"]["track_deg"]["max"] for r in rs)
        lag = statistics.median(r["dynamics"]["lag_ms"] for r in rs if "dynamics" in r)
        left = max(r["dynamics"]["left_mm"]["max"] for r in rs if "dynamics" in r)
        lines.append(
            f"{k:<28}{len(rs):>4}{statistics.median(mx):>9.3f}{p90:>9.3f}{mx[-1]:>9.3f}{deg:>9.3f}{lag:>8.1f}{left:>9.3f}  {worst['name']}"
        )
    return "\n".join(lines)


def ball_table(rows: list[dict]) -> str:
    """One line per `mode balance` tape: the ball's own score as its recording kept it (`meta.ball.score`, not computed again: a tape without it says so)."""
    lines = [
        f"{'balance trial':<28}{'track max':>10}{'rms':>8}{'settle s':>10}{'held s':>8}{'unseen s':>10}{'untracked s':>13}"
    ]
    for r in rows:
        if r["kind"] != "mode balance":
            continue
        b = r.get("ball")
        if not b or b.get("measured") is False:
            lines.append(f"{r['name'][:27]:<28}  {'no ball score' if not b else b['why']}")
            continue
        settle = "-" if b["settle_s"] is None else f"{b['settle_s']:.2f}"
        refused = (
            f"{b['untracked_s']:.2f}" if "untracked_s" in b else "-"
        )  # (a score kept before #667 did not split it off `unseen_s`)
        lines.append(
            f"{r['name'][:27]:<28}{b['ball_mm']['max']:>10.1f}{b['ball_mm']['rms']:>8.1f}{settle:>10}{b['held_s']:>8.2f}{b['unseen_s']:>10.2f}{refused:>13}"
        )
    return "\n".join(lines)


def spike_table(rows: list[dict]) -> str:
    """The spikes of at least SPIKE_MM across the rows: how many, which legs they are on, and how many are a late read against not followed."""
    ss = [s for r in rows for s in r.get("spikes", []) if s["mm"] >= SPIKE_MM]
    if not ss:
        return f"no spike of {SPIKE_MM:g} mm or more"
    legs = ", ".join(f"leg {k}: {sum(s['leg'] == k for s in ss)}" for k in range(1, 7))
    causes = ", ".join(f"{c}: {sum(s['cause'] == c for s in ss)}" for c in ("late read", "not followed"))
    return f"{len(ss)} spikes >= {SPIKE_MM:g} mm (the top five of each tape): {legs}; {causes}"


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=(__doc__ or "").splitlines()[0])
    ap.add_argument("dir", type=Path, help="a folder of tapes (*.tape.mcap, and *.tape.jsonl.gz from before MCAP)")
    ap.add_argument("--machine", default="real", help="only tapes whose header machine starts with this (default real)")
    ap.add_argument("--out", type=Path, help="the rows, one JSON line each (default stdout)")
    ns = ap.parse_args(argv)
    rows = []
    with tempfile.TemporaryDirectory() as tmp:
        folder = ns.dir.expanduser()
        for path in sorted(p for suffix in (tapename.SUFFIX, tapename.OLD_SUFFIX) for p in folder.glob(f"*{suffix}")):
            if str(tape.header_of(str(path)).get("machine", "")).startswith(ns.machine):
                rows.append(score_tape(path, Path(tmp)))
    text = "\n".join(json.dumps(r) for r in rows)
    if ns.out:
        ns.out.write_text(text + "\n")
    else:
        print(text)
    print(table(rows), file=sys.stderr)
    print(spike_table(rows), file=sys.stderr)
    if any(r["kind"] == "mode balance" for r in rows):
        print(ball_table(rows), file=sys.stderr)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
