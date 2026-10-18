"""SERVO42D position mode (F5) -> a fitted motor model for the simulator.

Phenomenological cascade on the motor shaft (rad, s), stepped at DT:

    c_d(t)  = F5 target delayed by TD
    r, ṙ    = acc = 0: r = c_d, ṙ = 0; acc > 0: time-optimal trapezoid toward
              c_d (|ṙ| ≤ v, |r̈| ≤ ACC·a, a = 20000/(256 − acc) RPM/s, the MKS
              formula), re-planned every step so a moving target is followed
    w_ref   = clip(KP·(r − θ) + FF·ṙ, ±v)   v = F5 speed (RPM)
    α_cmd   = clip(KV·(w_ref − ω), ±A_lim(ω))  no-load acceleration command
    A_lim   = min(A_MAX, P/(J0·|ω|))            P = P_ACC if α_cmd·ω > 0 else P_BRK
    ω̇       = α_cmd·J0/J − τ_load/J        (no load: J = J0, τ_load = 0)

The drive is a current-controlled FOC loop, so α_cmd·J0 is a torque; with a
load the same command accelerates J = J0 + reflected load. The torque scale
comes from the printed-load bench (bench/results/2026-10-17-servo42d-load,
docs/hardware/servo42d-model.md §9): known coin inertia steps give the
torque, and τ(ω) steps give the voltage limit. Fixed here, not fitted:
J0 = 129 g·cm² (rotor + part 293 from the collinear 1 A fit, minus the
10.0 g part at uniform density; plausible range 80–165), A_MAX = τ_MAX/J0
with τ_MAX = 0.38 N·m at 3 A, and the constant-power limits P_ACC ≈ 14.5 W
(accelerating) and P_BRK ≈ 31 W (braking). The no-load steps fix TD, KP, KV.

Fitted on the bench steps (vFOC 3000 mA, [1024,10,0,0]: speed caps 3000 /
1000 / 300 RPM, 2–180°; FF and ACC on the acc = 240 steps), validated on
held-out sine tracking with acc = 0 and with acc limiting. Writes web/assets/servo.json (params + a parity trace that
balance/servo.py must reproduce: tests/test_mech_physics.py).

    uv run python -m mech.servo_fit [results_dir]
"""

from __future__ import annotations

import json
import sys
from pathlib import Path

import numpy as np
from scipy.optimize import least_squares

from bench import metrics as M

ROOT = Path(__file__).resolve().parent.parent
RESULTS = ROOT / "bench" / "results" / "2026-10-17-servo42d-id3"
OUT = ROOT / "web" / "assets" / "servo.json"
BLOCK = "vfoc_3000_P1024-10-0-0"
FIT = ["steps_3000_acc0", "steps_1000_acc0", "steps_300_acc0"]
ACC_FIT = ["steps_3000_acc240"]  # acc > 0 behaviour (FF, ACC)
DT = 1e-4  # s, model step (the drive's speed loop runs at 10 kHz)
RAD = 2 * np.pi / M.CPR  # rad per encoder count
RPM = 2 * np.pi / 60
WINDOW = 0.25  # s after each command used in the fit
J0 = 129e-7  # kg·m², rotor (load bench L2)
TAU_MAX = 0.38  # N·m at 3 A, low speed (coin-inertia slopes: 0.37–0.40)
P_ACC, P_BRK = 14.5, 31.0  # W, voltage-limited torque × speed (τ(ω) steps, n=4)
FIXED = {"amax": TAU_MAX / J0, "pacc": P_ACC / J0, "pbrk": P_BRK / J0}  # α-units: rad/s², rad²/s³


def f5(h: str) -> tuple[float, float, float]:
    """F5 frame hex -> (speed rad/s, slew rad/s² or inf, target counts)."""
    speed, acc, pos = int(h[2:6], 16), int(h[6:8], 16), int(h[8:14], 16)
    pos -= (pos & 0x800000) << 1  # int24
    slew = np.inf if acc == 0 else 20000 / (256 - acc) * RPM  # nominal; the model scales it by ACC
    return speed * RPM, slew, float(pos)


def simulate(p: dict, cmds: list, t_end: float, theta0: float, j_ratio: float = 1.0):
    """cmds: [(t, speed, slew, target rad)] sorted; returns t, θ, ω on the DT grid.
    j_ratio = J/J0 (load inertia), no load torque."""
    n = int(t_end / DT) + 1
    th, om, r, rd = theta0, 0.0, theta0, 0.0
    out = np.empty((n, 2))
    k, tgt, v, slew = 0, theta0, np.inf, np.inf
    acc = p.get("acc", 1.0)
    for i in range(n):
        t = i * DT
        while k < len(cmds) and cmds[k][0] + p["td"] <= t:
            _, v, slew, tgt = cmds[k]
            slew *= acc
            k += 1
        if slew == np.inf:
            r, rd = tgt, 0.0
        else:
            e = tgt - r
            vdes = np.copysign(min(v, np.sqrt(2 * slew * abs(e))), e)
            rd += min(max(vdes - rd, -slew * DT), slew * DT)
            r += rd * DT
        w = min(max(p["kp"] * (r - th) + p["ff"] * rd, -v), v)
        a = p["kv"] * (w - om)
        lim = min(p["amax"], (p["pacc"] if a * om > 0 else p["pbrk"]) / max(abs(om), 1e-6))
        a = min(max(a, -lim), lim) / j_ratio
        om += a * DT  # semi-implicit Euler
        th += om * DT
        out[i] = th, om
    return np.arange(n) * DT, out[:, 0], out[:, 1]


def segments(d: dict) -> list[dict]:
    """Each step command with the measured response until the next one.
    Targets are relative (0x92 leaves an offset between frame and target)."""
    out, prev = [], None
    sends = [(t, h) for t, h, _ in d["cmds"] if h.lower().startswith("f5")]
    for (t1, h), nxt in zip(sends, sends[1:] + [(d["t"][-1], None)]):
        v, slew, tgt = f5(h)
        m = (d["t"] >= t1 - 0.003) & (d["t"] < min(nxt[0], t1 + WINDOW))
        tt, pp = d["t"][m], d["p"][m]
        if prev is not None and len(tt) > 20 and abs(tgt - prev) > 1:
            out.append({"t0": t1, "t": tt - t1, "p": (pp - pp[0]) * RAD,
                        "cmd": (0.0, v, slew, (tgt - prev) * RAD), "size": abs(tgt - prev) * RAD})
        prev = tgt
    return out


def residuals(x, segs, ff=0.0, acc=1.0):
    p = dict(zip(("td", "kp", "kv"), np.exp(x)), ff=ff, acc=acc, **FIXED)
    res = []
    for s in segs:
        t, th, _ = simulate(p, [s["cmd"]], s["t"][-1] + 0.003 + DT, 0.0)
        model = np.interp(s["t"], t, th)
        res.append((model - s["p"]) / max(s["size"], 2 * np.pi / 180))  # 2° floor
    return np.concatenate(res)


def load_segs(names: list[str]) -> list[dict]:
    segs = []
    for name in names:
        segs += segments(M.load(RESULTS / "raw" / f"{BLOCK}__{name}.json.gz"))
    return segs


def track(p: dict, name: str = "track") -> list[dict]:
    """Model vs measured sine tracking (gain, phase) per (f, amp)."""
    d = M.load(RESULTS / "raw" / f"{BLOCK}__{name}.json.gz")
    cmds = [(t, *f5(h)[:2], f5(h)[2] * RAD) for t, h, lbl in d["cmds"] if h.lower().startswith("f5")]
    t0 = cmds[0][0]
    t, th, _ = simulate(p, [(c[0] - t0, c[1], c[2], c[3]) for c in cmds],
                        d["t"][-1] - t0, cmds[0][3])
    sim = dict(d, p=np.interp(d["t"], t + t0, th) / RAD)
    meas, mod = M.m_track(d), M.m_track(sim)
    return [{"freq_hz": a["freq_hz"], "amp_deg": a["amp_deg"], "gain_meas": a["gain"],
             "gain_model": b["gain"], "phase_meas": a["phase_deg"], "phase_model": b["phase_deg"]}
            for a, b in zip(meas, mod)]


def main(argv: list[str]) -> None:
    global RESULTS
    RESULTS = Path(argv[0]) if argv else RESULTS
    fit_segs, val_segs = load_segs(FIT), load_segs(ACC_FIT)
    x0 = np.log([0.002, 150.0, 800.0])
    sol = least_squares(residuals, x0, args=(fit_segs,), x_scale=1.0, diff_step=1e-3)
    rms = lambda r: float(np.sqrt(np.mean(r ** 2)))  # noqa: E731  (fraction of step size)
    # FF and ACC only act with acc > 0 (ṙ = 0 otherwise): the acc = 240 steps decide them
    grid = [(ff, a) for ff in (0.0, 1.0) for a in np.arange(1.0, 2.51, 0.05)]
    val = {g: rms(residuals(sol.x, val_segs, *g)) for g in grid}
    ff, acc = min(val, key=val.get)
    p = dict(zip(("td", "kp", "kv"), map(float, np.exp(sol.x))), ff=ff, acc=float(acc), **FIXED)
    s = val_segs[len(val_segs) // 2]  # parity trace: one validation step
    t, th, om = simulate(p, [s["cmd"]], 0.05, 0.0)
    out = {
        "source": f"{RESULTS.name}/{BLOCK}", "model": __doc__.split("\n\n")[1],
        "params": {**p, "dt": DT},
        "fixed": {"j0": J0, "tau_max": TAU_MAX, "p_acc_W": P_ACC, "p_brk_W": P_BRK,
                  "source": "bench/results/2026-10-17-servo42d-load"},
        "fit": {"segments": len(fit_segs), "rms_rel": rms(sol.fun),
                "acc_steps_rms_rel": {"nominal (ff=1, acc=1)": val[(1.0, 1.0)],
                                      "fitted": val[(ff, acc)]}},
        "track": track(p), "track_acc_limited": track(p, "track_acc_limited"),
        "parity": {"cmd": list(map(float, s["cmd"])), "t_end": 0.05,
                   "theta": th[::10].tolist(), "omega": om[::10].tolist(), "every": 10},
    }
    OUT.write_text(json.dumps(out, indent=1))
    print(json.dumps({k: out[k] for k in ("params", "fit")}, indent=1))
    for r in out["track"] + out["track_acc_limited"]:
        print(f"  {r['freq_hz']:5.1f} Hz {r['amp_deg']:4.0f}°  gain {r['gain_meas']:.3f}/{r['gain_model']:.3f}"
              f"  phase {r['phase_meas']:6.1f}/{r['phase_model']:6.1f}")


if __name__ == "__main__":
    main(sys.argv[1:])
