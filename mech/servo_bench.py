"""The SERVO42D's torque scale from the printed-load bench, computed from raw data.

    uv run python -m mech.servo_bench

bench/results/2026-10-17-servo42d-load (docs/hardware/servo42d-model.md §9):
the printed arm (bench/load/motor_test.step, weighed 10.0 g) with n NT$10
coins in each cup, vFOC [1024,10,0,0], encoder 0x31 at 1 kHz.
- J_coin, J_part: STEP geometry × weighed mass (bench/load_inertia).
- J_b = J0 + J_part: acc = 0 F6 starts at 1 A, n = 0/2/4 — 1/α_ramp is
  linear in the added inertia (bench/load_report); J0 = J_b − J_part
  (uniform density in the part: its split is the J0 uncertainty, 80–165).
- τ_max (3 A): α_ramp × (J_b + 2n·J_coin) on the coin loads (n = 2, 4);
  the bare-arm n = 0 is lower (its ramp is too short to saturate).
- P_acc, P_brk: speed–torque steps (`tw`, ±500 RPM at acc = 0 from 500 and
  1000 RPM), n = 4 only: its ramps last 27–80 ms. n = 0's last 6–9 ms,
  inside the 3 ms rotor–arm coupling transient, and read 19–21 W: reported,
  not used (a scoring tool since removed checked the model on them).
"""

from __future__ import annotations

import json
from pathlib import Path

import numpy as np

from bench import load_report as LR
from bench import metrics as M
from bench.load_inertia import STEP, geometry, model

ROOT = Path(__file__).resolve().parent.parent
RES = ROOT / "bench" / "results" / "2026-10-17-servo42d-load"
PART_G = 10.0  # g, the printed arm on a 0.1 g scale (servo42d-model.md §9 L2)
G = 1e-7  # g·cm² -> kg·m²
J_B_DOC, J_COIN_DOC = 293.0, 193.8  # g·cm², what this module computes (for an old servo.json without them)
MA = 3000  # the machine's current
TW_MIN_RPM = 500  # the voltage-limited band (2 A and 3 A agree above it)


def ramp(d: dict, t1: float, t2: float, w0: float, w1: float):
    """Speed ramp from w0 to w1 (rad/s) after a command at t1: linear fit from 3 ms after
    the start (the coupling transient) to 90 % of the change -> (|α|, mean |ω|, ms) or None."""
    tt, pp = M.window(d, t1, t2)
    v = np.diff(pp) / np.diff(tt) / M.CPR * 2 * np.pi
    tv = (tt[1:] + tt[:-1]) / 2
    x, span = (v - w0) * np.sign(w1 - w0), abs(w1 - w0)
    on = np.nonzero(x > 0.05 * span)[0]
    if not len(on):
        return None
    top = np.nonzero((x >= 0.9 * span) & (tv > tv[on[0]] + 0.003))[0]
    if not len(top):
        return None
    m = (tv >= tv[on[0]] + 0.003) & (tv <= tv[top[0]])
    if m.sum() < 4:
        return None
    return abs(np.polyfit(tv[m], v[m], 1)[0]), float(np.mean(np.abs(v[m]))), (tv[top[0]] - tv[on[0]]) * 1e3


def speed_torque(n: int, j_total: float, ma: int = MA) -> list[dict]:
    """Each tw step of n{n}_tw_{ma}: {kind up|down, ω rad/s, τ N·m, P W, ms}."""
    d = M.load(RES / "raw" / f"n{n}_tw_{ma}__speed_torque.json.gz")
    cm, out = d["cmds"], []
    for i, (t, _, lbl) in enumerate(cm):
        f = lbl.split(":")
        if f[0] != "tw" or f[2] == "base":
            continue
        b, tgt = int(f[1]), int(f[3])
        w0 = b if f[2] == "up" else b + int(np.sign(b)) * 500
        t2 = cm[i + 1][0] if i + 1 < len(cm) else d["t"][-1]
        r = ramp(d, t, t2, w0 * np.pi / 30, tgt * np.pi / 30)
        if r and r[1] * 30 / np.pi >= TW_MIN_RPM:
            tau = r[0] * j_total * G
            out.append({"kind": f[2], "rpm": r[1] * 30 / np.pi, "tau": tau, "P": tau * r[1], "ms": r[2]})
    return out


def fixed() -> dict:
    """{j0, j_b, j_part, j_coin (g·cm²), tau_max N·m, p_acc_W, p_brk_W} + the evidence behind them."""
    md = model(geometry(STEP), PART_G)
    tab = LR.accel_table(RES / "raw", 500)
    fits = LR.fit(tab, md, "ramp")
    ma_b = min(ma for ma, r in fits.items() if len(r["n"]) >= 3 and r["resid_pct"] < 5)
    jb = fits[ma_b]["J_b"]
    taus = LR.torque_by_point(tab, md, jb)
    tau_max = float(np.mean([taus[(n, MA)] for n in (2, 4) if (n, MA) in taus]))
    jc = md["J_coin"]
    tw4 = speed_torque(4, jb + 8 * jc)
    p_acc = float(np.mean([r["P"] for r in tw4 if r["kind"] == "up"]))
    p_brk = float(np.mean([r["P"] for r in tw4 if r["kind"] == "down"]))
    tw0 = speed_torque(0, jb)
    return {
        # j0 in whole g·cm² (±40 from the part's split); twin/massmodel.py ASSUMED carries the same number
        "j0": float(round(jb - md["J_part"])), "j_b": jb, "j_part": md["J_part"], "j_coin": jc,
        "tau_max": tau_max, "p_acc_W": p_acc, "p_brk_W": p_brk,
        "evidence": {
            "j_b_fit": {"mA": ma_b, "n": fits[ma_b]["n"], "resid_pct": fits[ma_b]["resid_pct"]},
            "tau_by_point": {f"n{n} {ma} mA": t for (n, ma), t in sorted(taus.items())},
            "tw_n4": tw4, "tw_n0_unused": tw0,
        },
    }


def main() -> None:
    f = fixed()
    ev = f.pop("evidence")
    print(json.dumps(f, indent=1))
    for k in ("tw_n4", "tw_n0_unused"):
        print(k)
        for r in ev[k]:
            print(f"  {r['kind']:4s} {r['rpm']:6.0f} RPM  τ {r['tau']:.3f} N·m  P {r['P']:5.1f} W  {r['ms']:3.0f} ms")
    print(json.dumps({k: ev[k] for k in ("j_b_fit", "tau_by_point")}, indent=1))


if __name__ == "__main__":
    main()
