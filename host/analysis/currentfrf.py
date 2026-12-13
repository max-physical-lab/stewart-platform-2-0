"""A chirp's tape as the drives' dynamic response (host/analysis/currentsweep.py): the frequency response from the command to the encoder
reads, and the following error against the motor torque the model says the motion needs.

The command is the tape's `sent` at its tick's host time; a read's own time is its G474 stamp moved to the host clock (stamp - theta)."""

from __future__ import annotations

import json
from pathlib import Path

import numpy as np

from host.tapes import lineio

FS = 500.0  # Hz: the grid both signals are resampled to
F_LO, F_HI = 0.4, 8.0  # Hz: the band reported
SEGMENT_S = 4.0  # s: a Welch segment (0.25 Hz bins)
WINDOW_S = 1.0  # s: a following-error window


def load_tape(path: Path) -> dict:
    """{t, sent (n, 6), read_t (n, 6), read (n, 6)}: the ticks of a tape (rad, host s)."""
    t, sent, read_t, read = [], [], [], []
    for r in lineio.lines(path):
        if r.get("kind") != "tick":
            continue
        t.append(r["t"])
        sent.append(r["sent"])
        read_t.append(np.subtract(r["stamp"], r["theta"]))
        read.append(r["read_q"])
    return {k: np.array(v, float) for k, v in (("t", t), ("sent", sent), ("read_t", read_t), ("read", read))}


def resample(tape: dict) -> tuple[np.ndarray, np.ndarray]:
    """(command, read), each (n, 6) on one uniform FS grid; a leg's repeated read (no new stamp between two ticks) counts once."""
    grid = np.arange(tape["t"][0], tape["t"][-1], 1.0 / FS)
    cmd = np.column_stack([np.interp(grid, tape["t"], tape["sent"][:, i]) for i in range(6)])
    read = np.empty_like(cmd)
    for i in range(6):
        stamps, first = np.unique(tape["read_t"][:, i], return_index=True)
        read[:, i] = np.interp(grid, stamps, tape["read"][first, i])
    return cmd, read


def response(cmd: np.ndarray, read: np.ndarray) -> dict:
    """The legs' mean frequency response read/command in [F_LO, F_HI]: {f, gain, phase_deg, coherence}, weighted by each leg's excitation."""
    from scipy import signal  # lazy: scipy

    n = int(SEGMENT_S * FS)
    x, y = cmd - cmd.mean(axis=0), read - read.mean(axis=0)
    f, per_leg = signal.welch(x, FS, nperseg=n, axis=0)
    pxx = np.sum(per_leg, axis=1)
    pyy = np.sum(signal.welch(y, FS, nperseg=n, axis=0)[1], axis=1)
    pxy = np.sum(signal.csd(x, y, FS, nperseg=n, axis=0)[1], axis=1)  # (conj(command) x read: a leg's own sign cancels)
    band = (f >= F_LO) & (f <= F_HI) & (pxx > 0.02 * np.max(pxx[(f >= F_LO) & (f <= F_HI)]))
    h = pxy[band] / pxx[band]
    return {
        "f": f[band].tolist(),
        "gain": np.abs(h).tolist(),
        "phase_deg": np.degrees(np.angle(h)).tolist(),
        "coherence": (np.abs(pxy[band]) ** 2 / (pxx[band] * pyy[band])).tolist(),
    }


def torque_model(home) -> dict:
    """The model's torque terms at `home` (small motions about it): M and |g| (crank), ratio, efficiency, rotor inertia."""
    from core import paths  # lazy: the rig's file
    from host.rules.dynamics import model_for  # lazy: MuJoCo

    dyn = model_for(json.loads((paths.ROOT / "web" / "assets" / "rig.json").read_text()))
    m = dyn.model(np.asarray(home, float))
    return {"M": m["M"], "g": m["g"], "N": dyn.drive["ratio"], "eta": dyn.drive["efficiency"], "j0": dyn.j0}


def motor_torque(model: dict, accel: np.ndarray) -> np.ndarray:
    """|g + M a| through the gear plus the rotor's own, N m at each motor, for crank accelerations `accel` (n, 6) rad/s2."""
    crank = np.abs(model["g"] + accel @ model["M"].T)
    return crank / (model["eta"] * model["N"]) + model["j0"] * model["N"] * np.abs(accel)


def error_points(cmd: np.ndarray, read: np.ndarray, model: dict) -> list[dict]:
    """Per WINDOW_S window: the largest motor torque needed (mN m) and the legs' largest rms following error (crank deg)."""
    from scipy import signal  # lazy: scipy

    k = 41  # samples: the fit's second derivative keeps 0.993 of a 6 Hz sine (a 51-sample cubic fit keeps 0.76)
    accel = signal.savgol_filter(cmd, k, 5, deriv=2, delta=1.0 / FS, axis=0)
    tau, err = motor_torque(model, accel), np.degrees(read - cmd)
    n = int(WINDOW_S * FS)
    out = []
    for a in range(k, len(cmd) - n - k, n):
        w = slice(a, a + n)
        if np.ptp(cmd[w], axis=0).max() > np.radians(0.2):  # (a window at rest says nothing about moving)
            out.append({"torque_mNm": float(tau[w].max() * 1000), "err_deg": float(np.sqrt((err[w] ** 2).mean(axis=0)).max())})
    return out


def analyse(path: Path, model: dict) -> dict:
    cmd, read = resample(load_tape(path))
    return {"response": response(cmd, read), "points": error_points(cmd, read, model)}
