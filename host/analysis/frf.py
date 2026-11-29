"""The frequency response of the legs, command -> read, from a run: H(f) = Pxy / Pxx (Welch, nperseg 512 at 200 Hz, the six legs averaged),
reported only where the coherence is at least COH_MIN in every leg. A smooth run (arrive, roundtrip) has no energy above ~2 Hz, and an
FRF without coherence there is noise: only an exciting run (host/analysis/protocol.py's chirps) gives a response over the band.

    uv run python -m host.analysis.frf RUN ... [--coh 0.9]     one table per run: f, |H|, phase, delay = -phase / (2 pi f), coherence

The delay is the principal phase's (valid while 2 pi f D < pi: 8 Hz for 60 ms). The ticks' command and read are resampled onto the
5 ms grid of tape.REPLAY_DT first (linear, on link time), the same grid the replays use."""

from __future__ import annotations

import argparse
import sys

import numpy as np
from scipy import signal

from host import tape

FS = 1.0 / tape.REPLAY_DT  # Hz
NPERSEG = 512
COH_MIN = 0.9


def frf(t, cmd, read, nperseg: int = NPERSEG, coh_min: float = COH_MIN) -> dict:
    """t (s, N), cmd and read (deg, N x 6) -> {"f", "mag", "phase_deg", "delay_ms", "coh"} (lists; only the bins whose coherence is >= coh_min in
    every leg, the lowest leg's coherence in "coh"), plus "n_bins", "n_pass". ValueError: fewer than `nperseg` samples."""
    t, cmd, rd = np.asarray(t, float), np.asarray(cmd, float), np.asarray(read, float)
    u = np.arange(t[0], t[-1], tape.REPLAY_DT)
    if len(u) < nperseg:
        raise ValueError(f"{len(u)} samples at {FS:g} Hz: an FRF needs at least {nperseg}")
    c = np.stack([np.interp(u, t, cmd[:, i]) for i in range(6)], 1)
    r = np.stack([np.interp(u, t, rd[:, i]) for i in range(6)], 1)
    H, coh = [], []
    for i in range(6):
        f, pxx = signal.welch(c[:, i], FS, nperseg=nperseg)
        _, pxy = signal.csd(c[:, i], r[:, i], FS, nperseg=nperseg)
        _, cxy = signal.coherence(c[:, i], r[:, i], FS, nperseg=nperseg)
        H.append(pxy / np.maximum(pxx, 1e-300))
        coh.append(cxy)
    h, cmin = np.mean(H, 0), np.min(coh, 0)
    k = (cmin >= coh_min) & (f > 0)
    return {"f": f[k].tolist(), "mag": np.abs(h[k]).tolist(), "phase_deg": np.degrees(np.angle(h[k])).tolist(),
            "delay_ms": (-np.angle(h[k]) / (2 * np.pi * f[k]) * 1e3).tolist(), "coh": cmin[k].tolist(), "n_bins": int(len(f) - 1), "n_pass": int(k.sum())}


def of_recording(rec: tape.Recording, **kw) -> dict:
    """frf of a run's 'running' ticks."""
    T = [x for x in rec.ticks if x["phase"] == "running" and x.get("theta_cmd")]
    return frf([x["t"] for x in T], [x["theta_cmd"] for x in T], [x["theta_read"] for x in T], **kw)


def table(res: dict) -> list[str]:
    out = [f"{'f Hz':>7s}{'|H|':>8s}{'phase deg':>11s}{'delay ms':>10s}{'coh':>7s}"]
    out += [f"{f:7.2f}{m:8.4f}{p:11.2f}{d:10.2f}{c:7.3f}" for f, m, p, d, c in zip(res["f"], res["mag"], res["phase_deg"], res["delay_ms"], res["coh"])]
    out.append(f"{res['n_pass']} of {res['n_bins']} bins have coherence >= the gate" + ("" if res["n_pass"] else ": no response to report (the run has no energy to see one)"))
    return out


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(prog="python -m host.analysis.frf", description=(__doc__ or "").splitlines()[0])
    ap.add_argument("runs", nargs="+", help="run files (.jsonl or .jsonl.gz)")
    ap.add_argument("--coh", type=float, default=COH_MIN, help="coherence gate (default 0.9)")
    a = ap.parse_args(argv)
    for p in a.runs:
        print(p)
        print("\n".join(table(of_recording(tape.read(p), coh_min=a.coh))))
    return 0


if __name__ == "__main__":
    sys.exit(main())
