"""SERVO42D position mode (F5) -> a fitted motor model for the simulator.

Phenomenological cascade on the motor shaft (rad, s), stepped at MODEL_DT:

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
torque, and τ(ω) steps give the voltage limit. Computed from those raw
data by mech/servo_bench.py, not fitted here: J0 (≈128 g·cm²; plausible
80–165, the printed part's mass split), A_MAX = τ_MAX/J0 (τ_MAX ≈ 0.39
N·m at 3 A) and the constant-power limits P_ACC ≈ 14.6 W (accelerating),
P_BRK ≈ 31 W (braking). The steps below fix TD, KP, KV.

Fitted on the bench steps (vFOC 3000 mA, [1024,10,0,0]): the bare rotor's
(speed caps 3000 / 1000 / 300 RPM, 2–180°) and the bare printed arm's (n = 0,
J ≈ 2.3·J0, caps 500 / 1000 RPM, 2–180°), which bracket the machine's motor
side (≈ 2.3·J0, the heavy end: docs/mechanics.md §3, computed by mech/doctable.py), and both loads' F5 sine streams (250 Hz, 1–30 Hz: the way
the machine drives it); FF and ACC on the acc = 240 steps. Held out: the
acc-limited stream, the n = 2/4 coin loads, F6 runs (scored by a tool since removed).
Writes servo JSON (generated in web/assets/) (params + a parity trace that
hw/servo.py must reproduce: tests/test_mech_physics.py).

    uv run python -m mech.servo_fit [results_dir]
"""

from __future__ import annotations

import json
import sys
from pathlib import Path

import numpy as np
from numba import njit
from scipy.optimize import least_squares

from hw import motor_dq as DQ
from bench import metrics as M
from mech import servo_bench as SB
from source.jitcache import fresh

fresh(__file__)  # cached kernels keyed to every source they inline (source/jitcache.py)

ROOT = Path(__file__).resolve().parent.parent
RESULTS = ROOT / "bench" / "results" / "2026-10-17-servo42d-id3"
OUT = ROOT / "web" / "assets" / "servo.json"
BLOCK = "vfoc_3000_P1024-10-0-0"
FIT = ["steps_3000_acc0", "steps_1000_acc0", "steps_300_acc0"]
ACC_FIT = ["steps_3000_acc240"]  # acc > 0 behaviour (FF, ACC)
LOAD_FIT = ["n0_vfoc_3000_r500", "n0_vfoc_3000_r1000"]  # bare printed arm, J = J_b ≈ 2.3·J0 (servo_bench)
STREAM = "track"  # F5 sine streams: the machine's mode (F5 acc = 0 streamed), with the steps in the fit
MODEL_DT = 1e-4  # s, model step (the drive's speed loop runs at 10 kHz)
RAD = 2 * np.pi / M.CPR  # rad per encoder count
RPM = 2 * np.pi / 60
WINDOW = 0.25  # s after each command used in the fit
FIXED: dict = {}  # α-units (rad/s², rad²/s³) from mech/servo_bench.py, set by main()


def alpha_units(b: dict) -> dict:
    """servo_bench values (g·cm², N·m, W) -> the model's ceilings in α-units of J0."""
    j0 = b["j0"] * 1e-7
    return {"amax": b["tau_max"] / j0, "pacc": b["p_acc_W"] / j0, "pbrk": b["p_brk_W"] / j0}


def f5(h: str) -> tuple[float, float, float]:
    """F5 frame hex -> (speed rad/s, slew rad/s² or inf, target counts)."""
    speed, acc, pos = int(h[2:6], 16), int(h[6:8], 16), int(h[8:14], 16)
    pos -= (pos & 0x800000) << 1  # int24
    slew = np.inf if acc == 0 else 20000 / (256 - acc) * RPM  # nominal; the model scales it by ACC
    return speed * RPM, slew, float(pos)


def simulate(p: dict, cmds: list, t_end: float, theta0: float, j_ratio: float = 1.0):
    """cmds: [(t, speed, slew, target rad)] sorted; returns t, θ, ω on the MODEL_DT grid.
    j_ratio = J/J0 (load inertia), no load torque. Target None = F6 (validation
    only, a tool since removed): the reference integrates the signed speed,
    slewed at `slew` as given, and ω_ref has no speed clip (the catch-up
    runs past the command)."""
    c = np.array([(t, v, sl, np.nan if g is None else g) for t, v, sl, g in cmds], float).reshape(-1, 4)
    par = np.array([p["td"], p["kp"], p["kv"], p["ff"], p.get("acc", 1.0), p["amax"], p["pacc"], p["pbrk"]])
    out = _run(par, c, float(t_end), float(theta0), float(j_ratio))
    return np.arange(len(out)) * MODEL_DT, out[:, 0], out[:, 1]


@njit(cache=True)
def _run(par, c, t_end, theta0, j_ratio):  # the model step by step (hw/servo.py)
    td, kp, kv, ff, acc, amax, pacc, pbrk = par[0], par[1], par[2], par[3], par[4], par[5], par[6], par[7]
    n = int(t_end / MODEL_DT) + 1
    th, om, r, rd = theta0, 0.0, theta0, 0.0
    out = np.empty((n, 2))
    k, tgt, v, slew, f6 = 0, theta0, np.inf, np.inf, False
    for i in range(n):
        t = i * MODEL_DT
        while k < len(c) and c[k, 0] + td <= t:
            v, slew, tgt, f6 = c[k, 1], c[k, 2], c[k, 3], np.isnan(c[k, 3])
            slew *= 1.0 if f6 else acc
            k += 1
        if f6:
            rd = v if slew == np.inf else rd + min(max(v - rd, -slew * MODEL_DT), slew * MODEL_DT)
            r += rd * MODEL_DT
            a = kv * (kp * (r - th) + ff * rd - om)
            lim = min(amax, (pacc if a * om > 0 else pbrk) / max(abs(om), 1e-6))
            om += min(max(a, -lim), lim) / j_ratio * MODEL_DT
            th += om * MODEL_DT
            out[i, 0], out[i, 1] = th, om
            continue
        if slew == np.inf:
            r, rd = tgt, 0.0
        else:
            e = tgt - r
            vdes = np.copysign(min(v, np.sqrt(2 * slew * abs(e))), e)
            rd += min(max(vdes - rd, -slew * MODEL_DT), slew * MODEL_DT)
            r += rd * MODEL_DT
        w = min(max(kp * (r - th) + ff * rd, -v), v)
        a = kv * (w - om)
        lim = min(amax, (pacc if a * om > 0 else pbrk) / max(abs(om), 1e-6))
        a = min(max(a, -lim), lim) / j_ratio
        om += a * MODEL_DT  # semi-implicit Euler
        th += om * MODEL_DT
        out[i, 0], out[i, 1] = th, om
    return out


def segments(d: dict) -> list[dict]:
    """Each step command with the measured response until the next one.
    Targets are relative (0x92 leaves an offset between frame and target)."""
    out, prev = [], None
    sends = [(t, h) for t, h, _ in d["cmds"] if h.lower().startswith("f5")]
    for (t1, h), nxt in zip(sends, sends[1:] + [(d["t"][-1], None)], strict=True):
        v, slew, tgt = f5(h)
        m = (d["t"] >= t1 - 0.003) & (d["t"] < min(nxt[0], t1 + WINDOW))
        tt, pp = d["t"][m], d["p"][m]
        if prev is not None and len(tt) > 20 and abs(tgt - prev) > 1:
            out.append(
                {
                    "t0": t1,
                    "t": tt - t1,
                    "p": (pp - pp[0]) * RAD,
                    "cmd": (0.0, v, slew, (tgt - prev) * RAD),
                    "size": abs(tgt - prev) * RAD,
                }
            )
        prev = tgt
    return out


def stream(d: dict, jr: float = 1.0) -> dict:
    """An F5 sine stream (bench track, 250 Hz, acc = 0): its commands, the samples
    from 0.3 s in, each sample's sine amplitude (rad) and J/J0."""
    f = [(t, *f5(h), float(lbl.split(":")[2])) for t, h, lbl in d["cmds"] if h.lower().startswith("f5")]
    t0, m = f[0][0], d["t"] >= f[0][0] + 0.3
    return {
        "cmds": [(t - t0, v, sl, g * RAD) for t, v, sl, g, _ in f],
        "t": d["t"][m] - t0,
        "p": d["p"][m] * RAD,
        "amp": np.radians(np.interp(d["t"][m], [x[0] for x in f], [x[4] for x in f])),
        "jr": jr,
    }


def residuals(x, segs, ff=0.0, acc=1.0, streams=()):
    """Steps: residual / max(step, 2°); streams: residual (less its median: 0x92
    leaves an offset) / the sine's amplitude."""
    p = dict(zip(("td", "kp", "kv"), np.exp(x), strict=True), ff=ff, acc=acc, **FIXED)
    res = []
    for s in streams:
        t, th, _ = simulate(p, s["cmds"], s["t"][-1] + MODEL_DT, s["cmds"][0][3], s["jr"])
        e = np.interp(s["t"], t, th) - s["p"]
        res.append((e - np.median(e)) / s["amp"])
    for s in segs:
        t, th, _ = simulate(p, [s["cmd"]], s["t"][-1] + 0.003 + MODEL_DT, 0.0, s.get("jr", 1.0))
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
    t, th, _ = simulate(p, [(c[0] - t0, c[1], c[2], c[3]) for c in cmds], d["t"][-1] - t0, cmds[0][3])
    sim = dict(d, p=np.interp(d["t"], t + t0, th) / RAD)
    meas, mod = M.m_track(d), M.m_track(sim)
    return [
        {
            "freq_hz": a["freq_hz"],
            "amp_deg": a["amp_deg"],
            "gain_meas": a["gain"],
            "gain_model": b["gain"],
            "phase_meas": a["phase_deg"],
            "phase_model": b["phase_deg"],
        }
        for a, b in zip(meas, mod, strict=True)
    ]


def main(argv: list[str]) -> None:
    global RESULTS
    RESULTS = Path(argv[0]) if argv else RESULTS
    bench = SB.fixed()
    FIXED.update(alpha_units(bench))
    jr = bench["j_b"] / bench["j0"]  # the arm's segments run on J_b: J/J0 ≈ 2.3
    loaded = [dict(s, jr=jr) for n in LOAD_FIT for s in segments(M.load(SB.RES / "raw" / f"{n}__steps.json.gz"))]
    fit_segs, val_segs = load_segs(FIT) + loaded, load_segs(ACC_FIT)
    streams = [stream(M.load(RESULTS / "raw" / f"{BLOCK}__{STREAM}.json.gz"))] + [
        stream(M.load(SB.RES / "raw" / f"{n}__{STREAM}.json.gz"), jr) for n in LOAD_FIT
    ]
    x0 = np.log([0.002, 150.0, 800.0])
    sol = least_squares(residuals, x0, args=(fit_segs, 0.0, 1.0, streams), x_scale=1.0, diff_step=1e-3)  # pyright: ignore[reportArgumentType]  # scipy documents diff_step as array_like: a scalar is the same step on every parameter (the stub is 1-D only)
    rms = lambda r: float(np.sqrt(np.mean(r**2)))  # steps: of the step; streams: of the sine amplitude
    # FF and ACC only act with acc > 0 (ṙ = 0 otherwise): the acc = 240 steps decide them
    grid = [(ff, a) for ff in (0.0, 1.0) for a in np.arange(1.0, 2.51, 0.05)]
    val = {g: rms(residuals(sol.x, val_segs, *g)) for g in grid}
    ff, acc = min(val, key=val.__getitem__)
    p = dict(zip(("td", "kp", "kv"), map(float, np.exp(sol.x)), strict=True), ff=ff, acc=float(acc), **FIXED)
    s = val_segs[len(val_segs) // 2]  # parity trace: one validation step
    t, th, om = simulate(p, [s["cmd"]], 0.05, 0.0)
    kt = DQ.kt_bench(bench)
    out = {
        "source": f"{RESULTS.name}/{BLOCK}",
        "model": (__doc__ or "").split("\n\n")[1],
        "params": {**p, "dt": MODEL_DT},
        "fixed": {
            "j0": bench["j0"] * 1e-7,
            "j_b": bench["j_b"],
            "j_part": bench["j_part"],
            "j_coin": bench["j_coin"],
            "tau_max": bench["tau_max"],
            "p_acc_W": bench["p_acc_W"],
            "p_brk_W": bench["p_brk_W"],
            "source": "mech/servo_bench.py <- " + SB.RES.name,
            "evidence": bench["evidence"],
        },
        "fit": {
            "segments": len(fit_segs),
            "loaded_segments": len(loaded),
            "streams": len(streams),
            "rms_rel": rms(sol.fun),
            "acc_steps_rms_rel": {"nominal (ff=1, acc=1)": val[(1.0, 1.0)], "fitted": val[(ff, acc)]},
        },
        "dq": {
            **DQ.implied_vdc(bench["evidence"]["tw_n4"], bench["tau_max"], kt),
            "kt": kt,
            "source": "hw/motor_dq.py",
            "datasheet": DQ.datasheet(),
        },
        "track": track(p),
        "track_acc_limited": track(p, "track_acc_limited"),
        "parity": {
            "cmd": list(map(float, s["cmd"])),
            "t_end": 0.05,
            "theta": th[::10].tolist(),
            "omega": om[::10].tolist(),
            "every": 10,
        },
    }
    OUT.write_text(json.dumps(out, indent=1))
    print(json.dumps({k: out[k] for k in ("params", "fit", "dq")}, indent=1))
    for r in out["track"] + out["track_acc_limited"]:
        print(
            f"  {r['freq_hz']:5.1f} Hz {r['amp_deg']:4.0f}°  gain {r['gain_meas']:.3f}/{r['gain_model']:.3f}"
            f"  phase {r['phase_meas']:6.1f}/{r['phase_model']:6.1f}"
        )


if __name__ == "__main__":
    main(sys.argv[1:])
