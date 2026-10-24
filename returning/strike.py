"""The strike: one ball–plate impact in 3-D, forward and inverse, batched (SI: m, m/s, rad/s).

The plate meets the ball moving as a rigid translation at `u` along its own
normal n (its tilt held through the contact: no ω × r term); the ball comes
in at v spinning at w (world). At the contact point (−r·n from the center)
the relative velocity is g = v − u·n − r·(w × n). A sphere (I = k·m·r²):
- normal impulse per mass J_n = −(1 + e)·(g·n), e = e(|g·n|) (`Law`);
- tangential: the slip g_t needs J_t = k/(1+k)·|g_t| to stop (Routh); the
  contact gives min(λ·that, μ·J_n) against it. λ = 1, μ the ball's is the
  rigid-body law (catching/impact.py mirror, here in 3-D and with spin);
  the plant's soft contact (MuJoCo, condim 6, elliptic cone, ~1.6 ms) gets
  its own λ, μ and e(v) measured (returning/fit.py -> returning/law.json).
- v' = v + J_n·n − J_t·t̂, w' = w + J_t·(n × t̂)/(k·r).

`aim`: the inverse — the (n, u) that turn (v, w) into a wanted v'; three
unknowns (tilt θ, its azimuth φ, u) for three equations: the frictionless
closed form (n ∥ v' − v), then Newton on the frictional residual, batched.
"""

from __future__ import annotations

import hashlib
import re
import json
import warnings
from dataclasses import dataclass, field
from pathlib import Path

import numpy as np

from balance.ball import Ball

LAW = Path(__file__).resolve().with_name("law.json")
ITERS = 12  # Newton steps of `aim` (2–4 reach 1e-9 m/s; the rest for grazing, sliding ones)
TOL = 1e-7  # m/s


@dataclass(frozen=True)
class Law:
    """The contact's restitution against the normal approach speed (e_v m/s, e_val: np.interp
    between, held past the ends: the planner refuses strikes faster than e_v[-1], returning/plan.py), the
    tangential fraction λ of the stick impulse and μ."""
    e_v: tuple = (0.0,)
    e_val: tuple = (0.8,)
    lam: float = 1.0
    mu: float = 0.4
    source: str = "nominal"
    fit: dict = field(default_factory=dict, compare=False)

    def e(self, vn):
        return np.interp(np.abs(vn), self.e_v, self.e_val)


def nominal(ball: Ball) -> Law:
    return Law((0.0,), (ball.restitution,), 1.0, ball.mu, "nominal")


ROOT = Path(__file__).resolve().parent.parent
# The law's: the model, the ball, and every file that sets how the plant steps the contact — hit.py (spring, sub-steps),
# impact.py (the event), multirate.py (where the event is called, the macro), plant.py (the Python step, the constants it
# hands the kernel), ballworld.py (the B constants, IPOS among them, and the ball_state the fit reads).
PLANT = ("web/assets/stewart.xml", "twin/materials.json", "balance/ball.py", "balance/hit.py", "balance/impact.py",
         "balance/multirate.py", "balance/plant.py", "balance/ballworld.py")
# The parts' contact proxies are not the law's: the strike is on the plate (geom "plate"), and every collision rebuild
# moved them (three refits in a row changed the hash alone, |Δe|/e < 1e-13), so the warning came at every start. Left
# out: the proxies (px_* meshes, geoms; contype DYN, colliding with each other: twin/proxies.py), any <pair>, the
# <exclude>s and the static bodies holding the world's proxies (frame, drive<i>), the space's signature, and on the
# plate cylinder its bits but the ball's (1) and its condim, friction, solref, solimp: the ball has priority 1
# (balance/ball.py), so a ball–plate contact takes the ball's, never the plate's. Its margin stays: MuJoCo takes the
# larger of the two geoms' margins whatever their priority.
PROXY = re.compile(rb'<mesh name="px_[^"]*"[^>]*/>|<geom [^>]*mesh="px_[^"]*"[^>]*/>|<pair [^>]*/>|<exclude [^>]*/>'
                   rb'|<text name="(?:motion_space|contacts)" [^>]*/>')
HOLDERS = re.compile(rb'<body name="(?:frame|drive\d+)">\s*</body>|<contact>\s*</contact>')
PLATE = re.compile(rb'<geom name="plate" type="cylinder"[^>]*/>')
BLANK = re.compile(rb'\n[ \t]*(?=\n)')


def _ball_plate(b: bytes) -> bytes:
    """stewart.xml as the ball–plate contact sees it (PROXY, HOLDERS, PLATE above)."""
    def plate(g):
        g = re.sub(rb' (?:condim|solref|solimp|friction)="[^"]*"', b"", g[0])
        return re.sub(rb' (contype|conaffinity)="(\d+)"', lambda a: b' %s="%d"' % (a[1], int(a[2]) & 1), g)
    b = BLANK.sub(b"", PROXY.sub(b"", b))
    return BLANK.sub(b"", PLATE.sub(plate, HOLDERS.sub(b"", b)))


def plant_hash(root: Path = ROOT) -> str | None:
    """sha256 (16 hex) of the files the plant's ball–plate contact comes from (None: a checkout without the build)."""
    h = hashlib.sha256()
    for f in PLANT:
        p = root / f
        if not p.exists():
            return None
        b = p.read_bytes()
        h.update(_ball_plate(b) if f.endswith(".xml") else b)
    return h.hexdigest()[:16]


def law(ball: Ball, path: Path = LAW) -> Law:
    """The plant's measured law for this ball (returning/fit.py). Missing: the nominal rigid-body law, said (it is
    0.4–0.6 m/s off in oblique strikes: docs/return.md §2.1); measured on another plant than this one: said."""
    try:
        rec = json.loads(path.read_text())[ball.name]
    except (FileNotFoundError, KeyError):
        warnings.warn(f"{path.name} has no law for {ball.name}: the nominal rigid-body law (run returning.fit)",
                      stacklevel=2)
        return nominal(ball)
    if (now := plant_hash()) is not None and rec.get("plant") != now:
        warnings.warn(f"{path.name}'s {ball.name} law was measured on another plant ({rec.get('plant')} vs {now}): "
                      "run `sh tools/lane.sh 1 uv run python -m returning.fit`", stacklevel=2)
    return Law(tuple(rec["e_v"]), tuple(rec["e_val"]), rec["lam"], rec["mu"], "fit", rec.get("fit", {}))


def normal(theta, phi) -> np.ndarray:
    """(…, 3) unit normal tilted θ from vertical toward azimuth φ (rad)."""
    theta, phi = np.broadcast_arrays(np.asarray(theta, float), np.asarray(phi, float))
    s = np.sin(theta)
    return np.stack([s * np.cos(phi), s * np.sin(phi), np.cos(theta)], -1)


def angles(n) -> tuple[np.ndarray, np.ndarray]:
    n = np.asarray(n, float)
    return np.arccos(np.clip(n[..., 2], -1, 1)), np.arctan2(n[..., 1], n[..., 0])


def cross(a, b) -> np.ndarray:
    """np.cross over the last axis without its axis bookkeeping (~10 µs a call, 10 a plan's Newton step)."""
    return np.stack([a[..., 1] * b[..., 2] - a[..., 2] * b[..., 1], a[..., 2] * b[..., 0] - a[..., 0] * b[..., 2],
                     a[..., 0] * b[..., 1] - a[..., 1] * b[..., 0]], -1)


def strike(v, w, n, u, law: Law, ball: Ball) -> dict:
    """Forward: balls (…, 3) v, w meet plates (…, 3) n moving at u (…) along n.
    -> {v, w (after), jn, jt (per mass, m/s), slid, vn (normal approach speed, > 0 approaching)}."""
    v, w, n = (np.asarray(x, float) for x in (v, w, n))
    u = np.asarray(u, float)
    r, k = ball.radius, ball.k
    g = v - u[..., None] * n - r * cross(w, n)
    gn = (g * n).sum(-1)
    gt = g - gn[..., None] * n
    st = np.linalg.norm(gt, axis=-1)
    jn = np.where(gn < 0, -(1 + law.e(gn)) * gn, 0.0)
    stick = law.lam * k / (1 + k) * st
    jt = np.minimum(stick, law.mu * jn)
    t = gt / np.where(st > 1e-12, st, 1.0)[..., None]
    v1 = v + jn[..., None] * n - jt[..., None] * t
    w1 = w + (jt / (k * r))[..., None] * cross(n, t)
    return {"v": v1, "w": w1, "jn": jn, "jt": jt, "slid": stick > law.mu * jn, "vn": -gn}


def frictionless(v, v1, law: Law) -> tuple[np.ndarray, np.ndarray]:
    """(n, u): the plate that turns v into v1 with no tangential impulse (e at the approach this
    implies, by fixed point: e(v) is flat or nearly)."""
    v, v1 = np.asarray(v, float), np.asarray(v1, float)
    d = v1 - v
    n = d / np.linalg.norm(d, axis=-1, keepdims=True)
    dn = (d * n).sum(-1)  # = J_n = (1 + e)·(u − v·n)
    vn = (v * n).sum(-1)
    e = law.e(dn / 1.8)
    for _ in range(4):
        u = vn + dn / (1 + e)
        e = law.e(u - vn)
    return n, vn + dn / (1 + e)


def aim(v, w, v1, law: Law, ball: Ball) -> dict:
    """Inverse: the plate (θ, φ rad, u m/s along n) that sends balls (…, 3) v, w off at v1, and
    what it gives (strike's dict, its `miss` |v' − v1|). Where no plate does (a v1 that needs the
    plate to pull), miss stays large: the caller checks it."""
    v, w, v1 = (np.asarray(x, float) for x in (v, w, v1))
    n, u = frictionless(v, v1, law)
    th, ph = angles(n)
    x = np.stack([th, ph, u], -1)

    def res(x):
        out = strike(v, w, normal(x[..., 0], x[..., 1]), x[..., 2], law, ball)
        return out["v"] - v1, out

    eps = np.array([1e-6, 1e-6, 1e-6])
    for _ in range(ITERS):
        r, out = res(x)
        if np.abs(r).max() < TOL:
            break
        J = np.stack([(res(x + eps[i] * np.eye(3)[i])[0] - r) / eps[i] for i in range(3)], -1)
        ok = np.abs(np.linalg.det(J)) > 1e-12
        step = np.zeros_like(x)
        step[ok] = np.linalg.solve(J[ok], -r[ok][..., None])[..., 0]
        x = x + np.clip(step, -0.2, 0.2)
    r, out = res(x)
    flip = x[..., 0] < 0  # θ < 0 toward φ is θ toward φ + π
    x[..., 0], x[..., 1] = np.abs(x[..., 0]), np.where(flip, x[..., 1] + np.pi, x[..., 1])
    x[..., 1] = (x[..., 1] + np.pi) % (2 * np.pi) - np.pi
    return {"theta": x[..., 0], "phi": x[..., 1], "u": x[..., 2], "n": normal(x[..., 0], x[..., 1]),
            "miss": np.linalg.norm(r, axis=-1), **out}
