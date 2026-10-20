"""Force transmission and singularity of the six R-U-S legs at a pose.

Each rod runs from its lower U-joint (`lower`, on the crank) to its upper
spherical joint (`upper`, on the plate); neither end carries a moment, so
the rod is a two-force member: it pushes on the plate only along its own
line u_i (unit, lower → upper). Velocity closure of |upper − lower| = rod:

    A ẋ = B q̇,   A_i = [u_i, (p_i − c) × u_i],   B_ii = a_i · ((l_i − o_i) × u_i)

(ẋ = [v m/s, ω rad/s] of the platform center c, p_i the upper, l_i the
lower, o_i the pivot, a_i the crank axis A), so Jq = dq/dx = B⁻¹A. Statics
is its transpose: an external wrench w = [F N, M N·m] on the plate is held
by rod forces f = A⁻ᵀw (N, + = tension) and crank torques τ = B·f (N·m).

- Type 2 (parallel, force) singularity: A loses rank: the six rod lines
  are linearly dependent, a wrench in the gap needs shear in a rod, which
  no two-force member can carry: f and τ grow as 1/σ_min(A) and the
  platform gains an uncontrolled direction (its stiffness Jqᵀ K Jq → 0).
- Type 1 (serial) singularity: some B_ii → 0: the rod line meets the crank
  axis (crank and rod in line: the dead point), the crank moves without
  the plate and holds any rod force with no torque.
- The joints' own: the upper gimbal locks when the rod axis Rr meets R3
  (the plate normal after the mount is bolted), the lower when the rod
  lies along Rc (the crank arm): the IK's closed form is singular there.

Wrenches are normalized with L (m): w̃ = [F, M/L], so σ(Ã) of Ã = [u, (p − c) × u / L]
is dimensionless (N of rod force per N of normalized wrench), the same L as
design/coverage.py's σ_min of Jq (rotations scaled by L).
"""

from __future__ import annotations

import numpy as np

from space.kin import DEG, apply

L = 0.1  # m: the wrench's characteristic length (design/coverage.py's 100 mm)
MM = 1e-3


def euler_rates(pose) -> np.ndarray:
    """E (3×3): ω = E · d[roll, pitch, yaw]/dt (rad/s) for R = Rz(yaw)·Ry(pitch)·Rx(roll)."""
    _, p, y = np.asarray(pose, float)[3:] * DEG
    cy, sy, cp, sp = np.cos(y), np.sin(y), np.cos(p), np.sin(p)
    return np.array([[cy * cp, -sy, 0.0], [sy * cp, cy, 0.0], [-sp, 0.0, 1.0]])


def geometry(P, r, pose) -> dict:
    """The legs' joint points (m, world) and axes at a solved pose (r: P.solve(pose), ok)."""
    legs = P.legs
    R, t = r.bodies  # 6 legs × 6 bodies: crank, crank_yoke, rod, rod_yoke, fork, mount
    lower = apply((R[:, 0], t[:, 0]), legs.lower) * MM
    upper = apply((R[:, 2], t[:, 2]), legs.upper) * MM
    pivot, a = legs.pivot * MM, legs.W[:, 0]
    rc = np.einsum("lij,lj->li", R[:, 0], legs.W[:, 1])  # Rc: moves with the crank
    r3 = np.einsum("lij,lj->li", R[:, 4], legs.W[:, 5])  # R3: moves with the fork
    c = (P.center + np.asarray(pose, float)[:3]) * MM
    return {"lower": lower, "upper": upper, "pivot": pivot, "a": a, "rc": rc, "r3": r3, "c": c}


def transmission(g: dict) -> dict:
    """A (6×6 SI), B (6, m), Jq (6×6 SI, ω for rotations) from geometry()."""
    d = g["upper"] - g["lower"]
    u = d / np.linalg.norm(d, axis=-1, keepdims=True)
    A = np.concatenate([u, np.cross(g["upper"] - g["c"], u)], 1)
    B = np.einsum("li,li->l", g["a"], np.cross(g["lower"] - g["pivot"], u))
    return {"u": u, "A": A, "B": B, "Jq": A / B[:, None]}


def _angle(a, b) -> np.ndarray:
    """deg between lines a, b (rows), folded to [0, 90]: 0 = parallel either way."""
    c = np.abs(np.einsum("li,li->l", a, b)) / (np.linalg.norm(a, axis=-1) * np.linalg.norm(b, axis=-1))
    return np.degrees(np.arccos(np.clip(c, 0.0, 1.0)))


def plate_top(xml) -> float:
    """m: the plate's top face above the platform center (the plate body's origin; MJCF geom `plate`)."""
    import xml.etree.ElementTree as ET  # noqa: PLC0415
    g = next(e for e in ET.parse(xml).iter("geom") if e.get("name") == "plate")
    return float(str(g.get("pos")).split()[2]) + float(str(g.get("size")).split()[1])


def metrics(P, r, pose, k_crank: float | None = None, Mq=None, top: float | None = None, c_crank: float = 0.0) -> dict:
    """The conditioning of one solved pose (r = P.solve(pose), r.ok).

    sA, kA: σ_min, κ of Ã (type 2: σ_min → 0); fRod: the largest rod force (N) per N of
    normalized wrench (1/σ_min(Ã)); tauPerN: the largest crank torque (N·m) per unit normalized
    wrench (σ_max of B·Ã⁻ᵀ) and `worst`, that wrench's direction ([F, M/L], unit); tauAxis: the
    largest |τ_i| for 1 N along x, y, z and 1 N·m about x, y, z (6); bRel: min |B_i| / crank
    length (type 1: → 0); upperDeg: min angle Rr–R3 over legs (gimbal lock: → 0), lowerDeg: min
    angle rod–Rc (crank and rod in line); sJq, kJq: σ_min, κ of Jq with rotations scaled by L in
    the pose's own units (design/coverage.py's, mm and rad/L). With top (m, plate_top): tauTop, the
    largest crank torque per N of a force at the plate top's center (a hammer tap there), and
    worstTop, its direction (world, unit). With k_crank (N·m/rad, c_crank N·m·s/rad: the drives' loop,
    host/tapmodes.py) and top: complTop, the largest static compliance of the plate top (mm/N, Kx = k·Jqᵀ·Jq)
    and its direction; with Mq too (crank coordinates, mech/dynamics.py M): servo_modes' fn, zeta.
    """
    g = geometry(P, r, pose)
    tr = transmission(g)
    A, B = tr["A"], tr["B"]
    S = np.diag([1, 1, 1, 1 / L, 1 / L, 1 / L])
    At = A @ S  # Ã: wrench [F, M/L]
    sv = np.linalg.svd(At, compute_uv=False)
    G = B[:, None] * np.linalg.inv(At.T)  # τ = B·Ã⁻ᵀ·w̃
    U, gs, Vt = np.linalg.svd(G)
    tau_axis = np.abs(B[:, None] * np.linalg.inv(A.T)).max(0)  # per 1 N / 1 N·m along each axis
    crank = np.linalg.norm(g["lower"] - g["pivot"], axis=-1)
    E = np.eye(6)
    E[3:, 3:] = euler_rates(pose)
    Jp = tr["Jq"] @ E  # dq/d(pose) in SI with Euler rates (mech/dynamics.py's Jq)
    Jn = Jp @ np.diag([MM, MM, MM, *[1 / (L / MM)] * 3])  # rad per mm; per mm of arc at L (design/coverage.py)
    sj = np.linalg.svd(Jn, compute_uv=False)
    out = {"sA": float(sv[-1]), "kA": float(sv[0] / sv[-1]), "fRod": float(1 / sv[-1]),
           "tauPerN": float(gs[0]), "worst": Vt[0].tolist(), "tauAxis": tau_axis.tolist(),
           "bRel": float(np.min(np.abs(B) / crank)), "bLeg": int(np.argmin(np.abs(B) / crank)),
           "upperDeg": float(_angle(tr["u"], g["r3"]).min()), "lowerDeg": float(_angle(tr["u"], g["rc"]).min()),
           "sJq": float(sj[-1]), "kJq": float(sj[0] / sj[-1]), "Jq": Jp}
    X = None
    if top is not None:
        n = np.asarray(r.Tp[0], float)[:, 2]  # the plate's normal
        X = np.array([[0, -n[2], n[1]], [n[2], 0, -n[0]], [-n[1], n[0], 0]]) * top  # r × F, r = top·n
        Gt = B[:, None] * np.linalg.inv(A.T) @ np.concatenate([np.eye(3), X])
        _, ts, tv = np.linalg.svd(Gt)
        out.update(tauTop=float(ts[0]), worstTop=tv[0].tolist())
    if k_crank is not None and X is not None:
        T = np.concatenate([np.eye(3), -X], 1)  # the top point's velocity v + ω × r = v − [r]× ω
        Ct = T @ np.linalg.inv(k_crank * tr["Jq"].T @ tr["Jq"]) @ T.T
        cw, cv = np.linalg.eigh(Ct)
        out.update(complTop=float(cw[-1] * 1e3), complDir=cv[:, -1].tolist())
    if k_crank is not None and Mq is not None:
        md = servo_modes(Mq, k_crank, c_crank)
        out.update(fn=md["fn"], zeta=md["zeta"])
    return out


def servo_modes(M, k: float, c: float, Jq=None) -> dict:
    """The modes of M q̈ + c q̇ + k q = 0 (crank coordinates: M 6×6 kg·m², k N·m/rad, c N·m·s/rad: the
    drives held on a fixed target, the same loop on every crank, so the damping is proportional): ω² = k/μ
    for each eigenvalue μ of M, ζ = c·ω/(2k); with Jq (dq/dx), the shapes in pose coordinates (columns:
    Jq⁻¹ times the crank shape, each scaled to its largest entry)."""
    mu, V = np.linalg.eigh(np.asarray(M, float))
    w = np.sqrt(k / mu)
    order = np.argsort(w)
    out = {"fn": (w[order] / (2 * np.pi)).tolist(), "zeta": (c * w[order] / (2 * k)).tolist()}
    if Jq is not None:
        X = np.linalg.solve(Jq, V[:, order])
        out["shapes"] = (X / np.abs(X).max(0)).tolist()
    return out


def drive_loop(mech, params: dict, fixed: dict) -> tuple[float, float]:
    """(k N·m/rad, c N·m·s/rad) at the crank of the fitted SERVO42D loop held on a fixed target
    (balance/servo.py: τ = J0·KV·(KP·(r − θ) − ω) on the motor), through N and η."""
    s = mech.ratio ** 2 * mech.efficiency * fixed["j0"] * params["kv"]
    return s * params["kp"], s
