"""Pin the motion acceptance's sequence and baselines from the legsd run files (felix ~/tmp/sp2/runs), into host/accept_motions.json.

- The sequence: the 14 legsd `arrive` runs of 2026-11-29 (run-20261129-115949 … 120006, in time order). Each header's `to` is the bench's
  crank angles θ (deg, six legs); the host's crank angles are q_i = to_crank(θ) (host/cranklevel/rigmap.py to_crank: the inverse of the bench's
  q_th, 16 − θ on even legs, θ − 16 on odd); the pose is kin/crank.py CrankIK.forward(q) from pose 0 (chord=False: a function of q
  alone). Each pose is checked against CrankIK.solve (the round trip returns q).
- The baselines, per run file, with the same functions host/accept.py uses on the hub:
  max error (deg): the per-run max of |read(t) − cmd(t − D)| over the six legs, D the tapestat delay (host/tapes/tapestat.py stat);
    the group's pin is accept.pin_max (1.5 x q99 of the per-run values);
  lag (ms, gated): accept.lag_ms on the run's per-tick command and readback: host/tapes/tapestat.py's delay, over the legs that travel;
  step (ms, reported): the first command to the first 0.5° readback step (the move's ease-in, not a lag);
  run_delay_ms: the run's own per-tick delay (stat.delay_ms), kept beside the lag.

Without --force the tool refuses to replace a stored baseline or sequence that it does not reproduce: it prints the differences and exits 1
without writing. Replacing a pin is a decision, so it needs --force.

Usage (from the worktree root): PYTHONPATH=. uv run python tools/accept_pin.py <runs-dir> <rig.json> [--force]
"""

from __future__ import annotations

import glob
import json
import math
import os
import statistics
import sys

import numpy as np

from kin.crank import CrankIK
from host import accept
from core import durable
from host.tapes.tapestat import stat as tape_stat


STEP_DEG = accept.STEP_DEG  # the reported first-step time: the same threshold as the hub's run
CMD_DEG = 1e-3  # the command has moved this far from its first value: the command has started
PINNED = ("max_err_deg", "worst_run", "delay_ms", "step_ms", "run_delay_ms", "n_runs", "delay_runs", "provenance")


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


def run_max_err(ticks: list[dict]) -> float:
    """The run's max error (deg): the largest |read(t) − cmd(t − D)| over the six legs, D the tapestat delay (one D for all legs)."""
    st = tape_stat([t["t"] for t in ticks], [t["theta_cmd"] for t in ticks], [t["theta_read"] for t in ticks])
    if st.get("slow"):
        raise ValueError("a run tapestat calls slow has no max error to pin")
    return float(st["max"])


def pose_of(ik: CrankIK, theta) -> tuple[list[float], list[float]]:
    """(the pose, the crank q in deg) of one arrive's θ (deg, six legs); raises if the round trip does not return q."""
    from host.cranklevel.rigmap import to_crank  # the one crank map (single source)
    q_deg = to_crank("crank", theta).tolist()
    q = np.radians(q_deg)
    pose = ik.forward(q, guess=np.zeros(6), chord=False)
    back = ik.solve(pose, q)
    if not np.allclose(back, q, atol=1e-6):
        raise ValueError(f"the pose of θ={theta} does not solve back to its cranks (max diff {np.max(np.abs(back - q)):.2e} rad)")
    return [round(float(v), 6) for v in pose], q_deg


def block(rs: list[dict]) -> dict:
    lags = [(lag, r) for r in rs if (lag := run_lag(r["ticks"])) is not None]
    steps = [s for r in rs if (s := step_ms(r["ticks"])) is not None]
    run_delays = [float(r["stat"]["delay_ms"]) for r in rs]
    errs = [run_max_err(r["ticks"]) for r in rs]
    worst = rs[int(np.argmax(errs))]
    return {
        "max_err_deg": round(accept.pin_max(errs), 3),
        "worst_run": worst["name"],
        "delay_ms": round(statistics.median(lg for lg, _ in lags), 2),
        "step_ms": round(statistics.median(steps), 2),
        "run_delay_ms": round(statistics.median(run_delays), 2),
        "delay_runs": len(lags),
        "n_runs": len(rs),
        "provenance": [r["name"] for r in rs],
        "note": "max_err_deg: accept.pin_max (1.5 x q99) of the per-run max error (tapestat delay, six legs). delay_ms (GATED): the median over "
                "runs of host/tapes/tapestat.py's lag (accept.lag_ms, legs travelling >= accept.MIN_TRAVEL_DEG). step_ms (reported): median "
                "first command to first 0.5 deg step (the move's ease-in). run_delay_ms (reported): median of the run's own per-tick delay.",
    }


def differences(stored: dict, computed: dict) -> list[str]:
    """The pinned fields of each group that the computed baseline does not reproduce (empty when it reproduces all of them)."""
    out = []
    for g, b in computed.items():
        for k in PINNED:
            if stored.get(g, {}).get(k) != b[k]:
                out.append(f"baseline.{g}.{k}: stored {stored.get(g, {}).get(k)!r}, computed {b[k]!r}")
    return out


def main(runs_dir: str, rig_path: str, force: bool = False) -> int:
    ik = CrankIK(json.load(open(rig_path)))
    files = sorted(glob.glob(os.path.join(runs_dir, "run-*.jsonl")))
    runs = [load_run(f) for f in files]
    runs = [r for r in runs if r["stat"] is not None]

    seq = [r for r in runs if r["mode"] == "arrive" and "20261129-115949" <= r["name"][4:] <= "20261129-120006"]
    assert len(seq) == 14, f"the sequence is the 14 arrive runs, found {len(seq)}"
    seq.sort(key=lambda r: r["name"])
    poses = [pose_of(ik, r["to"])[0] for r in seq]
    assert all(math.isfinite(v) for p in poses for v in p)

    rt = [r for r in runs if r["mode"] == "roundtrip"]
    baseline = {"roundtrip": block(rt), "sequence": block(seq)}

    doc = json.loads(accept.DATA.read_text())
    diffs = differences(doc["baseline"], baseline)
    if doc["sequence"]["poses"] != poses:
        diffs.append("sequence.poses: differ from the stored poses")
    print(json.dumps({k: {kk: vv for kk, vv in v.items() if kk not in ("provenance", "note")} for k, v in baseline.items()}, indent=1))
    if diffs and not force:
        print("refused: the computed baseline does not reproduce the stored pins (pass --force to replace them):", file=sys.stderr)
        for d in diffs:
            print("  " + d, file=sys.stderr)
        return 1

    for g in baseline:  # the earlier pins' records (x47, x61) stay beside the new ones
        for k in ("x47", "x61"):
            if k in doc["baseline"].get(g, {}):
                baseline[g][k] = doc["baseline"][g][k]
    doc["baseline"] = baseline
    doc["sequence"] = {"poses": poses, "theta_deg": [r["to"] for r in seq], "provenance": [r["name"] for r in seq],
                       "note": "the 14 legsd arrive runs in time order: pose = CrankIK.forward(to_crank(θ)) from pose 0"}
    doc["motions"] = accept.motions(poses, baseline)
    durable.replace_file(accept.DATA, (json.dumps(doc, indent=1) + "\n").encode())
    print(json.dumps({k: {kk: vv for kk, vv in v.items() if kk not in ("provenance", "note")} for k, v in baseline.items()}, indent=1))
    print(f"wrote {accept.DATA} ({len(doc['motions'])} motions)")
    return 0


if __name__ == "__main__":
    args = sys.argv[1:]
    force = "--force" in args
    args = [a for a in args if a != "--force"]
    if len(args) != 2:
        raise SystemExit(__doc__)
    raise SystemExit(main(args[0], args[1], force))
