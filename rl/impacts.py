"""Gate G0 of an RL Catch: one ball–plate impact, measured the same way in every model.

The case set (`cases`): golf and ping-pong arriving at v_z ∈ VZ (drops of 0.05, 0.3, 1 m) and v_h ∈ VH along world
+x, no spin, plus one spun case per v_z (v_h 0.5 with backspin ω·r = SPUN_WR); the plate (`PLATES`) level and at rest,
tilted 4° or 8° facing the thrower (pitch −θ: normal (−sinθ, 0, cosθ), catching/impact.py `mirror`'s), or level and
moving down at 0.3 m/s. A trajectory is rows of the ball in the plate frame (balance/ballworld.py `ball_state`'s: the
gap under the ball (mm), its velocity relative to the plate (mm/s), its spin relative to the plate (rad/s)) and the
plate-frame gravity; `metrics` reads one impact from it: outgoing v_n, v_t (along the incoming slip), ω·r (about the
axis that slip turns, n × t), the effective e, the slip-removal fraction, contact time (gap < 0, crossings
interpolated) and the deepest penetration. Outgoing velocities have the gravity of the bracketing samples' interval
taken out (the impulse alone, what the analytic law gives).

`routh`: the analytic law in 3-D (incoming spin, the plate's own velocity: the rows are relative already), Routh with
Coulomb and a tangential restitution e_x: J_n = (1+e)·|v_n|; the tangential impulse that reverses the contact point's
slip to −e_x·s, (1+e_x)·k/(1+k)·s, capped at μ·J_n (the plant's impact map, balance/impact.py). In the plane, without
spin and with e_x 0 it is `mirror` (tests/test_impacts.py).
Units: m, s, rad unless named.
"""

from __future__ import annotations

from dataclasses import asdict, dataclass

import numpy as np

from balance.ball import BALLS

VZ = (1.0, 2.4, 4.4)  # m/s: drops of ~0.05, 0.3, 1 m
VH = (0.0, 0.5, 1.0)
SPUN_VH, SPUN_WR = 0.5, -1.0  # the spun case: v_h 0.5, backspin ω_y·r = −1 m/s (contact-point slip 1.5 m/s)
PLATES = {"level": (0.0, 0.0), "tilt4": (4.0, 0.0), "tilt8": (8.0, 0.0), "down": (0.0, 0.3)}  # (tilt deg, down m/s)
GAP0 = 1.5e-3  # m: the ball's bottom above the plate at release, along the normal


@dataclass(frozen=True)
class Case:
    ball: str
    plate: str
    vz: float
    vh: float
    wr: float = 0.0  # ω_y·r at release (world y; the ball rolls along +x for ω_y > 0)

    @property
    def key(self) -> str:
        return f"{self.ball}/{self.plate}/vz{self.vz}/vh{self.vh}/wr{self.wr}"

    def spin(self) -> np.ndarray:
        return np.array([0.0, self.wr / BALLS[self.ball].radius, 0.0])


def cases(balls=("golf", "pingpong"), plates=tuple(PLATES)) -> list[Case]:
    out = []
    for b in balls:
        for p in plates:
            out += [Case(b, p, vz, vh) for vz in VZ for vh in VH]
            out += [Case(b, p, vz, SPUN_VH, SPUN_WR) for vz in VZ]
    return out


def as_dict(c: Case) -> dict:
    return asdict(c)


def _cross(t0, t1, g0, g1):
    """Time gap g crosses 0 between (t0, g0) and (t1, g1)."""
    return t0 + (t1 - t0) * g0 / (g0 - g1) if g0 != g1 else t1


def metrics(t, gap, vel, spin, grav, radius: float) -> dict:
    """One impact from rows (t s, gap m, vel (n, 3) m/s rel., spin (n, 3) rad/s rel., grav (n, 3) m/s² plate frame).
    The first contact (gap < 0) after an approach; NaN fields when there is none or it never ends."""
    t, gap, vel, spin, grav = (np.asarray(a, float) for a in (t, gap, vel, spin, grav))
    inside = np.flatnonzero(gap < 0)
    nan = {k: float("nan") for k in ("vn_in", "vn_out", "e", "vt_in", "vt_out", "wr_in", "wr_out", "slip_in", "slip_out",
                                     "removal", "tc_ms", "pen_mm", "vy_out")}
    if not len(inside) or inside[0] == 0:
        return nan
    i0 = int(inside[0])
    after = np.flatnonzero((gap[i0:] >= 0))
    if not len(after):
        return nan
    i1 = i0 + int(after[0])  # first row out of contact
    pre, post = i0 - 1, i1
    t_in, t_out = _cross(t[pre], t[i0], gap[pre], gap[i0]), _cross(t[i1 - 1], t[i1], gap[i1 - 1], gap[i1])
    v_in, w_in = vel[pre], spin[pre]
    v_out = vel[post] - grav[post] * (t[post] - t[pre])  # the impulse alone
    w_out = spin[post]

    def slip(v, w):
        return np.array([v[0] - radius * w[1], v[1] + radius * w[0]])  # contact point, tangent plane (x, y)

    s_in, s_out = slip(v_in, w_in), slip(v_out, w_out)
    ns = float(np.hypot(*s_in))
    tdir = s_in / ns if ns > 1e-6 else np.array([1.0, 0.0])
    wr = lambda w: float(radius * (w[1] * tdir[0] - w[0] * tdir[1]))  # ω·r about n × t: rolls along t when > 0
    return {"vn_in": float(v_in[2]), "vn_out": float(v_out[2]), "e": float(-v_out[2] / v_in[2]),
            "vt_in": float(v_in[:2] @ tdir), "vt_out": float(v_out[:2] @ tdir), "vy_out": float(v_out[:2] @ [-tdir[1], tdir[0]]),
            "wr_in": wr(w_in), "wr_out": wr(w_out), "slip_in": ns, "slip_out": float(s_out @ tdir),
            "removal": float(1 - (s_out @ tdir) / ns) if ns > 0.05 else float("nan"),
            "tc_ms": float((t_out - t_in) * 1e3), "pen_mm": float(-gap[i0:i1].min() * 1e3)}


def routh(v_in, w_in, ball: str, e: float | None = None, mu: float | None = None,
          ex: float | None = None) -> tuple[np.ndarray, np.ndarray]:
    """Outgoing (v, ω) relative to the plate, plate frame (normal +z), of one instantaneous Routh–Coulomb impact."""
    b = BALLS[ball]
    e = b.restitution if e is None else e
    mu = b.mu if mu is None else mu
    ex = b.ex if ex is None else ex
    v, w, r, k = np.array(v_in, float), np.array(w_in, float), b.radius, b.k
    if v[2] >= 0:
        return v, w
    jn = -(1 + e) * v[2]
    s = np.array([v[0] - r * w[1], v[1] + r * w[0], 0.0])  # contact-point slip
    P = -(1 + ex) * k / (1 + k) * s  # reverses it to −e_x·s
    cap = mu * jn
    if np.hypot(*P[:2]) > cap:
        P *= cap / np.hypot(*P[:2])
    v_out = v + P + np.array([0, 0, jn])
    w_out = w + np.cross([0, 0, -r], P) / (k * r * r)  # the tangential impulse at the contact point, per mass
    return v_out, w_out


def routh_metrics(v_in, w_in, ball: str, **kw) -> dict:
    """`metrics`' fields for the analytic law from the same incoming state (no contact time, no penetration)."""
    v_out, w_out = routh(v_in, w_in, ball, **kw)
    r = BALLS[ball].radius
    t = np.array([0.0, 1e-9, 2e-9, 3e-9])
    z3 = np.zeros(3)
    m = metrics(t, np.array([1e-3, -1e-9, -1e-9, 1e-3]), np.array([v_in, v_in, v_out, v_out]),
                np.array([w_in, w_in, w_out, w_out]), np.array([z3] * 4), r)
    m["tc_ms"] = m["pen_mm"] = float("nan")
    return m
