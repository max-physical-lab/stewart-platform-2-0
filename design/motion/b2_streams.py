"""B2 (docs/unify-plan/16 M5): the stream filter (host/setpoint.py StreamFilter, its kernel run offline) against Ruckig
(6 DoF, time-synchronized, pose space) on one budget (common.RATE), on four synthetic target streams at the host tick (800 Hz,
4 s each): a step (20 mm x, 3° roll at 0.5 s), a ramp (100 mm/s for 0.25 s, then held), a Brownian walk (0.05 mm|° per tick,
clipped to the workspace: Balance's setpoint rate is not written down anywhere in the docs, so the per-tick σ is an assumption,
its speed ≈ 40 mm/s rms), and a fast reversal (±20 mm every 0.25 s).

Ruckig's constants come from the budget over a workspace sample, conservatively: the pose speed bound v so every crank rate
Σ_j |J_ij|·v ≤ W, the pose acceleration bound a so every motor acceleration Σ_j |A_ij|·a ≤ room, the jerk bound a/t_j.
Both outputs are measured the same way: crank q by IK, sample_metrics (budget torque share, crank rates, jerk). Latency is the
wall time per tick. Writes design/motion/out/b2_streams.json."""

from __future__ import annotations

import json
import sys
import time
from pathlib import Path

import numpy as np

sys.path.insert(0, str(Path(__file__).resolve().parent))
import common  # noqa: E402
from common import DT, sample_metrics  # noqa: E402
from host.setpoint import StreamFilter  # noqa: E402
from host.streambudget import GravityLimit, StreamBudget  # noqa: E402
from ruckig import InputParameter, OutputParameter, Ruckig  # noqa: E402

OUT = Path(__file__).resolve().parent / "out"
N = 3200  # 4 s at the host tick
REFRESH_TICKS = 6  # the budget refresh of the adaptive Ruckig: 7.5 ms, as the filter's REFRESH (8 ms)
TJ = 0.05  # s: the jerk bound is a/t_j (the same convention as scurve.py)
BOX = np.array([25.0, 25.0, 25.0, 15.0, 15.0, 15.0])  # mm, deg: the workspace the streams stay in
REST = np.zeros(6)


def streams(seed: int = 0) -> dict[str, np.ndarray]:
    t = np.arange(N) * DT
    rng = np.random.default_rng(seed)
    step = np.zeros((N, 6))
    step[t >= 0.5] = [20, 0, 0, 3, 0, 0]
    ramp = np.zeros((N, 6))
    ramp[:, 0] = np.clip((t - 0.5) * 100.0, 0.0, 25.0)
    brown = np.cumsum(rng.normal(0.0, 0.05, (N, 6)), axis=0)
    brown = np.clip(brown, -BOX, BOX)
    rev = np.zeros((N, 6))
    rev[:, 0] = np.where((np.floor((t - 0.5) / 0.25) % 2 == 0) & (t >= 0.5), 20.0, -20.0)
    rev[t < 0.5, 0] = 0.0
    return {"step": step, "ramp": ramp, "brownian": brown, "reversal": rev}


def workspace_limits(budget: StreamBudget, W: float, n: int = 160, seed: int = 1) -> tuple[float, float]:
    """(v, a) for Ruckig in pose space: the most a uniform pose speed / acceleration can be with every crank rate ≤ W and
    every motor acceleration ≤ its room, over n random poses in the workspace box (budget.at; poses it refuses are skipped)."""
    rng = np.random.default_rng(seed)
    v = a = np.inf
    for p in rng.uniform(-BOX, BOX, (n, 6)):
        try:
            L = budget.at(p)
        except GravityLimit:
            continue
        if L is None:
            continue
        v = min(v, float((W / np.abs(L.J).sum(axis=1)).min()))
        a = min(a, float((L.room / np.abs(L.A).sum(axis=1)).min()))
    return v, a


def run_filter(budget: StreamBudget, stream: np.ndarray) -> tuple[np.ndarray, np.ndarray]:
    f = StreamFilter(budget, start=REST)
    poses, lat = np.empty((N, 6)), np.empty(N)
    for k in range(N):
        f.set(stream[k])
        t0 = time.perf_counter()
        poses[k] = f.at(k * DT)
        lat[k] = time.perf_counter() - t0
    return poses, lat


def run_ruckig(v: float, a: float, jm: float, stream: np.ndarray) -> tuple[np.ndarray, np.ndarray]:
    otg, inp, out = Ruckig(6, DT), InputParameter(6), OutputParameter(6)
    inp.current_position, inp.current_velocity, inp.current_acceleration = [0.0] * 6, [0.0] * 6, [0.0] * 6
    inp.max_velocity, inp.max_acceleration, inp.max_jerk = [v] * 6, [a] * 6, [jm] * 6
    poses, lat = np.empty((N, 6)), np.empty(N)
    for k in range(N):
        inp.target_position = stream[k].tolist()
        inp.target_velocity, inp.target_acceleration = [0.0] * 6, [0.0] * 6
        t0 = time.perf_counter()
        otg.update(inp, out)
        lat[k] = time.perf_counter() - t0
        poses[k] = out.new_position
        out.pass_to_input(inp)
    return poses, lat


def run_ruckig_adaptive(budget: StreamBudget, W: float, stream: np.ndarray) -> tuple[np.ndarray, np.ndarray, int]:
    """Ruckig whose limits follow the budget at its own pose (refreshed every REFRESH_TICKS, as the filter's budget is):
    the same row-sum bounds as workspace_limits, at the pose. A limit that falls below the current state is raised to it
    (counted as clamp ticks): Ruckig takes no state outside its limits."""
    otg, inp, out = Ruckig(6, DT), InputParameter(6), OutputParameter(6)
    inp.current_position, inp.current_velocity, inp.current_acceleration = [0.0] * 6, [0.0] * 6, [0.0] * 6
    poses, lat, clamps = np.empty((N, 6)), np.empty(N), 0
    v = a = None
    for k in range(N):
        t0 = time.perf_counter()
        if k % REFRESH_TICKS == 0:
            try:
                L = budget.at(np.array(inp.current_position))
                if L is not None:
                    v = float((W / np.abs(L.J).sum(axis=1)).min())
                    a = float((L.room / np.abs(L.A).sum(axis=1)).min())
            except (GravityLimit, ValueError):
                pass
        if v is not None and a is not None:
            vl = max(v, float(np.abs(inp.current_velocity).max()))
            al = max(a, float(np.abs(inp.current_acceleration).max()))
            clamps += int(vl > v or al > a)
            inp.max_velocity, inp.max_acceleration, inp.max_jerk = [vl] * 6, [al] * 6, [al / TJ] * 6
        inp.target_position = stream[k].tolist()
        inp.target_velocity, inp.target_acceleration = [0.0] * 6, [0.0] * 6
        otg.update(inp, out)
        lat[k] = time.perf_counter() - t0
        poses[k] = out.new_position
        out.pass_to_input(inp)
    return poses, lat, clamps


def measure(M, W: float, poses: np.ndarray, stream: np.ndarray, lat: np.ndarray) -> dict:
    q = np.array([M.dyn.crank_q(p) if M.dyn.crank_q(p) is not None else np.full(M.n, np.nan) for p in poses])
    bad = int(np.isnan(q).any(axis=1).sum())
    ok = ~np.isnan(q).any(axis=1)
    q = np.where(np.isnan(q), 0.0, q)
    qd = np.gradient(q, DT, axis=0)
    qdd = np.gradient(qd, DT, axis=0)
    m = sample_metrics(M, poses, q, qd, qdd)
    err = np.abs(poses - stream)
    t = np.arange(N) * DT
    reached = np.flatnonzero((err < 0.1).all(axis=1) & (t >= 0.5))
    return {"speed_share": float(np.abs(qd).max() / W), "torque_share": m["torque_share"],
            "peak_jerk_rad_s3": m["peak_jerk_rad_s3"], "band_jerk_rms": m["band_jerk_rms"],
            "max_track_err": float(err[ok].max()), "rms_track_err": float(np.sqrt((err[ok] ** 2).mean())),
            "time_to_0.1_s": float(t[reached[0]] - 0.5) if len(reached) else None,
            "out_of_reach_ticks": bad, "lat_us_median": float(np.median(lat) * 1e6), "lat_us_mean": float(lat.mean() * 1e6),
            "lat_us_p99": float(np.percentile(lat, 99) * 1e6)}


def main() -> None:
    M = common.load_model()
    budget = StreamBudget(M.dyn, common.RATE)
    W = float(budget.W)
    v, a = workspace_limits(budget, W)
    jm = a / TJ
    out = {"W_rad_s": W, "ruckig_limits": {"v": v, "a": a, "j": jm, "t_j": TJ}, "streams": {}}
    print("W", round(W, 3), "ruckig v a j", round(v, 2), round(a, 1), round(jm, 1), flush=True)
    for name, stream in streams().items():
        fp, fl = run_filter(budget, stream)
        rp, rl = run_ruckig(v, a, jm, stream)
        ap, al, clamps = run_ruckig_adaptive(budget, W, stream)
        out["streams"][name] = {"filter": measure(M, W, fp, stream, fl), "ruckig": measure(M, W, rp, stream, rl),
                                "ruckig_adaptive": measure(M, W, ap, stream, al) | {"clamp_ticks": clamps}}
        print(name, {k: {kk: (round(vv, 4) if isinstance(vv, float) else vv) for kk, vv in d.items()}
                     for k, d in out["streams"][name].items()}, flush=True)
    OUT.mkdir(exist_ok=True)
    (OUT / "b2_streams.json").write_text(json.dumps(out, indent=1, default=float))


if __name__ == "__main__":
    main()
