"""Stage 1 of the wall rally: which walls (distance D, azimuth) and aim heights H give a period-1 rally on today's
machine -> design/out/rally/screen.json. Minutes, no plant: the planner itself on the nominal orbit's balls.

Per (D, H, azimuth) cell:
- the nominal orbit (rally/orbit.py): tf, the strike (θ, u), the wall's crossing, the descent's angle from vertical;
- the camera (balance/camera.py, level plate): the frames of the way down from the wall that are in the image, the
  first of them; the plan's estimate is taken GATE s after the later of the wall and that (n_min frames, latency);
- the cycle: strike 1 planned from rest, strike 2 from strike 1's paths (its brake, its way home: the rally's
  steady state, the next ball's estimate GATE s after its wall): feasible, the binding limit, the largest usage
  ratio of the chosen strike (`use`: 1 − it is the margin), its σ_L;
- the basin: strike 2 planned on the nominal ball moved sideways by RINGS mm in N_BASIN directions (its contact
  that far off the orbit's): the fraction plannable per ring, and p_hit = P(plannable) for a contact off by the
  strike's own σ_L (Rayleigh): the per-hit survival the selection maximizes (a rally of mean length 1/(1 − p_hit)).

    sh tools/lane.sh 2 uv run python -m rally.screen [--D 0.25 0.3 …] [--H …] [--az …]
"""

from __future__ import annotations

import argparse
import json
import time
from pathlib import Path

import numpy as np

from balance.ball import BALLS
from balance.camera import Camera
from balance.wall import Wall
from catching.machine import ASSETS
from catching.traj import Path as QPath
from returning.strike import law

from .orbit import Setup
from .plan import RallyPlanner

OUT = Path("design/out/rally")
RADIUS = 140.0  # mm: the plate's
GATE = 4 / 120 + 0.02 + 0.015  # s: n_min frames at 120 fps, the camera's latency, the plan's delay
N_BASIN = 8  # directions per ring
RINGS = (0.0, 20.0, 40.0, 60.0, 80.0, 100.0, 120.0)  # mm: the next contact this far off the orbit's
DS = (0.25, 0.3, 0.4, 0.5, 0.6)
HS = (0.4, 0.6, 0.8, 1.0, 1.25, 1.5)
AZS = tuple(range(0, 360, 45))


def camera() -> Camera:
    return Camera(json.loads((ASSETS / "rig.json").read_text()))


def visible(cam: Camera, track: np.ndarray, t1: float, tf: float, r_mm: float) -> dict:
    """The way down from the wall (orbit track, 1 ms; m): frames at 120 fps in the image, the first one's time."""
    R = np.eye(3)
    ts = np.arange(0.0, tf, 1 / 120)
    seen = []
    for t in ts:
        p = track[min(int(round(t / 1e-3)), len(track) - 1), :3] * 1e3
        seen.append(bool(cam.in_image(cam.project(p, R))))
    seen = np.array(seen)
    down = ts >= t1
    first = ts[down & seen][0] if (down & seen).any() else None
    return {"frames_down": int((down & seen).sum()), "frames_up": int((~down & seen).sum()),
            "first_down": None if first is None else float(first - t1)}


def _state(track, tau):
    x = track[min(int(round(tau / 1e-3)), len(track) - 1)]
    return x[:3] * 1e3, x[3:6] * 1e3


def cycle(pl: RallyPlanner, o: dict, see: float, n_basin: int = 0) -> dict:
    """Strike 1 from rest, strike 2 from its paths (orbit time: 0 at a contact); the basin on strike 2."""
    tr = pl.track
    te = o["t1"] + see + GATE - 0.015  # the estimate's time (its plan in force 15 ms later)
    rest = tuple(QPath(0.0, 0.0).cruise(0.01) for _ in range(3))
    p, v = _state(tr, te)
    s1, i1 = pl.plan(te + 0.015, rest, te, p, v)
    out = {"ok1": s1 is not None, "binding1": i1.get("binding")}
    if s1 is None:
        return {**out, "ok": False, "binding": i1.get("binding")}
    start, te2 = (s1.a, s1.b, s1.s), s1.t_c + te
    s2, i2 = pl.plan(te2 + 0.015, start, te2, p, v)  # the same ball, one period on
    out.update({"ok": s2 is not None, "binding": i2.get("binding")})
    if s2 is None:
        return out
    use = max(s2.use.values())
    out.update({"use": use, "use_by": max(s2.use, key=lambda b: s2.use[b]), "uses": s2.use, "sigma_L": s2.sigma_L,
                "theta": s2.theta, "u": s2.u, "tf_plan": s2.tf, "t_c": s2.t_c - te2, "idle": s2.t_c - s1.t_c})
    if n_basin:
        f = []
        for r in RINGS:
            ok = 0
            for a in np.arange(n_basin) * 2 * np.pi / n_basin:
                sb, _ = pl.plan(te2 + 0.015, start, te2, p + [r * np.cos(a), r * np.sin(a), 0.0], v)
                ok += sb is not None
            f.append(ok / n_basin)
        out.update({"basin": f, "p_hit": p_hit(f, s2.sigma_L)})
    return out


def p_hit(f, sigma_L: float) -> float:
    """P(the next strike plans) with the contact off by a Rayleigh of rms σ_L (2-D): the rings' plannable fractions f
    (linear between rings, 0 past the last) over its density."""
    r = np.linspace(0.0, RINGS[-1], 241)
    s2 = max(sigma_L, 1e-6) ** 2 / 2  # per axis
    w = r / s2 * np.exp(-r * r / (2 * s2))
    return float(np.trapezoid(np.interp(r, RINGS, f) * w, r))


def cell(cam, ball, L, D, H, az, n_basin) -> dict:
    pl = RallyPlanner(ball, L, Setup(Wall(distance=D, azimuth=az), H), cam.center, cam.plate_top, RADIUS)
    o = pl.nominal
    vin = o["v_in"]
    vis = visible(cam, pl.track, o["t1"], o["tf"], ball.radius * 1e3)
    see = vis["first_down"] if vis["first_down"] is not None else o["tf"]
    row = {"D": D, "H": H, "az": az, "tf": o["tf"], "t1": o["t1"], "theta0": o["theta"], "u0": o["u"],
           "descent_deg": float(np.degrees(np.arctan2(np.hypot(vin[0], vin[1]), -vin[2]))),
           "wall_vn": float(abs(o["wall_v_in"][:2] @ pl.W[:2])), **vis}
    return {**row, **cycle(pl, o, see, n_basin)}


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--D", nargs="*", type=float, default=list(DS))
    ap.add_argument("--H", nargs="*", type=float, default=list(HS))
    ap.add_argument("--az", nargs="*", type=float, default=list(AZS))
    ap.add_argument("--basin", type=int, default=N_BASIN)
    ap.add_argument("-o", default=str(OUT / "screen.json"))
    a = ap.parse_args()
    cam, ball = camera(), BALLS["tennis"]
    L = law(ball)
    rows, t0 = [], time.time()
    for D in a.D:
        for H in a.H:
            for az in a.az:
                r = cell(cam, ball, L, D, H, az, a.basin)
                rows.append(r)
                print(f"D {D:.2f} H {H:.2f} az {az:5.1f}  θ0 {r['theta0']:5.1f} u0 {r['u0']:.2f} tf {r['tf']:.2f} "
                      f"desc {r['descent_deg']:4.1f}° down {r['frames_down']:3d}f  "
                      + (f"ok use {r['use']:.2f} ({r['use_by']}) σL {r['sigma_L']:.0f} basin {r.get('p_hit', 0):.4f}"
                         if r["ok"] else f"FAIL {r['binding']}"), flush=True)
    Path(a.o).parent.mkdir(parents=True, exist_ok=True)
    meta = {"ball": "tennis", "law": L.source, "gate_s": GATE, "rings": RINGS, "dirs": a.basin, "s": time.time() - t0}
    Path(a.o).write_text(json.dumps({"meta": meta, "rows": rows}, indent=1, default=float) + "\n")
    print(f"-> {a.o} ({time.time() - t0:.0f} s)")


if __name__ == "__main__":
    main()
