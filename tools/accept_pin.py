"""Pin the motion acceptance's sequence and baselines from the legsd run files (felix ~/tmp/sp2/runs), into host/accept_motions.json.

- The sequence: the 14 legsd `arrive` runs of 2026-11-29 (run-20261129-115949 … 120006, in time order). Each header's `to` is the bench's
  crank angles θ (deg, six legs); the host's crank angles are q_i = th_q(i, θ_i) (host/crankrig/crankmap.py: the inverse of the bench's
  q_th, 16 − θ on even legs, θ − 16 on odd); the pose is balance/kin.py CrankIK.forward(q) from pose 0 (chord=False: a function of q
  alone). Each pose is checked against CrankIK.solve (the round trip returns q).
- The baselines, per run file, with the same functions host/accept.py uses on the hub:
  max error (deg): the legsd per-tick max of the worst run (theta_read − theta_cmd);
  lag (ms, gated): accept.lag_ms on the run's per-tick command and readback: host/tapestat.py's delay, over the legs that travel;
  step (ms, reported): the first command to the first 0.5° readback step (the move's ease-in, not a lag);
  legsd_delay_ms: legsd's own per-tick delay (stat.delay_ms), kept beside the lag.

Usage (from the worktree root, with the train's host/tapestat.py in place): PYTHONPATH=. uv run python tools/accept_pin.py <runs-dir> <rig.json>
"""

from __future__ import annotations

import glob
import json
import math
import os
import statistics
import sys

import numpy as np

from balance.kin import CrankIK
from host import accept


def th_q(i: int, th: float) -> float:
    """The bench's crank map, the inverse of q_th (host/crankrig/crankmap.py): θ (deg) to the host's crank q (deg). A local copy until
    the train lands on main; then this is `from host.crankrig.crankmap import th_q` (one source)."""
    return (16 - th) if i % 2 == 0 else (th - 16)


STEP_DEG = accept.STEP_DEG  # the reported first-step time: the same threshold as the hub's run
CMD_DEG = 1e-3  # the command has moved this far from its first value: the command has started


def load_run(path: str) -> dict:
    recs = [json.loads(line) for line in open(path)]
    head = next(r for r in recs if r.get("kind") == "header")
    stat = next((r for r in recs if r.get("kind") == "stat" and "max" in r), None)
    ticks = [r for r in recs if r.get("kind") == "tick" and "theta_cmd" in r and "theta_read" in r]
    return {"name": os.path.basename(path)[:-6], "mode": head.get("mode"), "to": head["to"], "stat": stat, "ticks": ticks}


def step_ms(ticks: list[dict]) -> float | None:
    """The reported first-step time: the first command (the commanded θ first moves) to the first readback 0.5° from before it."""
    if not ticks:
        return None
    cmd0 = np.asarray(ticks[0]["theta_cmd"], float)
    start = next((i for i, t in enumerate(ticks) if np.max(np.abs(np.asarray(t["theta_cmd"], float) - cmd0)) > CMD_DEG), None)
    if start is None:
        return None
    before = np.asarray(ticks[max(start - 1, 0)]["theta_read"], float)
    step = next((t for t in ticks[start:] if np.max(np.abs(np.asarray(t["theta_read"], float) - before)) > STEP_DEG), None)
    return None if step is None else (float(step["t"]) - float(ticks[start]["t"])) * 1000


def run_lag(ticks: list[dict]) -> float | None:
    """The gated lag of one run: accept.lag_ms on its per-tick command and readback (θ, deg)."""
    if len(ticks) < 20:
        return None
    lag, _ = accept.lag_ms([t["t"] for t in ticks], [t["theta_cmd"] for t in ticks], [t["theta_read"] for t in ticks])
    return lag


def pose_of(ik: CrankIK, theta) -> tuple[list[float], list[float]]:
    """(the pose, the crank q in deg) of one arrive's θ (deg, six legs); raises if the round trip does not return q."""
    q_deg = [th_q(i, float(t)) for i, t in enumerate(theta)]
    q = np.radians(q_deg)
    pose = ik.forward(q, guess=np.zeros(6), chord=False)
    back = ik.solve(pose, q)
    if not np.allclose(back, q, atol=1e-6):
        raise ValueError(f"the pose of θ={theta} does not solve back to its cranks (max diff {np.max(np.abs(back - q)):.2e} rad)")
    return [round(float(v), 6) for v in pose], q_deg


def main(runs_dir: str, rig_path: str) -> None:
    ik = CrankIK(json.load(open(rig_path)))
    files = sorted(glob.glob(os.path.join(runs_dir, "run-*.jsonl")))
    runs = [load_run(f) for f in files]
    runs = [r for r in runs if r["stat"] is not None]

    seq = [r for r in runs if r["mode"] == "arrive" and "20261129-115949" <= r["name"][4:] <= "20261129-120006"]
    assert len(seq) == 14, f"the sequence is the 14 arrive runs, found {len(seq)}"
    seq.sort(key=lambda r: r["name"])
    poses = [pose_of(ik, r["to"])[0] for r in seq]

    def block(rs: list[dict]) -> dict:
        lags = [(lag, r) for r in rs if (lag := run_lag(r["ticks"])) is not None]
        steps = [s for r in rs if (s := step_ms(r["ticks"])) is not None]
        legsd = [float(r["stat"]["delay_ms"]) for r in rs]
        worst = max(rs, key=lambda r: float(r["stat"]["max"]))
        return {
            "max_err_deg": round(float(worst["stat"]["max"]), 3),
            "worst_run": worst["name"],
            "delay_ms": round(statistics.median(lg for lg, _ in lags), 2),
            "step_ms": round(statistics.median(steps), 2),
            "legsd_delay_ms": round(statistics.median(legsd), 2),
            "delay_runs": len(lags),
            "n_runs": len(rs),
            "provenance": [r["name"] for r in rs],
            "note": "max_err_deg: the legsd per-tick max of the worst run. delay_ms (GATED): the median over runs of host/tapestat.py's lag "
                    "(accept.lag_ms, legs travelling >= accept.MIN_TRAVEL_DEG). step_ms (reported): median first command to first 0.5 deg "
                    "step (the move's ease-in). legsd_delay_ms (reported): median of legsd's own per-tick delay.",
        }

    rt = [r for r in runs if r["mode"] == "roundtrip"]
    baseline = {"roundtrip": block(rt), "sequence": block(seq)}

    doc = json.loads(accept.DATA.read_text())
    doc["baseline"] = baseline
    doc["sequence"] = {"poses": poses, "theta_deg": [r["to"] for r in seq], "provenance": [r["name"] for r in seq],
                       "note": "the 14 legsd arrive runs in time order: pose = CrankIK.forward(th_q(i, θ_i)) from pose 0"}
    doc["motions"] = accept.motions(poses, baseline)
    accept.DATA.write_text(json.dumps(doc, indent=1) + "\n")
    print(json.dumps({k: {kk: vv for kk, vv in v.items() if kk not in ("provenance", "note")} for k, v in baseline.items()}, indent=1))
    print(f"wrote {accept.DATA} ({len(doc['motions'])} motions)")
    assert all(math.isfinite(v) for p in poses for v in p)


if __name__ == "__main__":
    if len(sys.argv) != 3:
        raise SystemExit(__doc__)
    main(sys.argv[1], sys.argv[2])
