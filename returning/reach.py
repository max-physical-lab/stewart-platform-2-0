"""Return's achievable set: per incoming throw, which targets a strike reaches and how well -> reach.json.

Incoming (INCOMING): the pitcher's throws (host/launch.py, the live Pitcher's solver) from `D` m out at
azimuth 0 (+x), released `H` m above the plate top, aimed at its center with flight time `T` s (D 0: a
drop from rest). The planner (returning/plan.py) is given the true flight `lead` s before the ball
reaches the plate's top (the estimate a camera at 120 fps + 20 ms latency has after its first frames;
`--leads` sweeps it) and the machine at rest at home: an oracle on the estimate, the planner's own limits.
Targets: TARGET_D (m from the axis) × every TARGET_AZ deg, at the plate top's height.

Per (incoming, target): feasible, σ_L (mm: the plan's predicted landing rms: returning/solve.py
Sigmas), and for an infeasible one the limit that binds the candidates nearest to feasible
(plan.py LIMITS: strike, edge, tilt (the certified cone), wall (the sheets' stroke), rate (crank
speed), accel, clear, time (too little lead), reach (no contact in the plate's band)).

    uv run python -m returning.reach [--balls golf pingpong] [--leads 0.1 0.15 0.2 0.3]
"""

from __future__ import annotations

import argparse
import json
import time
from pathlib import Path

import numpy as np

from balance.ball import BALLS
from balance.camera import Camera
from catching.flight import fly
from catching.machine import ASSETS
from catching.traj import Path as QPath
from host import launch

from .plan import Planner
from .strike import law

ROOT = Path(__file__).resolve().parent.parent
OUT = ROOT / "design" / "out" / "return"
INCOMING = [  # (name, D m, H m, T s)
    ("drop 0.5 m", 0.0, 0.5, None), ("lob 1 m", 1.0, 0.6, 0.75), ("toss 1.5 m", 1.5, 0.4, 0.6),
    ("throw 2 m", 2.0, 0.4, 0.55), ("flat 2 m", 2.0, 0.2, 0.4), ("throw 3 m", 3.0, 0.5, 0.65)]
TARGET_D = [0.25, 0.5, 0.75, 1.0, 1.5, 2.0, 2.5, 3.0, 4.0]
TARGET_AZ = 15.0
LEAD = 0.2  # s


def setup() -> tuple[Camera, float]:
    cam = Camera(json.loads((ASSETS / "rig.json").read_text()))
    return cam, 30.0


def incoming(cam, z_b, ball, D, H, T) -> tuple[np.ndarray, np.ndarray, np.ndarray]:
    """(t s, p (n, 3) mm, v mm/s) of the throw, t 0 at the release; aimed at the plate's center, 40 mm above."""
    top = cam.center + [0, 0, z_b + cam.plate_top]
    aim = top + [0, 0, ball.radius * 1e3]
    hand = aim + [D * 1e3, 0, H * 1e3]
    v0 = np.zeros(3) if T is None else launch.solve(hand * 1e-3, aim * 1e-3, "time", T, ball)[0]
    t, p, v = fly(hand * 1e-3, v0, ball, dt=1e-3, t_max=3.0, z_stop=(top[2] - 200) * 1e-3)
    return t, p[:, 0] * 1e3, v[:, 0] * 1e3


def one(pl: Planner, t, p, v, top_z: float, lead: float, wait=(0.0, 0.0, 0.0)) -> tuple[dict | None, dict]:
    k = int(np.argmax((p[:, 2] - pl.r <= top_z) & (v[:, 2] < 0)))
    t_arr = t[k]
    e = max(0, int(np.searchsorted(t, t_arr - lead)) - 1)
    start = tuple(QPath(w, t[e]).cruise(t[e] + 1e-3) for w in wait)
    st, info = pl.plan(t[e] + 1e-3, start, t[e], p[e], v[e])
    return (None if st is None else {"sigma": st.sigma_L, "theta": st.theta, "phi": st.phi, "u": st.u, "tf": st.tf,
                                      "use": st.use}), info


def sweep(name: str, leads: list[float]) -> dict:
    ball = BALLS[name]
    cam, z_b = setup()
    top = cam.center + [0, 0, z_b + cam.plate_top]
    out = {"ball": name, "target_d": TARGET_D, "target_az": list(np.arange(0, 360, TARGET_AZ)), "lead": LEAD, "incoming": []}
    for label, D, H, T in INCOMING:
        t, p, v = incoming(cam, z_b, ball, D, H, T)
        k = int(np.argmax((p[:, 2] - ball.radius * 1e3 <= top[2]) & (v[:, 2] < 0)))
        rec = {"label": label, "D": D, "H": H, "T": T, "v_in": v[k].tolist(), "speed": float(np.linalg.norm(v[k])),
               "descent_deg": float(np.degrees(np.arctan2(-v[k, 2], np.hypot(*v[k, :2])))), "grid": []}
        for d in TARGET_D:
            row = []
            for az in out["target_az"]:
                a = np.radians(az)
                pl = Planner(ball, law(ball), top + [d * 1e3 * np.cos(a), d * 1e3 * np.sin(a), 0], cam.center,
                             cam.plate_top, 140.0)
                st, info = one(pl, t, p, v, top[2], LEAD)
                row.append({"ok": st is not None, **(st or {}), "binding": info.get("binding")})
            rec["grid"].append(row)
        # lead sweep: the shortest lead that still reaches the target 1 m on, away from the thrower (az 180)
        pl = Planner(ball, law(ball), top + [-1000.0, 0, 0], cam.center, cam.plate_top, 140.0)
        rec["leads"] = [{"lead": L, **(lambda r: {"ok": r[0] is not None, "sigma": r[0] and r[0]["sigma"],
                                                  "binding": r[1].get("binding")})(one(pl, t, p, v, top[2], L))}
                        for L in leads]
        ok = sum(c["ok"] for r in rec["grid"] for c in r)
        print(f"{name} {label}: |v| {rec["speed"] / 1e3:.2f} m/s at {rec['descent_deg']:.0f}°: {ok}/{len(TARGET_D) * len(out['target_az'])} "
              f"targets; best σ_L {min((c['sigma'] for r in rec['grid'] for c in r if c['ok']), default=float('nan')):.0f} mm", flush=True)
        out["incoming"].append(rec)
    return out


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--balls", nargs="*", default=["golf", "pingpong"])
    ap.add_argument("--leads", nargs="*", type=float, default=[0.06, 0.08, 0.1, 0.13, 0.16, 0.2, 0.3])
    a = ap.parse_args()
    OUT.mkdir(parents=True, exist_ok=True)
    t0 = time.time()
    res = {name: sweep(name, a.leads) for name in a.balls}
    (OUT / "reach.json").write_text(json.dumps(res))
    print(f"-> {OUT / 'reach.json'} ({time.time() - t0:.0f} s)")


if __name__ == "__main__":
    main()
