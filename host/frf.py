"""The machine's frequency response from a chirp (host/battery.py): the
deviation's spectrum over the applied load's, averaged in log-spaced bands
(H1 = ΣYU*/Σ|U|² per band, over the whole record: a log chirp has energy at
every frequency it sweeps), gain and phase, and the band's coherence
|ΣYU*|²/(Σ|U|²Σ|Y|²) (1: the response is the load's alone, linear). The
bands start past the chirp's faded ends (×EDGE inside f0, f1) and are
merged until each holds MIN_BINS: a single bin's coherence is 1 whatever
the data. The load's samples are each the mean over the millisecond before
the deviation's sample (host/trial.py): half a sample late, taken back as
a phase of −ω·SAMPLE/2. `low` is the lowest band's gain (≈ the static
compliance where the response is flat there)."""

from __future__ import annotations

import numpy as np

from .trial import SAMPLE

EDGE, MIN_BINS = 1.15, 4

# the chirps: (name, the disturb fields, input column, output column, units) — trace columns:
# t, deviation (x y z mm, roll pitch yaw deg), force (3 N), torque (3 N·m)
CHIRPS = (
    ("z: vertical force at the center", {"kind": "chirp", "size": 1.0, "at": [0, 0], "dir": [0, 0, -1]}, 9, 3, "mm/N"),
    ("x: horizontal force at the center", {"kind": "chirp", "size": 1.0, "at": [0, 0], "dir": [1, 0, 0]}, 7, 1, "mm/N"),
    ("roll: torque about x", {"kind": "chirp", "on": "torque", "axis": "roll", "size": 0.05}, 10, 4, "deg/(N·m)"),
    ("yaw: torque about z", {"kind": "chirp", "on": "torque", "axis": "yaw", "size": 0.05}, 12, 6, "deg/(N·m)"),
)


def response(trace: np.ndarray, u_col: int, y_col: int, f0: float, f1: float, bands: int = 36) -> dict:
    """Gain, phase (deg) and coherence of y over u in `bands` log bands across [f0, f1] (u, y along the same
    world axis: a compliance's phase is 0 where the plate gives way with the load)."""
    u, y = trace[:, u_col], trace[:, y_col]
    U, Y = np.fft.rfft(u - u.mean()), np.fft.rfft(y - y.mean())
    f = np.fft.rfftfreq(len(u), SAMPLE)
    Y = Y * np.exp(-1j * np.pi * f * SAMPLE)  # the load's half-sample lateness (above)
    edges = np.geomspace(f0 * EDGE, f1 / EDGE, bands + 1)
    out = {"f": [], "gain": [], "phase": [], "coherence": []}
    lo = edges[0]
    for hi in edges[1:]:
        k = (f >= lo) & (f < hi)
        if k.sum() < MIN_BINS and hi < edges[-1]:
            continue  # too few bins yet: merged with the next band
        lo, f_mid = hi, float(np.sqrt(f[k].min() * f[k].max())) if k.any() else None
        if f_mid is None:
            continue
        yu, uu, yy = (Y[k] * U[k].conj()).sum(), (np.abs(U[k]) ** 2).sum(), (np.abs(Y[k]) ** 2).sum()
        out["f"].append(f_mid)
        out["gain"].append(float(abs(yu) / uu))
        out["phase"].append(float(np.degrees(np.angle(yu / uu))))
        out["coherence"].append(float(abs(yu) ** 2 / (uu * yy)) if yy > 0 else 0.0)
    out["phase"] = np.degrees(np.unwrap(np.radians(out["phase"]))).tolist()
    g = np.array(out["gain"])
    i = int(g.argmax())
    out["peak"] = {"f": out["f"][i], "gain": float(g[i]), "static": float(g[0]), "low": out["f"][0]}
    return out


def plot(frfs: list, path) -> None:
    """A Bode plot of every chirp's response (gain normalized to its lowest band)."""
    import matplotlib  # noqa: PLC0415 — only for the report
    matplotlib.use("Agg")
    import matplotlib.pyplot as plt  # noqa: PLC0415
    fig, (a, b) = plt.subplots(2, 1, figsize=(7, 6), sharex=True)
    for r in frfs:
        g = np.array(r["gain"])
        a.loglog(r["f"], g / g[0], label=f"{r['name']} ({g[0]:.3g} {r['units']} static)")
        b.semilogx(r["f"], r["phase"])
    a.set_ylabel("gain / static")
    a.legend(fontsize=7)
    a.grid(True, which="both", alpha=0.3)
    b.set_ylabel("phase (deg)")
    b.set_xlabel("frequency (Hz)")
    b.grid(True, which="both", alpha=0.3)
    fig.suptitle("Compliance in Stream-hold at home (chirp 0.5–30 Hz)")
    fig.tight_layout()
    fig.savefig(path, dpi=130)
    plt.close(fig)
