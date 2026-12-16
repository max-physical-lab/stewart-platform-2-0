"""What the plate's IMU adds, measured: the identification (host/cal/imudyn.py) and, from it, the numbers that say where the IMU is more
accurate than the encoders and the camera, and where it is not.

- `response`: the gyro against the encoders' rate (each sensor axis, through the identified mount): the transfer function, its
  coherence, and the residual's spectrum. Where coherence holds, both see the same motion (the encoders' FK is the plate's); where it
  falls with the residual above the sensor's floor, the plate moves in a way the cranks do not say (compliance, backlash, structure); a
  phase that grows with frequency past τ is a lag one of them has that the other does not.
- `floor`: the sensors' noise density at rest (the holds; with the drives holding, so their dither is in it) and the tilt resolution it
  gives in a second, against the encoders' quantum and the camera's tilt noise.
- `summary`: one document of it all, JSON-safe."""

from __future__ import annotations

import numpy as np
from scipy.signal import csd, welch

from . import imudyn as D

BANDS = ((0.1, 1.0), (1.0, 3.0), (3.0, 6.0), (6.0, 10.0), (10.0, 20.0), (20.0, 40.0))  # Hz


def response(m: D.Motion, t: np.ndarray, w: np.ndarray, g: D.GyroFit, seg: float = 4.0) -> dict:
    """Per sensor axis and band: |H|, phase (deg), coherence and the residual's rms (deg/s) of the gyro (bias and sensitivity removed)
    against the encoders' rate turned into the sensor's frame (τ removed: what is left is dispersion)."""
    keep = D._inner(m, np.asarray(t, float), abs(g.tau) + m.win)
    x = (m.w @ g.A)[keep]  # the encoders' rate, unfiltered: the spectra see past the fit's window
    y = ((np.column_stack([np.interp(m.t + g.tau, t, w[:, j]) for j in range(3)]) - g.b) / g.k)[keep]
    fs = 1.0 / m.dt
    n = min(int(seg * fs), int(keep.sum()))
    out = []
    for j in range(3):
        f, pxy = csd(x[:, j], y[:, j], fs, nperseg=n)
        _, pxx = welch(x[:, j], fs, nperseg=n)
        _, pyy = welch(y[:, j], fs, nperseg=n)
        _, pee = welch(y[:, j] - x[:, j], fs, nperseg=n)
        H = pxy / np.where(pxx > 0, pxx, np.nan)
        coh = np.abs(pxy) ** 2 / np.where(pxx * pyy > 0, pxx * pyy, np.nan)
        bands = []
        for lo, hi in BANDS:
            b = (f >= lo) & (f < hi)
            if not b.any() or lo >= fs / 2:
                continue
            wgt = pxx[b] / pxx[b].sum() if pxx[b].sum() > 0 else np.full(b.sum(), 1 / b.sum())
            bands.append(
                {
                    "hz": [lo, hi],
                    "gain": float(np.nansum(np.abs(H[b]) * wgt)),
                    "phase_deg": float(np.degrees(np.angle(np.nansum(H[b] * wgt)))),
                    "coherence": float(np.nansum(coh[b] * wgt)),
                    "residual_dps": float(np.degrees(np.sqrt(np.trapezoid(pee[b], f[b])))),
                    "motion_dps": float(np.degrees(np.sqrt(np.trapezoid(pxx[b], f[b])))),
                }
            )
        out.append(bands)
    return {"axes": out, "seg_s": n / fs}


def floor(
    t: np.ndarray, w: np.ndarray, f: np.ndarray, spans: list, tau: float = 0.0, gyro_bw: float | None = None
) -> dict:
    """The sensors' noise density at rest: Welch over each hold's samples (the IMU's own rate), the median over holds. -> gyro deg/s/√Hz,
    accel µg/√Hz per axis, the rate, and the tilt noise of a 1 s mean (white: density / √(2 · 1 s), the axes' rms). The gyro's band ends at
    half its filter's bandwidth `gyro_bw` (Hz; host/sense/imumount.py Range): above it the filter, not the sensor, sets the density."""
    t = np.asarray(t, float)
    dt = float(np.median(np.diff(t)))
    gd, ad = [], []
    for a, b in spans:
        j = (t >= a + tau) & (t <= b + tau)
        if j.sum() < 256:
            continue
        n = min(256, int(j.sum()))
        fq, pg = welch(np.asarray(w, float)[j], 1 / dt, nperseg=n, axis=0)
        _, pa = welch(np.asarray(f, float)[j], 1 / dt, nperseg=n, axis=0)
        band = (fq > 2) & (fq < 0.4 / dt)
        gband = band & (fq < 0.5 * gyro_bw) if gyro_bw else band
        gd.append(
            np.sqrt(np.median(pg[gband], axis=0))
        )  # (one-sided PSD: the datasheets' density, rms = it × √bandwidth)
        ad.append(np.sqrt(np.median(pa[band], axis=0)))
    if not gd:
        return {"holds": 0}
    g, a = np.median(gd, axis=0), np.median(ad, axis=0)
    return {
        "holds": len(gd),
        "rate_hz": 1 / dt,
        "gyro_dps_rthz": np.degrees(g).tolist(),
        "accel_ug_rthz": (a * 1e6).tolist(),
        "tilt_1s_deg": float(np.degrees(np.sqrt(np.mean(a**2)) / np.sqrt(2.0))),
    }


def _fits(m: D.Motion | list[D.Motion], t, w, A0) -> tuple[D.GyroFit, dict]:
    g = D.fit_gyro(m, t, w, A0)
    sd = g.sd
    return g, {
        "tau_ms": g.tau * 1e3,
        "corr": g.corr,
        "k": g.k.tolist(),
        "k_sd": np.asarray(sd["k"]).tolist(),
        "rot_sd_deg": np.degrees(sd["rot"]).tolist(),
        "excited": [
            bool(x) for x in (np.asarray(sd["rot"]) < 0.5 * D.ROT_TOL)
        ],  # (a turn the data pins to under half its prior)
        "gains_held": bool(
            g.gains_held
        ),  # (not every turn pinned to GAIN_TURN_SD: the gains are the datasheet's, not fitted, #364)
        "bias_dps": np.degrees(g.b).tolist(),
        "rms_dps": float(np.degrees(g.rms)),
        "n": g.n,
    }


def summary(
    motions: list[D.Motion],
    t,
    w,
    f,
    R_h: np.ndarray,
    f_h: np.ndarray,
    r_cad,
    A_cad: np.ndarray,
    spans: list | None = None,
    gyro_bw: float | None = None,
) -> dict:
    """One campaign's identification: the IMU's mapped times `t`, its rate `w` (rad/s) and specific force `f` (g); the encoders'
    `motions` (each a record of its own); the holds' attitudes `R_h` and the IMU's means there `f_h`; the CAD's lever arm `r_cad` (mm,
    the start) and frame `A_cad` (the gyro fit's prior); `spans` the holds' (start, end) host s for the noise floor, `gyro_bw` its gyro filter's Hz. Each motion is fitted on its
    own (their spread against the joint fit: what each one alone pins) and all as one (`joint`: the mount, τ, k and b the static and
    lever fits take; a motion that turns about one axis pins the mount about the other two only)."""
    gs = [_fits(m, t, w, A_cad) for m in motions]
    g, joint = _fits(motions, t, w, A_cad)
    doc: dict = {
        "gyro": {
            "per_motion": [d for _, d in gs],
            "joint": joint,
            "A": g.A.tolist(),
            "mount_spread_deg": float(max(np.degrees(D.angle(g.A, h.A)) for h, _ in gs)),
            "vs_cad_deg": float(np.degrees(D.angle(g.A, A_cad))),
        },
        "response": [response(m, t, w, h) for m, (h, _) in zip(motions, gs, strict=True)],
        "holds": len(R_h),
    }
    if spans:
        doc["floor"] = floor(t, w, f, spans, g.tau, gyro_bw)
    if len(R_h) < 4:
        return doc
    st = D.fit_static(R_h, f_h, g.A)
    doc["static"] = {
        "level_deg": np.degrees(st.level).tolist(),
        "level_sd_deg": np.degrees(st.sd["level"]).tolist(),
        "k": st.k.tolist(),
        "k_sd": st.sd["k"].tolist(),
        "bias_g": st.b.tolist(),
        "bias_sd_g": st.sd["b"].tolist(),
        "rms_g": st.rms,
        "tilt_vs_encoders_deg": np.degrees(st.tilt).tolist(),
    }
    lv = [D.fit_lever(m, t, f, h.tau, g.A, st, r_cad) for m, (h, _) in zip(motions, gs, strict=True)]
    wts = np.array([1 / np.maximum(x.sd, 1e-3) ** 2 for x in lv])
    r = (wts * np.array([x.r for x in lv])).sum(0) / wts.sum(0)
    doc["lever"] = {
        "r_mm": r.tolist(),
        "per_motion_mm": [x.r.tolist() for x in lv],
        "sd_mm": [x.sd.tolist() for x in lv],
        "vs_cad_mm": (r - np.asarray(r_cad, float)).tolist(),
        "rms_g": [x.rms for x in lv],
    }
    doc["_fits"] = {"gyro": g, "static": st, "lever": r}  # (the objects, for a caller: dropped before JSON)
    return doc
