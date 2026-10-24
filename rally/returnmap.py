"""The wall rally's hit-to-hit return map, linearized (stage 1, no plant) -> design/out/rally/returnmap.json.

One hit as the planner and the physics see it, the machine following its plan exactly:
- the planner plans the incoming ball from its estimate (truth + the estimate's error) with its model (the fitted
  law, the wall's e_w as believed, a level plate, the incoming spin 0: returning/plan.py's);
- the truth: the ball flies (rally/nbwall.py, the true wall) until it reaches the plate as planned (its top along
  the plan's s path, the true normal: the plan's tilted by the level error), the strike is returning/strike.py's
  forward map with the true law (e × κ) and the ball's true spin, the ball flies off the true wall and comes down
  through the target's height: the next contact's offset from the nominal one (mm, in the wall's frame: along its
  normal ξ, across it η) and the next incoming velocity.
State x = (ξ, η) of the contact. J = ∂x_{k+1}/∂x_k (the ball moved sideways by δ at its estimate: its contact by
≈ δ) and S = ∂x_{k+1}/∂(error) for the estimate's velocity (per axis), its position, κ (the plate's e), e_w, the
level (per axis), and the spin the planner leaves out. Deadbeat: J ≈ 0, so x's spread is S·Σ·Sᵀ, hit by hit
(nothing compounds). The comparison (`fixed`): Return's planner aimed at the fixed wall point (the master's
first draft): its J has the lateral eigenvalue −t₂/t₁ (the way back over the way out: |·| > 1 when e_w < 1).

    sh tools/lane.sh 1 uv run python -m rally.returnmap [--D 0.3 --H 1.0 --az 0]
"""

from __future__ import annotations

import argparse
import json
from dataclasses import replace

import numpy as np

from balance.ball import BALLS
from balance.wall import Wall
from catching.traj import Path as QPath
from returning.limits import geometry, tilt_n
from returning.plan import Planner
from returning.strike import law as fitted, strike

from . import nbwall
from .orbit import Setup
from .plan import Dribble, RallyPlanner
from .screen import GATE, OUT, RADIUS, camera

ERR = {"v_x": 50.0, "v_y": 50.0, "v_z": 50.0, "p": 2.0, "kappa": 0.025, "e_w": 0.03, "level_x": 0.25,
       "level_y": 0.25, "spin": 0.2}  # mm/s, mm, relative, relative, deg, relative (the spin predicted): one σ each


def frame(W) -> np.ndarray:
    """(2, 3): ξ (the wall's normal, into the room) and η (across it), horizontal."""
    return np.array([[W[0], W[1], 0.0], [-W[1], W[0], 0.0]])


Z3 = np.zeros(3)
NO_ERR = (Z3, Z3)


def hit(pl: Planner, ball, truth: dict, p, v, w, te: float, T, est=NO_ERR):
    """One hit (mm, mm/s, rad/s; host time te of the estimate; T the nominal next contact, its height the plane).
    truth: W (the wall), law, level (deg, 2), spin (the planner's belief of w). -> (the next contact (3,) mm, its v
    (3,) mm/s) or (None, None)."""
    rest = tuple(QPath(0.0, 0.0).cruise(0.01) for _ in range(3))
    pl.spin = truth["spin"]  # (the planner's: what the host predicts the ball's spin to be)
    st, _ = pl.plan(te + 0.015, rest, te, p + est[0], v + est[1])
    if st is None:
        return None, None
    cd, cl = nbwall.coeffs(ball)
    W, dt = truth["W"], 2.5e-4
    X = nbwall.track(p * 1e-3, v * 1e-3, w, cd, cl, dt, int(1.5 / dt), W)
    t = te + dt * np.arange(len(X))
    a, b = st.a.at(st.t_c), st.b.at(st.t_c)
    n = tilt_n(a + truth["level"][0], b + truth["level"][1])
    _, O = geometry(pl.center, pl.z_b, a, b, np.array([st.s.at(x) for x in t]), pl.top)
    gap = ((X[:, :3] * 1e3 - O) * n).sum(-1) - ball.radius * 1e3
    k = np.flatnonzero((gap <= 0) & (t > st.t_c - 0.05))
    if not k.size:
        return None, None
    k = k[0]
    out = strike(X[k, 3:6], X[k, 6:9], n, st.s.at(t[k], 1) * 1e-3, truth["law"], ball)
    Y = nbwall.track(X[k, :3], out["v"], out["w"], cd, cl, dt, int(2.0 / dt), W)
    z = T[2] * 1e-3
    j = np.flatnonzero((Y[1:, 2] < z) & (Y[:-1, 2] >= z) & (Y[1:, 5] < 0))
    if not j.size:
        return None, None
    j = j[0]
    y = Y[j] + (Y[j, 2] - z) / (Y[j, 2] - Y[j + 1, 2]) * (Y[j + 1] - Y[j])
    return y[:3] * 1e3, y[3:6] * 1e3


def study(setup: Setup, fixed: bool = False, d: float = 5.0) -> dict:
    """J, S at the setup's nominal orbit; fixed: Return's planner aimed at the wall's point (the comparison)."""
    cam, ball = camera(), BALLS["tennis"]
    L = fitted(ball)
    pl = pl0 = RallyPlanner(ball, L, setup, cam.center, cam.plate_top, RADIUS)
    o, T = pl.nominal, pl.T
    if fixed:  # the outgoing flight ends at the face's point at H (before the wall: Return's own flight)
        top0 = pl.z_b + cam.plate_top
        aim = cam.center - setup.wall.out() * (setup.wall.distance - ball.radius) * 1e3 + [0, 0, top0 + setup.height * 1e3]
        pl = Dribble(ball, L, setup, cam.center, cam.plate_top, RADIUS)  # (Return's outgoing flight, the spin known)
        pl.T, pl.tfs = aim, o["t1"] * (1 + np.linspace(-0.25, 0.25, 11))
    te = o["t1"] + 0.06
    x = pl0.track[int(round(te / 1e-3))]
    p, v, w = x[:3] * 1e3, x[3:6] * 1e3, x[6:9]
    truth = {"W": nbwall.wall_params(setup.wall, cam.center, ball), "law": L, "level": (0.0, 0.0), "spin": w}
    E = frame(truth["W"])

    def nxt(dp=Z3, tr=truth, est=NO_ERR, ww=w):
        c, vn = hit(pl, ball, tr, p + dp, v, ww, te, T, est)
        return None if c is None else np.concatenate([E @ (c - T), vn])

    x0 = nxt()
    if x0 is None:
        return {"ok": False}
    cols = [nxt(dp=d * e) for e in E]
    if any(c is None for c in cols):
        return {"ok": False, "x0": x0.tolist()}
    J = np.stack([(c - x0)[:2] / d for c in cols], -1)
    S = {}
    for k, s in ERR.items():
        if k.startswith("v_"):
            dv = np.zeros(3)
            dv["xyz".index(k[2])] = s
            r = nxt(est=(np.zeros(3), dv))
        elif k == "p":
            r = nxt(est=(np.array([s, s, s]) / np.sqrt(3), np.zeros(3)))
        elif k == "kappa":
            r = nxt(tr={**truth, "law": replace(L, e_val=tuple(np.array(L.e_val) * (1 + s)))})
        elif k == "e_w":
            W2 = truth["W"].copy()
            W2[nbwall.EW] *= 1 + s
            r = nxt(tr={**truth, "W": W2})
        elif k.startswith("level"):
            r = nxt(tr={**truth, "level": (s, 0.0) if k[-1] == "x" else (0.0, s)})
        else:  # the ball spinning (1 + σ) × what the planner predicts
            r = nxt(ww=w * (1 + s))
        S[k] = None if r is None else (r[:2] - x0[:2]).tolist()
    Sm = np.array([s for s in S.values() if s is not None])
    return {"ok": True, "J": J.tolist(), "eig": [[float(z.real), float(z.imag)] for z in np.linalg.eigvals(J)], "x0": x0.tolist(), "S": S,
            "spread_rms": float(np.sqrt((Sm ** 2).sum())), "t1": o["t1"], "tf": o["tf"]}


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--D", type=float, default=0.3)
    ap.add_argument("--H", type=float, default=1.0)
    ap.add_argument("--az", type=float, default=0.0)
    a = ap.parse_args()
    s = Setup(Wall(distance=a.D, azimuth=a.az), a.H)
    out = {"setup": {"D": a.D, "H": a.H, "az": a.az}, "err_sigma": ERR, "gate_s": GATE,
           "deadbeat": study(s), "fixed": study(s, fixed=True)}
    for k in ("deadbeat", "fixed"):
        r = out[k]
        if r["ok"]:
            print(f"{k}: J {np.round(r['J'], 3).tolist()} eig (re, im) {np.round(r['eig'], 3).tolist()} x0 "
                  f"{np.round(r['x0'][:2], 1).tolist()} spread {r['spread_rms']:.1f} mm")
            print("   S (mm per σ):", {k2: None if v is None else np.round(v, 1).tolist() for k2, v in r["S"].items()})
    f = OUT / f"returnmap_D{a.D:g}_H{a.H:g}_az{a.az:g}.json"
    f.parent.mkdir(parents=True, exist_ok=True)
    f.write_text(json.dumps(out, indent=1, default=float) + "\n")
    print(f"-> {f}")


if __name__ == "__main__":
    main()
