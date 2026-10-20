"""The plate's modes from the small taps of host/tapsweep.py modal, and the
linear model that should explain them.

    uv run python -m host.tapmodes DIR [--pose-file …]    # DIR/modal.npz -> DIR/modes.json, DIR/modes.md, plots

Identification (no model): the six taps of a pose (force x y z at the plate's
top center, torque roll pitch yaw) give the 6×6 impulse response (outputs
x y z mm and roll pitch yaw as mm of arc at L = 100 mm, per N·s or per
N·m·s / L): ERA (the eigensystem realization algorithm, Juang & Pappa 1985)
on its block Hankel matrix gives the modes (frequency, damping, the output
shape), kept where they are stable over ORDERS (frequency within 2 %, damping
within 0.05); and each direct channel's FRF (the response's spectrum over the
applied load's), its peak and static compliance.

Model (mech/singular.py servo_modes): the drives as the fitted SERVO42D loop
held on a fixed target, a spring J0·KP·KV and a damper J0·KV on each motor
(balance/servo.py), N²·η at the crank, against M(q) of mech/dynamics.py (the
rotor's inertia included): the modes of M q̈ + c q̇ + k q = Jxᵀ w.
"""

from __future__ import annotations

import argparse
import json
from pathlib import Path

import numpy as np

from .tapsweep import MODAL, MODAL_SIZES, POSES

L_MM = 100.0
ORDERS = range(12, 41, 4)
BAND = (2.0, 200.0)  # Hz


def markov(npz, pose: str, k: float, dt: float) -> np.ndarray | None:
    """h (n × 6 out × 6 in): the deviation per unit impulse, outputs mm / mm of arc, inputs N·s / (N·m·s / L)."""
    cols = []
    for key, _ in MODAL:
        name = f"{pose}|{key}|{k:g}"
        if name not in npz:
            return None
        tr = np.asarray(npz[name], float)
        y = tr[:, 1:7].copy()
        y[:, 3:] *= np.pi / 180 * L_MM
        u = tr[:, 25:31].sum(0) * dt  # the impulse applied (N·s, N·m·s)
        J = u[3:].max() / (L_MM / 1e3) if key.startswith("m") else np.abs(u[:3]).max()
        cols.append(y / J)
    n = min(len(c) for c in cols)
    return np.stack([c[:n] for c in cols], 2)


def era(h: np.ndarray, dt: float, order: int, rows: int = 50, cols: int = 150) -> list:
    """Modes of an n-state realization of the Markov parameters h[k] (k ≥ 0: the samples after the tap)."""
    ny, nu = h.shape[1:]
    H0 = np.block([[h[i + j] for j in range(cols)] for i in range(rows)])
    H1 = np.block([[h[i + j + 1] for j in range(cols)] for i in range(rows)])
    U, s, Vt = np.linalg.svd(H0, full_matrices=False)
    U, s, Vt = U[:, :order], s[:order], Vt[:order]
    Si, S2 = np.diag(s ** -0.5), np.diag(s ** 0.5)
    A = Si @ U.T @ H1 @ Vt.T @ Si
    C = (U @ S2)[:ny]
    z, phi = np.linalg.eig(A)
    lam = np.log(z.astype(complex)) / dt
    out = []
    for i in np.argsort(np.abs(lam)):
        if lam[i].imag <= 0:
            continue
        f, zeta = abs(lam[i]) / (2 * np.pi), -lam[i].real / abs(lam[i])
        if BAND[0] <= f <= BAND[1] and 0 < zeta < 0.95:
            shape = np.abs(C @ phi[:, i])
            out.append({"f": float(f), "zeta": float(zeta), "shape": (shape / shape.max()).tolist()})
    return out


def stable(h: np.ndarray, dt: float) -> list:
    """The modes found at every order of ORDERS (frequency within 2 %, damping within 0.05): their medians."""
    runs = [era(h, dt, n) for n in ORDERS]
    keep = []
    for m in runs[-1]:
        hits = [m]
        for r in runs[:-1]:
            near = [x for x in r if abs(x["f"] - m["f"]) < 0.02 * m["f"] and abs(x["zeta"] - m["zeta"]) < 0.05]
            if near:
                hits.append(min(near, key=lambda x: abs(x["f"] - m["f"])))
        if len(hits) >= 0.75 * len(runs):
            keep.append({"f": float(np.median([x["f"] for x in hits])), "zeta": float(np.median([x["zeta"] for x in hits])),
                         "shape": np.round(m["shape"], 3).tolist(), "seen": len(hits)})
    return keep


def frf(h: np.ndarray, dt: float) -> dict:
    """Each direct channel's FRF (gain per unit impulse is the compliance): static, peak f and peak/static."""
    out = {}
    for j, (key, _) in enumerate(MODAL):
        y = h[:, j, j]
        Y = np.fft.rfft(y, 8 * len(y)) * dt
        f = np.fft.rfftfreq(8 * len(y), dt)
        band = (f > BAND[0]) & (f < BAND[1])
        g = np.abs(Y)
        i = int(np.argmax(np.where(band, g, 0)))
        out[key] = {"static": float(g[1]), "fPeak": float(f[i]), "peakOverStatic": float(g[i] / g[1]),
                    "peakMs": float(np.argmax(np.abs(y)) * dt * 1e3)}
    return out


def model(poses: dict) -> dict:
    """The servo-spring model's modes at home + each offset (mech/singular.py servo_modes): {pose: {fn, zeta}}."""
    from mech.dynamics import Dynamics  # noqa: PLC0415
    from mech.model import mech_model  # noqa: PLC0415
    from mech.singular import drive_loop, servo_modes  # noqa: PLC0415
    from space.platform import Platform  # noqa: PLC0415
    from space.scene import ASSETS, load_scene  # noqa: PLC0415
    scene = load_scene()
    mech = mech_model(load_scene(meshes="render").meshes, scene.catalog, scene.rig)
    sv = json.loads((ASSETS / "servo.json").read_text())
    k, c = drive_loop(mech, sv["params"], sv["fixed"])
    home = np.array(json.loads((ASSETS / "motion_space.json").read_text())["home"]["pose"], float)
    P = Platform(scene.rig)
    D, out = Dynamics(P, mech), {}
    for name, off in poses.items():
        pose = home + np.asarray(off, float)
        P.reset()
        if not P.solve(pose).ok:
            continue
        m = D.model(pose)
        out[name] = servo_modes(m["M"], k, c)
    return out


def main() -> None:
    ap = argparse.ArgumentParser(description=(__doc__ or "").splitlines()[0])
    ap.add_argument("dir", type=Path)
    a = ap.parse_args()
    npz = np.load(a.dir / "modal.npz")
    meta = json.loads((a.dir / "modal.json").read_text())
    poses = meta.get("poses", POSES)
    reached = {k: v["target"] for k, v in meta.get("reached", {}).items()}  # the stream may stop at the wall
    report, pred = {}, model({k: reached.get(k, v) for k, v in poses.items()})
    for p in poses:
        h0 = markov(npz, p, MODAL_SIZES[0], 1e-3)
        if h0 is None:
            continue
        report[p] = {"modes": stable(h0, 1e-3), "frf": frf(h0, 1e-3), "model": pred.get(p), "target": reached.get(p)}
        h1 = markov(npz, p, MODAL_SIZES[1], 1e-3)
        if h1 is not None:  # linearity: the peak response per unit impulse at 4× the impulse over at 1×
            report[p]["linearity"] = (np.abs(h1).max(0).diagonal() / np.abs(h0).max(0).diagonal()).round(3).tolist()
        ms = ", ".join(f"{m['f']:.1f} Hz ζ {m['zeta']:.2f}" for m in report[p]["modes"])
        mm = ", ".join(f"{f:.1f}" for f in (pred.get(p) or {}).get("fn", []))
        print(f"{p:16} {ms}   (model {mm})")
    (a.dir / "modes.json").write_text(json.dumps(report, indent=1))
    print(f"-> {a.dir / 'modes.json'}")


if __name__ == "__main__":
    main()
