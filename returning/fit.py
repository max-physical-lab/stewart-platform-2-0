"""The plant's ball–plate contact law, measured: oblique impacts on the plate the drives hold -> returning/law.json.

balance/fidelity.py measures straight-down impacts (e, contact time); a strike is oblique and spinning,
so here the ball comes in at every (normal speed VN × tangential speed VT × spin SPIN) onto the plate's
center (pose 0, held by the drives: the plate gives, as in a strike) and leaves; its velocity and spin
relative to the plate (balance/ballworld.py ball_state) before and after the contact give per impact
the normal impulse (-> e) and the tangential one (-> λ, μ of returning/strike.py's law). The plate's
motion is a frame change (Galilean): a strike's plate moving at u along its normal meets the same
law relative to it (checked in the trials, returning/trial.py).

Fit: e(v_n) per VN (the mean over the oblique ones; the plate's give makes it fall with v_n), then
(λ, μ) by least squares of the tangential impulse on a grid. Reported: the residual of the outgoing
velocity (m/s) under the fitted law and under the nominal rigid-body one.

    sh tools/lane.sh 1 uv run python -m returning.fit   (~1 min a ball)
"""

from __future__ import annotations

import argparse
import json
import time

import numpy as np

from balance.ball import BALLS
from balance.plant import Plant

from .strike import LAW, Law, nominal, plant_hash, strike

VN = [0.5, 1.0, 2.0, 3.0, 4.0, 6.0, 8.0, 10.0]  # m/s toward the plate (the planner refuses strikes past the last)
VT = [0.0, 0.3, 1.0, 2.0, 3.0]  # m/s along it
SPIN = [0.0, 100.0, -100.0]  # rad/s about the axis that rolls the ball along +VT (+: topspin)
MM = 1e-3
LAM = np.linspace(0.0, 1.2, 121)
MU = np.linspace(0.02, 1.0, 99)


def impact(p: Plant, vn: float, vt: float, spin: float) -> dict:
    """One throw at the plate's center along +x: the state (plate frame, SI) as it comes in and as it leaves."""
    assert p.ball is not None  # (a plant built with a ball: this fit's)
    r = p.ball.radius
    h = 3.0  # mm of gap at the release
    p.place_ball((-vt / vn * h, 0.0), h, (vt / MM, 0.0, -vn / MM))
    j = p.m.joint("ball")
    p.d.qvel[j.dofadr[0] + 3:j.dofadr[0] + 6] = [0.0, spin, 0.0]  # world = the ball's frame at the release
    p.synced = False
    before = p.ball_state()
    touched, steps = False, 0
    while steps < 2000:
        p.step()
        steps += 1
        s = p.ball_state()
        if s["pos"][2] < 0:
            touched = True
        elif touched and s["pos"][2] > 0.2:
            break
    if not touched:
        raise RuntimeError(f"no contact: vn {vn} vt {vt}")
    p.park_ball()
    p.advance(p.t + 0.08)  # the plate settles
    to = lambda s: (s["vel"] * MM, s["spin"])  # noqa: E731
    (v0, w0), (v1, w1) = to(before), to(s)
    del r
    return {"vn": vn, "vt": vt, "spin": spin, "v0": v0.tolist(), "w0": w0.tolist(), "v1": v1.tolist(),
            "w1": w1.tolist()}


def measure(name: str) -> list[dict]:
    p = Plant(name)
    p.advance(0.2)
    return [impact(p, vn, vt, s) for vn in VN for vt in VT for s in SPIN]


def fit(name: str, rows: list[dict]) -> dict:
    ball = BALLS[name]
    v0, w0, v1, w1 = (np.array([r[k] for r in rows]) for k in ("v0", "w0", "v1", "w1"))
    n = np.tile([0.0, 0.0, 1.0], (len(rows), 1))
    vn_in = -v0[:, 2]
    e_obs = v1[:, 2] / vn_in
    e_v = sorted({r["vn"] for r in rows})
    e_val = [float(np.mean(e_obs[np.isclose(vn_in, x, rtol=0.05)])) for x in e_v]
    jn = v1[:, 2] - v0[:, 2]
    g = v0 - ball.radius * np.cross(w0, n)
    gt = g.copy()
    gt[:, 2] = 0
    st = np.linalg.norm(gt, axis=1)
    t = gt / np.where(st > 1e-9, st, 1)[:, None]
    jt_obs = -((v1 - v0) * t).sum(1)
    k = ball.k
    pred = np.minimum(LAM[:, None, None] * k / (1 + k) * st, MU[None, :, None] * jn)
    sse = ((pred - jt_obs) ** 2).sum(-1)
    i, j = np.unravel_index(np.argmin(sse), sse.shape)
    fitted = Law(tuple(e_v), tuple(e_val), float(LAM[i]), float(MU[j]), "fit")

    def resid(law):
        out = strike(v0, w0, n, np.zeros(len(rows)), law, ball)
        return {"v_rms": float(np.sqrt(((out["v"] - v1) ** 2).sum(1).mean())),
                "v_max": float(np.linalg.norm(out["v"] - v1, axis=1).max()),
                "spin_rms": float(np.sqrt(((out["w"] - w1) ** 2).sum(1).mean()))}

    return {"plant": plant_hash(), "e_v": e_v, "e_val": e_val, "lam": fitted.lam, "mu": fitted.mu,
            "fit": {"n": len(rows), "jt_rms": float(np.sqrt(sse[i, j] / len(rows))), "law": resid(fitted),
                    "nominal": resid(nominal(ball)), "slid": int(strike(v0, w0, n, np.zeros(len(rows)), fitted,
                                                                          ball)["slid"].sum())}}


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--balls", nargs="*", default=list(BALLS))
    a = ap.parse_args()
    out = json.loads(LAW.read_text()) if LAW.exists() else {}
    for name in a.balls:
        t0 = time.time()
        rows = measure(name)
        rec = fit(name, rows)
        out[name] = rec
        f = rec["fit"]
        print(f"{name}: e(v_n) {dict(zip(rec['e_v'], np.round(rec['e_val'], 3)))}  λ {rec['lam']:.2f}  "
              f"μ {rec['mu']:.2f}  jt rms {f['jt_rms']:.4f} m/s  slid {f['slid']}/{f['n']}\n"
              f"  v' residual rms/max: fit {f['law']['v_rms']:.4f}/{f['law']['v_max']:.4f}  nominal "
              f"{f['nominal']['v_rms']:.4f}/{f['nominal']['v_max']:.4f} m/s; spin rms fit "
              f"{f['law']['spin_rms']:.1f} nominal {f['nominal']['spin_rms']:.1f} rad/s  ({time.time() - t0:.0f} s)")
    LAW.write_text(json.dumps(out, indent=1) + "\n")
    print(f"-> {LAW}")


if __name__ == "__main__":
    main()
