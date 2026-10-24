"""The capability map: which throws are catchable, and by which limit.

Throws from distance D (m, 0 = a drop from straight above) at elevation α,
released H m above the plate top (home), aimed at the plate center
(observe.throws). Each is checked against three limits:
- vertical: the touch-down speed v_z ≤ the fastest the oracle caught on the
  plant (design/out/catching/oracle.json: docked, no drive tripped, landed
  at ≤ LAND_OK, hop ≤ HOP_OK, and its first touch's Hertz peak force within
  the acrylic's: catching/drop.py), below its first failure;
- tangential: v_h rolls out on the plate tilted at the balancer's cap
  within ROLL_L (impact.roll_out), else one mirror touch (impact.
  mirror_capability) within the tilt cone (home: motion_space.json) kills it;
- camera: the CRB (observe.crb) on the touch prediction from the frames
  exposed by the commit time (touch − lead − latency) meets REQ. lead = the
  plate's stroke from rest (LEAD_STROKE) + its tilt (2θ/ω_tilt).

    uv run python -m catching.capability [-o design/out/catching]
"""

from __future__ import annotations

import argparse
import json
import math
from pathlib import Path

import numpy as np

from balance.ball import BALLS

from .drop import allowed_force, drops, peak_force
from .impact import mirror_capability, roll_out
from .machine import assets, home_z, normal_cap, speed_cap, tilt_cone, wait_z
from .observe import Onboard, Stereo, crb, throws

DS = [0.0, 0.3, 0.5, 1.0, 1.5, 2.0, 3.0]  # m
ALPHAS = [20, 30, 40, 50, 60, 70, 80, 88]  # deg
H = 0.3  # m: release above the plate top
HOP_OK = 4.0  # mm: the open-loop floor is 2–3.6 (the drives' jitter during the ease)
LAND_OK = 150.0  # mm/s closing speed at the dock's landing
ROLL_L = 0.10  # m of plate the ball may roll out on (half the visible span)
LEAD_STROKE = 0.085  # s: oracle's stroke from rest (ramp ~0.05 + half window 0.015) + margin
REQ = {"sd_t_ms": 5.0, "sd_xy_mm": 15.0, "sd_dir_deg": 1.0, "sd_speed_pct": 10.0}
CAMERAS = {"onboard": {}, "onboard-pessimistic": {"sigma_px": 1.0, "sigma_d": 2.0}, "stereo": None}


def vz_max(oracle: list, ball: str) -> float:
    """Fastest touch-down (m/s) the oracle caught (module doc), below its first failure."""
    rows = sorted((r for r in oracle if r["ball"] == ball and r["mode"] == "catch"), key=lambda r: r["v_imp"])
    best, p_ok = 0.0, allowed_force()
    for r in rows:
        if "error" in r or not r["docked"] or r.get("tripped") or r.get("hop_mm") is None:
            break
        # the hardest impact: the touches' planned speeds; a hold lets the ball (≤ v_imp) hit the still plate
        v1 = max((r.get("touch_v_rel") or []) + ([r["v_imp"]] if r.get("holds") else []), default=0.0)
        if r["hop_mm"] > HOP_OK or (r.get("land_v_rel") or 0.0) > LAND_OK or peak_force(BALLS[ball], v1 / 1e3) > p_ok:
            break
        best = r["v_imp"] / 1e3
    return best


def tilt_table():
    th = np.linspace(0, 36, 19)
    caps = np.array([normal_cap(t) for t in th]) / 1e3
    return lambda t: np.interp(t, th, caps)


def classify(ball: str, cam_name: str, oracle: list, tilt_max: float) -> list[dict]:
    rig, _ = assets()
    b = BALLS[ball]
    z0 = wait_z()
    on = Onboard.from_rig(rig, pose_z_mm=z0)
    D, A = np.meshgrid([d for d in DS if d > 0], ALPHAS, indexing="ij")
    th = throws(D, A, H, on.top, b)
    reach = np.isfinite(th["speed"])
    dr = drops([H], on.top)  # D = 0: a drop on the camera's axis (α plotted as 90)
    th = {k: np.concatenate([dr[k], v[reach]]) for k, v in th.items()}
    cap = tilt_cone()["balance_cap"][ball]
    v_roll = np.linspace(0.01, 3, 600)
    v_roll = v_roll[roll_out(v_roll, math.radians(cap), b.mu_s, b.k) <= ROLL_L].max()  # sustained contact: μ_s (b.mu: the impact map)
    probe = crb(th, on, b, on.top, LEAD_STROKE)  # the touch velocity (any camera gives it)
    vt = probe["v_touch"]
    vh, vz = np.hypot(vt[:, 0], vt[:, 1]), -vt[:, 2]
    mir = mirror_capability(vh, vz, b.restitution, b.mu, b.k, tilt_max, tilt_table())
    rolls = vh <= v_roll
    theta = np.where(rolls, 0.0, mir["theta_deg"])
    omega = speed_cap([0, 0, home_z(), 0, 0, 0], [0, 0, 0, 0, 1, 0])  # deg/s
    lead = LEAD_STROKE + 2 * theta / omega
    spec = CAMERAS[cam_name]
    cam = Stereo() if spec is None else Onboard.from_rig(rig, pose_z_mm=z0, **spec)
    r = crb(th, cam, b, on.top, lead)
    vz_ok = vz_max(oracle, ball)
    out = []
    for i in range(len(th["D"])):
        limits = []
        if not all(r[k][i] <= REQ[k] for k in REQ):
            limits.append("camera")
        if vz[i] > vz_ok:
            limits.append("vertical")
        if not (rolls[i] or mir["ok"][i]):
            limits.append("tangential")
        out.append({"ball": ball, "camera": cam_name, "D": float(th["D"][i]) if th["D"][i] > 1e-3 else 0.0,
                    "alpha": float(th["alpha"][i]), "speed": float(th["speed"][i]), "vh": float(vh[i]),
                    "vz": float(vz[i]), "tilt_deg": float(theta[i]), "lead_s": float(lead[i]),
                    "in_view_s": float(r["in_view_s"][i]), "frames": int(r["frames_used"][i]),
                    **{k: float(r[k][i]) for k in REQ}, "limits": limits, "ok": not limits})
    return out


def main() -> None:
    ap = argparse.ArgumentParser(description="catching capability map")
    ap.add_argument("-o", "--out", default="design/out/catching")
    ap.add_argument("--tilt", type=float, default=None, help="tilt cone, deg (default: motion_space home cone)")
    a = ap.parse_args()
    out = Path(a.out)
    oracle = json.loads((out / "oracle.json").read_text())
    tilt = a.tilt or tilt_cone()["cone"]
    rows = [r for ball in BALLS for cam in CAMERAS for r in classify(ball, cam, oracle, tilt)]
    meta = {"tilt_max_deg": tilt, "H_m": H, "req": REQ, "vz_max": {b: vz_max(oracle, b) for b in BALLS},
            "lead_stroke_s": LEAD_STROKE, "roll_l_m": ROLL_L}
    (out / f"capability{'' if a.tilt is None else f'-tilt{a.tilt:g}'}.json").write_text(
        json.dumps({"meta": meta, "throws": rows}, indent=1))
    for r in rows:
        if r["camera"] == "onboard":
            print(r["ball"], r["D"], r["alpha"], "ok" if r["ok"] else r["limits"])


if __name__ == "__main__":
    main()
