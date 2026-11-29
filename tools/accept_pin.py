"""Pin the motion acceptance's sequence and baselines from the legsd run files (felix ~/tmp/sp2/runs), into host/accept_motions.json.

- The sequence: the 14 legsd `arrive` runs of 2026-11-29 (run-20261129-115949 … 120006, in time order). Each header's `to` is the bench's
  crank angles θ (deg, six legs); the host's crank angles are q_i = th_q(i, θ_i) (host/crankrig/crankmap.py: the inverse of the bench's
  q_th, 16 − θ on even legs, θ − 16 on odd); the pose is balance/kin.py CrankIK.forward(q) from pose 0 (chord=False: a function of q
  alone). Each pose is checked against CrankIK.solve (the round trip returns q).
- The baselines, per run file, with the same definitions as host/accept.py:
  max error (deg): the legsd per-tick max (theta_read − theta_cmd), and recomputed from the per-tick samples (must agree);
  delay (ms, like-for-like): the first tick where the commanded θ moves (the command) to the first tick where the readback has moved
  0.5° from the readback before the command; legsd_delay_ms: the legsd run's own per-tick delay (stat.delay_ms), kept beside it.

Usage (from the worktree root): PYTHONPATH=. uv run python tools/accept_pin.py <runs-dir> <rig.json>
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
    """The bench's crank map, the inverse of q_th (host/crankrig/crankmap.py, on the train): θ (deg) to the host's crank q (deg)."""
    return (16 - th) if i % 2 == 0 else (th - 16)


STEP_DEG = 0.5  # the crank has moved this far from its readback before the command: the step
CMD_DEG = 1e-3  # the command has moved this far from its first value: the command has started


def load_run(path: str) -> dict:
    recs = [json.loads(line) for line in open(path)]
    head = next(r for r in recs if r.get("kind") == "header")
    stat = next((r for r in recs if r.get("kind") == "stat" and "max" in r), None)
    ticks = [r for r in recs if r.get("kind") == "tick" and "theta_cmd" in r and "theta_read" in r]
    return {"name": os.path.basename(path)[:-6], "mode": head.get("mode"), "to": head["to"], "stat": stat, "ticks": ticks}


def like_for_like(ticks: list[dict]) -> tuple[float | None, float | None]:
    """(delay ms, max error deg) of one run from its per-tick command and readback (θ, deg). None delay: no step."""
    if not ticks:
        return None, None
    cmd0 = np.asarray(ticks[0]["theta_cmd"], float)
    start = next((i for i, t in enumerate(ticks) if np.max(np.abs(np.asarray(t["theta_cmd"], float) - cmd0)) > CMD_DEG), None)
    if start is None:
        return None, None
    before = np.asarray(ticks[max(start - 1, 0)]["theta_read"], float)
    step = next((t for t in ticks[start:] if np.max(np.abs(np.asarray(t["theta_read"], float) - before)) > STEP_DEG), None)
    err = max(float(np.max(np.abs(np.asarray(t["theta_read"], float) - np.asarray(t["theta_cmd"], float)))) for t in ticks)
    if step is None:
        return None, err
    return (float(step["t"]) - float(ticks[start]["t"])) * 1000, err


def pose_of(ik: CrankIK, theta) -> tuple[list[float], list[float]]:
    """(the pose, the crank q in rad) of one arrive's θ (deg, six legs); raises if the round trip does not return q."""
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
    poses, seq_prov = [], []
    for r in seq:
        p, _ = pose_of(ik, r["to"])
        poses.append(p)
        seq_prov.append(r["name"])

    def block(rs: list[dict]) -> dict:
        lfl = [like_for_like(r["ticks"]) for r in rs]
        delays = [d for d, _ in lfl if d is not None]
        legsd = [float(r["stat"]["delay_ms"]) for r in rs]
        worst = max(rs, key=lambda r: float(r["stat"]["max"]))
        return {
            "max_err_deg": round(float(worst["stat"]["max"]), 3),
            "worst_run": worst["name"],
            "delay_ms": round(statistics.median(delays), 2),
            "legsd_delay_ms": round(statistics.median(legsd), 2),
            "delay_runs": len(delays),
            "n_runs": len(rs),
            "provenance": [r["name"] for r in rs],
            "note": "max error: the legsd per-tick max of the worst run; delay_ms: median like-for-like (first command to first 0.5 deg step, "
                    "from the per-tick command and readback); legsd_delay_ms: median of legsd's own per-tick delay",
        }

    rt = [r for r in runs if r["mode"] == "roundtrip"]
    baseline = {"roundtrip": block(rt), "sequence": block(seq)}

    doc = json.loads(accept.DATA.read_text())
    doc["baseline"] = baseline
    doc["sequence"] = {"poses": poses, "theta_deg": [r["to"] for r in seq], "provenance": seq_prov,
                       "note": "the 14 legsd arrive runs in time order: pose = CrankIK.forward(th_q(i, θ_i)) from pose 0"}
    doc["motions"] = accept.motions(poses, baseline)
    accept.DATA.write_text(json.dumps(doc, indent=1) + "\n")
    print(json.dumps({"roundtrip": {k: v for k, v in baseline["roundtrip"].items() if k != "provenance"},
                      "sequence": {k: v for k, v in baseline["sequence"].items() if k != "provenance"}}, indent=1))
    print(f"wrote {accept.DATA} ({len(doc['motions'])} motions)")
    assert all(math.isfinite(v) for p in poses for v in p)


if __name__ == "__main__":
    if len(sys.argv) != 3:
        raise SystemExit(__doc__)
    main(sys.argv[1], sys.argv[2])
