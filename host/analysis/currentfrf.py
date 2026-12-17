"""A chirp's tape as the drives' dynamic response (host/analysis/currentsweep.py): the frequency response from the command to the encoder
reads of each leg, the following error a level adds over the baseline level's at each frequency, and the motor torque the model says the
motion needs there.

The command is the tape's `sent` at its tick's host time; a read's own time is its G474 stamp moved to the host clock (stamp - theta)."""

from __future__ import annotations

import json
from pathlib import Path

import numpy as np

from host.tapes.tape import read as read_tape

FS = 500.0  # Hz: the grid both signals are resampled to
F_LO, F_HI = 0.4, 8.0  # Hz: the band reported
SEGMENT_S = 4.0  # s: a Welch segment (0.25 Hz bins)
AMP_MIN = 0.25  # a leg commanded less than this share of the largest says nothing about following


def load_tape(path: Path) -> dict:
    """{t, sent (n, 6), read_t (n, 6), read (n, 6)}: the ticks of a tape (rad, host s), read through tape.read: a tape whose tick time is
    not finite is refused there (#1382), not analysed."""
    t = []
    sent = []
    read_t = []
    read = []
    for r in read_tape(str(path), frames=False).ticks:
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
    """read/command in [F_LO, F_HI]. Over the legs, weighted by each one's excitation: {f, gain, phase_deg, coherence}. Per leg: re, im
    (f, 6); amp, the crank deg each was commanded; sign, whether it moves with the most commanded leg or against it."""
    from scipy import signal  # lazy: scipy

    n = int(SEGMENT_S * FS)
    x, y = cmd - cmd.mean(axis=0), read - read.mean(axis=0)
    f, per_leg = signal.welch(x, FS, nperseg=n, axis=0)
    cross = signal.csd(x, y, FS, nperseg=n, axis=0)[1]
    pxx = np.sum(per_leg, axis=1)
    pyy = np.sum(signal.welch(y, FS, nperseg=n, axis=0)[1], axis=1)
    pxy = np.sum(cross, axis=1)  # (conj(command) x read: a leg's own sign cancels)
    band = (f >= F_LO) & (f <= F_HI) & (pxx > 0.02 * np.max(pxx[(f >= F_LO) & (f <= F_HI)]))
    h = pxy[band] / pxx[band]
    legs = cross[band] / np.maximum(per_leg[band], 1e-30)
    amp = np.degrees(np.subtract(*np.percentile(x, [99.5, 0.5], axis=0))) / 2.0
    return {
        "f": f[band].tolist(),
        "gain": np.abs(h).tolist(),
        "phase_deg": np.degrees(np.angle(h)).tolist(),
        "coherence": (np.abs(pxy[band]) ** 2 / (pxx[band] * pyy[band])).tolist(),
        "re": legs.real.tolist(),
        "im": legs.imag.tolist(),
        "amp": amp.tolist(),
        "sign": np.where(x.T @ x[:, int(np.argmax(amp))] < 0, -1.0, 1.0).tolist(),
    }


def added_error(res: dict, base: dict) -> np.ndarray:
    """At each of `res`'s frequencies, the following error it adds over the baseline's, crank deg: the worst leg's |H - H_base| times the
    amplitude it was commanded (the baseline's own lag and backlash cancel)."""
    f = np.array(res["f"])
    h = np.array(res["re"]) + 1j * np.array(res["im"])
    ref = [np.array(base[k]) for k in ("re", "im")]
    hb = np.column_stack(
        [np.interp(f, base["f"], ref[0][:, i]) + 1j * np.interp(f, base["f"], ref[1][:, i]) for i in range(6)]
    )
    amp = np.array(res["amp"])
    return (np.abs(h - hb) * amp)[:, amp >= AMP_MIN * amp.max()].max(axis=1)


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


def torque_at(res: dict, model: dict, f: float) -> float:
    """The largest motor torque the motion needs at `f` Hz, mN m: each leg's commanded amplitude at that frequency's acceleration."""
    accel = np.array(res["sign"]) * np.radians(res["amp"]) * (2.0 * np.pi * f) ** 2
    return float(max(motor_torque(model, accel).max(), motor_torque(model, -accel).max()) * 1000.0)


def limit(res: dict, base: dict, track_deg: float, band: tuple[float, float]) -> dict:
    """The level against the baseline: added_deg per frequency, and first_f, the lowest frequency of the chirp's `band` where it reaches
    `track_deg` (None: it follows the whole chirp)."""
    added = added_error(res, base)
    f = np.array(res["f"])
    over = f[(added >= track_deg) & (f >= band[0]) & (f <= band[1])]
    return {"added_deg": added.tolist(), "first_f": float(over[0]) if len(over) else None}


def analyse(path: Path) -> dict:
    cmd, read = resample(load_tape(path))
    return response(cmd, read)
