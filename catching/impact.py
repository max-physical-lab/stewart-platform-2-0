"""Ball–plate impact and roll-out, closed form and batched (m, s, rad).

- `rebound`: 1-D, a plate moving down at u: the ball's world velocity after.
- `roll_out`: a ball landing with tangential speed v on a plate tilted up
  by θ along its travel: it slides (Coulomb μ, spin-up until rolling), then
  rolls (decel g·sinθ/(1+k)); the distance up-slope until it stops.
- `mirror`: one touch of a tilted plate (normal n tilted by θ toward the
  thrower) moving along −n at u_n, planar, frictional (Routh: the tangential
  impulse stops the slip, a sphere needing m·k/(1+k)·v_slip, unless that
  exceeds μ·J_n: then it slides at μ·J_n): outgoing world velocity and spin.
  The plate's own tangential velocity is taken as 0 (conservative: a plate
  sliding with the ball would take out the slip without friction).
- `mirror_capability`: per incoming (v_h, v_z), the best tilt and plate speed
  on a grid (no loop over balls).
"""

from __future__ import annotations

import numpy as np

G = 9.81


def rebound(v_in, u, e):
    """World vertical velocity (up +) after a ball falling at v_in > 0 meets a
    plate going down at u (≥ 0) with restitution e."""
    return e * (np.asarray(v_in) - u) - u


def roll_out(v, theta, mu, k):
    """Up-slope distance (m) a ball travels after landing with tangential
    speed v (no spin) on a plate tilted up by θ along its travel (μ > 0;
    rolling holds while μ ≥ k/(1+k)·tanθ: 0.12 at 18° for golf)."""
    v, th = np.asarray(v, float), np.asarray(theta, float)
    gs, gc = G * np.sin(th), G * np.cos(th)
    slip_decel = gs + mu * gc * (1 + 1 / k)  # d(v − ωr)/dt while sliding
    ts = v / slip_decel
    a1 = gs + mu * gc  # the ball's own decel while sliding
    v1 = v - a1 * ts  # at the start of rolling (= v/(1+k) on a level plate)
    s1 = v * ts - a1 * ts ** 2 / 2
    with np.errstate(divide="ignore"):
        s2 = np.where(gs > 0, np.maximum(v1, 0) ** 2 / (2 * gs / (1 + k)), np.inf)  # level: never stops
    return s1 + s2


def mirror(vh, vz, theta, un, e, mu, k):
    """One tilted touch: the ball comes in at (vh, −vz) (vz > 0 down); the
    plate's normal is (−sinθ, cosθ) (facing the thrower for θ > 0) and it
    moves along −n at un. Returns (out_x, out_z, spin·r) in the world, the
    normal impulse per mass J_n, and whether it slid."""
    vh, vz, th, un = (np.asarray(x, float) for x in (vh, vz, theta, un))
    n = np.stack([-np.sin(th), np.cos(th)], -1)
    tg = np.stack([np.cos(th), np.sin(th)], -1)
    v = np.stack(np.broadcast_arrays(vh, -vz), -1)
    vp = -un[..., None] * n
    rel = v - vp
    vn = (rel * n).sum(-1)  # < 0: approaching
    vt = (rel * tg).sum(-1)
    jn = np.where(vn < 0, -(1 + e) * vn, 0.0)
    stick = k / (1 + k) * np.abs(vt)
    jt = np.minimum(stick, mu * jn) * np.sign(vt)
    out = v + jn[..., None] * n - jt[..., None] * tg
    return out[..., 0], out[..., 1], jt / k, jn, stick > mu * jn


def mirror_capability(vh, vz, e, mu, k, tilt_max_deg, ncap, v1z_max: float = 2.5, drift_max: float = 0.06,
                      vx_max: float = 0.3, thetas: int = 61, speeds: int = 41) -> dict:
    """For incoming (vh, vz) arrays (m/s): whether one touch can leave the
    ball rising at 0 < out_z ≤ v1z_max (vertical-only touches take that out
    after it: the plant oracle docks within 4 touches from a 2 m drop) with
    |out_x| ≤ vx_max and |out_x|·(its flight time) ≤ drift_max (it comes
    down over the plate, slow enough to roll out), the plate's normal speed
    within ncap(θ deg) -> m/s. Picks the feasible (θ, u_n) with the smallest
    J_n (the softest touch); NaN where none is. vh ≥ 0 (the plate tilts
    toward the thrower)."""
    vh, vz = np.broadcast_arrays(np.asarray(vh, float), np.asarray(vz, float))
    th = np.radians(np.linspace(0, tilt_max_deg, thetas))
    frac = np.linspace(-1, 1, speeds)
    TH, FR = np.meshgrid(th, frac, indexing="ij")
    UN = FR * ncap(np.degrees(TH))
    shp = vh.shape + TH.shape
    ox, oz, spin, jn, slid = mirror(vh[..., None, None], vz[..., None, None], np.broadcast_to(TH, shp),
                                    np.broadcast_to(UN, shp), e, mu, k)
    ok = (oz > 0) & (oz <= v1z_max) & (np.abs(ox) <= vx_max) & (np.abs(ox) * 2 * np.maximum(oz, 0) / G <= drift_max)
    cost = np.where(ok, jn, np.inf).reshape(vh.shape + (-1,))
    i = cost.argmin(-1)

    def pick(a):
        return np.take_along_axis(np.broadcast_to(a, shp).reshape(vh.shape + (-1,)), i[..., None], -1)[..., 0]

    ok = np.isfinite(cost.min(-1))
    nan = lambda a: np.where(ok, a, np.nan)  # noqa: E731
    return {"ok": ok, "theta_deg": nan(np.degrees(pick(TH))), "un": nan(pick(UN)), "out_x": nan(pick(ox)),
            "out_z": nan(pick(oz)), "jn": nan(pick(jn)), "slid": pick(slid) & ok}
