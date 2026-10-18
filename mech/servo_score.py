"""Score the SERVO42D model against every bench dataset it can be held to.

    uv run python -m mech.servo_score [servo.json …] [--json out.json]

Each servo.json (default web/assets/servo.json, the live sim's) is run
through mech/servo_fit.simulate — the model balance/servo.py and
web/sim/servo.js are pinned to — with the bench's own command streams, on
the bench's inertia (J/J0: no-load rotor 1; printed load n coins a side
J_b + 2n·J_coin, mech/servo_bench.py). All vFOC 3000 mA, PID [1024,10,0,0]
(the machine's setting):

- steps (F5): relative RMS (residual / max(step, 2°), the fit's metric),
  absolute RMS °, median overshoot measured / model (steps ≥ 10°).
- track (F5 stream 250 Hz): position RMS ° (constant offset removed: 0x92
  leaves one), worst |Δgain| and |Δphase| over the sine groups.
- F6 (speed starts, speed–torque steps): speed RMS (RPM, 4 ms differences)
  over 0.1 s after each command, and the peak speed measured / model.
  F6 is not in the live sim; it tests the torque ceiling and voltage limit
  at speeds the F5 data never reach.
"""

from __future__ import annotations

import argparse
import json
from pathlib import Path

import numpy as np

from bench import metrics as M
from mech import servo_bench as SB
from mech import servo_fit as SF

ROOT = Path(__file__).resolve().parent.parent
ID3 = ROOT / "bench" / "results" / "2026-10-17-servo42d-id3" / "raw" / f"{SF.BLOCK}__"
LOAD = ROOT / "bench" / "results" / "2026-10-17-servo42d-load" / "raw"
F6_ACC = 1.06  # F6 acc runs 5–7 % above the MKS formula (id3 §6)
WIN = 0.1  # s scored after each F6 command
RPM = SF.RPM

# (name, kind, file, coins a side or None for the bare rotor, used in the fit)
DATASETS = [
    ("id3 steps 3000 RPM", "steps", ID3.with_name(ID3.name + "steps_3000_acc0.json.gz"), None, True),
    ("id3 steps 1000 RPM", "steps", ID3.with_name(ID3.name + "steps_1000_acc0.json.gz"), None, True),
    ("id3 steps 300 RPM", "steps", ID3.with_name(ID3.name + "steps_300_acc0.json.gz"), None, True),
    ("id3 steps acc240", "steps", ID3.with_name(ID3.name + "steps_3000_acc240.json.gz"), None, True),
    ("id3 track", "track", ID3.with_name(ID3.name + "track.json.gz"), None, True),
    ("id3 track acc240", "track", ID3.with_name(ID3.name + "track_acc_limited.json.gz"), None, False),
    ("id3 F6 starts", "f6", ID3.with_name(ID3.name + "accel.json.gz"), None, False),
] + [(f"n{n} {k} {cap}", k, LOAD / f"n{n}_vfoc_3000_{cap}__{k}.json.gz", n, n == 0)
     for n, cap in ((0, "r500"), (0, "r1000"), (2, "r500"), (4, "r500")) for k in ("steps", "track")] + [
    (f"n{n} F6 starts", "f6", LOAD / f"n{n}_vfoc_3000_r500__accel.json.gz", n, False) for n in (0, 2, 4)] + [
    (f"n{n} speed–torque", "f6", LOAD / f"n{n}_tw_3000__speed_torque.json.gz", n, False) for n in (0, 4)]


def f6(h: str) -> tuple[float, float]:
    """F6 frame hex -> (signed speed rad/s, slew rad/s² or inf)."""
    b1, b2, acc = int(h[2:4], 16), int(h[4:6], 16), int(h[6:8], 16)
    v = ((b1 & 0x0F) << 8 | b2) * (1 if b1 & 0x80 else -1)
    return v * RPM, np.inf if acc == 0 else 20000 / (256 - acc) * RPM * F6_ACC


def rms(x) -> float:
    return float(np.sqrt(np.mean(np.square(x)))) if len(x) else float("nan")


def score_steps(p, d, jr) -> dict:
    res, ab, over = [], [], []
    for s in SF.segments(d):
        t, th, _ = SF.simulate(p, [s["cmd"]], s["t"][-1] + 0.003 + SF.DT, 0.0, jr)
        m = np.interp(s["t"], t, th)
        res.append((m - s["p"]) / max(s["size"], 2 * np.pi / 180))
        ab.append(m - s["p"])
        if s["size"] >= np.radians(10):
            sg = np.sign(s["cmd"][3])
            over.append(((sg * s["p"]).max() / s["size"] - 1, (sg * m).max() / s["size"] - 1))
    o = np.array(over).reshape(-1, 2) * 100
    return {"n": len(res), "rel_rms": rms(np.concatenate(res)), "rms_deg": float(np.degrees(rms(np.concatenate(ab)))),
            "overshoot_pct": [float(np.median(o[:, 0])), float(np.median(o[:, 1]))] if len(o) else None}


def score_track(p, d, jr) -> dict:
    cmds = [(t, *SF.f5(h)[:2], SF.f5(h)[2] * SF.RAD) for t, h, _ in d["cmds"] if h.lower().startswith("f5")]
    t0 = cmds[0][0]
    t, th, _ = SF.simulate(p, [(c[0] - t0, c[1], c[2], c[3]) for c in cmds], d["t"][-1] - t0, cmds[0][3], jr)
    sim = np.interp(d["t"], t + t0, th) / SF.RAD
    live = d["t"] >= t0
    e = (sim - d["p"])[live]
    meas, mod = M.m_track(d), M.m_track(dict(d, p=sim))
    return {"rms_deg": float(np.std(e) / M.DEG),
            "dgain": max(abs(a["gain"] - b["gain"]) for a, b in zip(meas, mod)),
            "dphase": max(abs((a["phase_deg"] - b["phase_deg"] + 180) % 360 - 180) for a, b in zip(meas, mod)),
            "groups": [[a["freq_hz"], a["amp_deg"], a["gain"], b["gain"], a["phase_deg"], b["phase_deg"]]
                       for a, b in zip(meas, mod)]}


def score_f6(p, d, jr) -> dict:
    """Each F6 run from rest: simulate its commands until the stop settles."""
    sends = [(t, h, lbl) for t, h, lbl in d["cmds"] if h.lower().startswith("f6")]
    starts = [i for i, (_, _, lbl) in enumerate(sends) if lbl != "F6stop" and (i == 0 or sends[i - 1][2] == "F6stop")]
    err, peaks = [], []
    for i in starts:
        j = next((k for k in range(i, len(sends)) if sends[k][2] == "F6stop"), len(sends) - 1)
        t0, t1 = sends[i][0], min(sends[j][0] + 0.5, d["t"][-1])
        cmds = [(t - t0, *f6(h), None) for t, h, _ in sends[i:j + 1]]
        t, th, _ = SF.simulate(p, cmds, t1 - t0, 0.0, jr)
        tt, pp = M.window(d, t0 - 0.002, t1)
        mp = np.interp(tt - t0, t, th) / SF.RAD + pp[0]
        tv, vm = M.rpm(tt, pp, 0.004)
        _, vs = M.rpm(tt, mp, 0.004)
        for t_c, _, _ in sends[i:j + 1]:
            w = (tv >= t_c) & (tv < t_c + WIN)
            err.append(vs[w] - vm[w])
        run = (tv >= t0) & (tv < sends[j][0])
        peaks.append((np.abs(vm[run]).max(), np.abs(vs[run]).max()))
    pk = np.array(peaks)
    return {"runs": len(starts), "speed_rms_rpm": rms(np.concatenate(err)),
            "peak_rpm_meas_model": [float(np.median(pk[:, 0])), float(np.median(pk[:, 1]))]}


SCORERS = {"steps": score_steps, "track": score_track, "f6": score_f6}


def score(js: dict) -> dict:
    p, j0 = js["params"], js["fixed"]["j0"] / SB.G
    jb, jc = js["fixed"].get("j_b", SB.J_B_DOC), js["fixed"].get("j_coin", SB.J_COIN_DOC)
    out = {}
    for name, kind, f, n, fit in DATASETS:
        jr = 1.0 if n is None else (jb + 2 * n * jc) / j0
        out[name] = {"kind": kind, "j_ratio": jr, "in_fit": fit, **SCORERS[kind](p, M.load(f), jr)}
    return out


def line(name: str, r: dict) -> str:
    k = r["kind"]
    if k == "steps":
        o = r["overshoot_pct"]
        return (f"{name:24s} J/J0 {r['j_ratio']:5.2f}  rel {r['rel_rms']:.3f}  {r['rms_deg']:6.2f}°"
                + (f"  overshoot {o[0]:5.1f}/{o[1]:5.1f} %" if o else ""))
    if k == "track":
        return (f"{name:24s} J/J0 {r['j_ratio']:5.2f}  {r['rms_deg']:6.2f}°  |Δgain| ≤ {r['dgain']:.3f}"
                f"  |Δphase| ≤ {r['dphase']:5.1f}°")
    pk = r["peak_rpm_meas_model"]
    return (f"{name:24s} J/J0 {r['j_ratio']:5.2f}  speed {r['speed_rms_rpm']:6.1f} RPM"
            f"  peak {pk[0]:6.0f}/{pk[1]:6.0f} RPM")


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("models", nargs="*", type=Path, default=[SF.OUT])
    ap.add_argument("--json", type=Path)
    a = ap.parse_args()
    allres = {}
    for path in a.models:
        res = allres[str(path)] = score(json.loads(path.read_text()))
        print(f"== {path}")
        for name, r in res.items():
            print("  " + ("*" if r["in_fit"] else " ") + line(name, r))
    if a.json:
        a.json.write_text(json.dumps(allres, indent=1))


if __name__ == "__main__":
    main()
