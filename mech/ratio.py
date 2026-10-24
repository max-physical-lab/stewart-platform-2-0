"""The gear-ratio lever, analytic screen (docs/mechanics.md §4): what each N (mech/gear.py CANDIDATES, one
pulley swapped) gives the plate, from the host's dynamics (host/dynamics.py: the MuJoCo model with the drive's
reflected inertia at N) and the SERVO42D at the machine's 24 V (balance/servo.py with_vdc: the dq ceiling, RPM_MAX).

    uv run python -m mech.ratio [--n 8 9 10 12 14 16] [-o design/out/ratio/analytic.json]

Per pose and task axis u (x, y, z m; roll, pitch, yaw rad), from rest and with M, g, Jq the pose's (c = Jq·u):
- acc0: the plate's peak acceleration, min over legs of (η·N·τ_m(0) − |g_i|)/|(M·c)_i| (τ_m = J0·the ceiling);
- vcap: the speed at RPM_MAX on the steepest leg (N·|c_i|·v = RPM_MAX);
- t(d): the time-optimal rest-to-rest stroke d along u (accelerating under the accelerating ceiling at each
  motor speed, braking under the braking one, the speed capped), integrated on a speed grid — the number the
  modes feel: it holds both the torque N buys and the speed it costs;
- the host's own budget (host/plan.py, at 800 Hz): plan_move T_min of the same strokes (min-jerk, with the
  chatter KV·KP·ω·(1/rate + spread)/2 and TORQUE_SHARE) and the stream's speed W (host/streambudget.py).
Poses: home, and the Catch working region (motion_space.json home.lateral: z 10–50 mm × every 30° × 0, ½, 0.9
of the lateral reach). Side effects: homing window ±180/N° of crank (the 42D's single-turn encoder), gravity's
share of the low-speed ceiling (worst pose), resolution (plate µm per count), crank stiffness KP·KV·J0·η·N²
and the plate's z sag under 1 N, the belts' working tension at the ceiling.
"""

from __future__ import annotations

import argparse
import json
import math
import os
from pathlib import Path

import numpy as np

from balance.servo import RPM, RPM_MAX, ceiling
from host.dynamics import SI, Dynamics, ReachBoundary
from host.plan import budget, plan_move
from host.streambudget import StreamBudget
from space.scene import ASSETS

from . import gear

AXES = ("x", "y", "z", "roll", "pitch", "yaw")
STROKES = {"x": 50.0, "y": 50.0, "z": 20.0, "roll": 8.0, "pitch": 8.0, "yaw": 10.0}  # mm, deg
RATE = 800.0
OUT = Path(__file__).resolve().parent.parent / "design" / "out" / "ratio"


def region(ms: dict) -> list[np.ndarray]:
    """Home, then the Catch working region's level poses (home.lateral's reach r(z, az))."""
    lat, home = ms["home"]["lateral"], np.asarray(ms["home"]["pose"], float)
    out = [home]
    for z in (10.0, 20.0, 30.0, 40.0, 50.0):
        k = lat["z"].index(z)
        for j in range(0, len(lat["az"]), 2):
            a = math.radians(lat["az"][j])
            for f in (0.0, 0.5, 0.9):
                d = f * lat["r"][k][j]
                out.append(np.array([d * math.cos(a), d * math.sin(a), z, 0, 0, 0]))
    return out


def stroke_time(acc, brk, vcap: float, d: float, n: int = 400) -> float:
    """s: rest-to-rest over d (SI) with accelerations acc(v), brk(v) (> 0 below where they fall to 0) and |v| ≤ vcap."""
    v = np.linspace(0.0, vcap, n)
    aa, ab = np.maximum(acc(v), 1e-9), np.maximum(brk(v), 1e-9)
    xa = np.concatenate([[0], np.cumsum(np.diff(v) * 0.5 * (v[1:] / aa[1:] + v[:-1] / aa[:-1]))])  # distance to reach v
    xb = np.concatenate([[0], np.cumsum(np.diff(v) * 0.5 * (v[1:] / ab[1:] + v[:-1] / ab[:-1]))])
    ta = np.concatenate([[0], np.cumsum(np.diff(v) * 0.5 * (1 / aa[1:] + 1 / aa[:-1]))])
    tb = np.concatenate([[0], np.cumsum(np.diff(v) * 0.5 * (1 / ab[1:] + 1 / ab[:-1]))])
    tot = xa + xb
    if tot[-1] <= d:  # reaches the cap: cruise the rest
        return float(ta[-1] + tb[-1] + (d - tot[-1]) / vcap)
    i = int(np.searchsorted(tot, d))
    w = (d - tot[i - 1]) / (tot[i] - tot[i - 1])
    return float((1 - w) * (ta[i - 1] + tb[i - 1]) + w * (ta[i] + tb[i]))


def axis_caps(m: dict, dyn: Dynamics, u: np.ndarray) -> tuple:
    """(acc0, vcap, acc(v), brk(v)) along unit task vector u (SI) at the model m."""
    N, eta, j0, s = dyn.drive["ratio"], dyn.drive["efficiency"], dyn.j0, dyn.servo
    c = m["Jq"] @ u
    Mc, g = np.abs(m["M"] @ c), np.abs(m["g"])
    on = np.abs(c) > 1e-12
    vcap = float(np.min(RPM_MAX * RPM / (N * np.abs(c[on]))))
    tab = {a: np.vectorize(lambda w, a=a: j0 * ceiling(s, a, w)) for a in (1.0, -1.0)}  # sign: accelerating, braking

    def lim(sign):
        def f(v):
            w = N * np.abs(c[on])[:, None] * np.atleast_1d(v)[None, :]
            tau = eta * N * tab[sign](w)
            return np.min((tau - g[on, None]) / Mc[on, None], axis=0)
        return f

    acc, brk = lim(1.0), lim(-1.0)
    return float(acc(0.0)[0]), vcap, acc, brk


def at_n(n: int, rig: dict, ms: dict) -> dict:
    os.environ[gear.ENV] = gear.CANDIDATES[n]
    dyn = Dynamics(rig)
    assert abs(dyn.drive["ratio"] - n) < 1e-12, dyn.drive
    eye = np.eye(6)
    rows = []
    for pose in region(ms):
        try:
            m = dyn.model(pose)
        except ReachBoundary:
            continue
        row = {"pose": pose.tolist(), "g_max": float(np.abs(m["g"]).max())}
        for k, ax in enumerate(AXES):
            a0, vc, acc, brk = axis_caps(m, dyn, eye[k])
            row[ax] = {"acc0": a0, "vcap": vc, "t": stroke_time(acc, brk, vc, STROKES[ax] * SI[k])}
        rows.append(row)
    home = rows[0]
    B, sb = budget(dyn, RATE), StreamBudget(dyn, RATE)
    hp = np.asarray(ms["home"]["pose"], float)
    plans = {}
    for k, ax in enumerate(AXES):
        try:
            plans[ax] = plan_move(dyn, RATE, hp, hp + STROKES[ax] * eye[k]).Tmin
        except ValueError:
            plans[ax] = None
    mh = dyn.model(hp)
    Jx = np.linalg.inv(mh["Jq"])
    K = dyn.stiffness()
    sag = np.linalg.solve(mh["Jq"].T @ (K * np.eye(6)) @ mh["Jq"], np.array([0, 0, 1.0, 0, 0, 0]))[2] * 1e3  # mm per N
    tau_max = dyn.j0 * dyn.servo["amax"]
    st1, st2 = gear.spec(rig)["stages"]
    r_out = st2["z_driven"] * st2["pitch_mm"] * 1e-3 / (2 * math.pi)
    r_mot = st1["z_drive"] * st1["pitch_mm"] * 1e-3 / (2 * math.pi)
    g_max = max(r["g_max"] for r in rows)
    agg = lambda ax, key, f: float(f([r[ax][key] for r in rows]))  # noqa: E731
    return {
        "N": n, "teeth": gear.CANDIDATES[n], "drive_inertia": dyn.drive["inertia"],
        "belt_len_mm": [st1["belt_len_mm"], st2["belt_len_mm"]], "wrap_deg": [st1["wrap_deg"], st2["wrap_deg"]],
        "home": {ax: home[ax] for ax in AXES},
        "region": {ax: {"acc0_min": agg(ax, "acc0", np.min), "acc0_med": agg(ax, "acc0", np.median),
                        "vcap_min": agg(ax, "vcap", np.min), "t_max": agg(ax, "t", np.max),
                        "t_med": agg(ax, "t", np.median)} for ax in AXES},
        "poses": len(rows),
        "host": {"plan_Tmin": plans, "stream_W_rpm": sb.W * n / RPM, "chatter": B.chatter,
                 "stream_vcap_home": {ax: float(sb.W / np.abs(mh["Jq"] @ eye[k]).max() / SI[k]) for k, ax in enumerate(AXES)}},
        "homing_window_deg": 180.0 / n,
        "gravity": {"crank_max": g_max, "motor_share": g_max / (dyn.drive["efficiency"] * n) / tau_max},
        "resolution_um": (np.abs(Jx).max(1) * 2 * math.pi / (16384 * n) / SI * np.array([1e3] * 3 + [1] * 3)).tolist(),
        "stiffness": {"crank_Nm_rad": K, "plate_z_mm_per_N": float(sag)},
        "belt_N": {"stage2_at_ceiling": dyn.drive["efficiency"] * n * tau_max / r_out,
                   "stage1_at_ceiling": math.sqrt(dyn.drive["efficiency"]) * tau_max / r_mot},
    }


def main() -> None:
    ap = argparse.ArgumentParser(description=(__doc__ or "").splitlines()[0])
    ap.add_argument("--n", type=int, nargs="+", default=sorted(gear.CANDIDATES))
    ap.add_argument("-o", "--out", type=Path, default=OUT / "analytic.json")
    a = ap.parse_args()
    rig = json.loads((ASSETS / "rig.json").read_text())
    ms = json.loads((ASSETS / "motion_space.json").read_text())
    res = [at_n(n, rig, ms) for n in a.n]
    a.out.parent.mkdir(parents=True, exist_ok=True)
    a.out.write_text(json.dumps(res, indent=1))
    for r in res:
        h, g = r["home"], r["region"]
        print(f"N {r['N']:2d}  home acc0 x {h['x']['acc0']:6.1f} z {h['z']['acc0']:6.1f} m/s² roll {h['roll']['acc0']:6.0f} "
              f"rad/s²  vcap x {h['x']['vcap']:.2f} z {h['z']['vcap']:.2f} m/s roll {h['roll']['vcap']:.1f} rad/s | "
              f"t x50 {1e3 * h['x']['t']:.0f} z20 {1e3 * h['z']['t']:.0f} roll8 {1e3 * h['roll']['t']:.0f} ms; region worst "
              f"x {1e3 * g['x']['t_max']:.0f} z {1e3 * g['z']['t_max']:.0f} roll {1e3 * g['roll']['t_max']:.0f} ms | host "
              f"Tmin x {r['host']['plan_Tmin']['x']} W {r['host']['stream_W_rpm']:.0f} rpm | home ±{r['homing_window_deg']:.2f}° "
              f"grav {100 * r['gravity']['motor_share']:.1f} % K {r['stiffness']['crank_Nm_rad']:.0f}")


if __name__ == "__main__":
    main()
