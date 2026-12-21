"""The camera against the encoders while the plate moves: an imurec --wide record's motions (host/analysis/imurec.py), each under a camd
recording. The third source of the record's comparison; the IMU against the encoders is host/analysis/imuana.py's (host/cal/imureport.py).

Every frame is judged as the hub judges a streamed row (host/camera/visionwork.py VisionWork, the record's store): the crank errors e at the
encoders' reads at its exposure, so each leg's camera angle is θ = q + e. Then, per motion:
- τ, the camera's offset (exposure → camd's arrival), from this motion (host/camera/visiondelay.py estimate);
- per leg: the constant (the zero as the camera sees it, deg) and the step at each reversal of the crank (deg: where a backlash the
  encoders do not see, or the camera's motion blur, would show), fitted with τ (compare), and the residual's rms after them;
- per leg and band: gain, phase and coherence of θ against q (scipy.signal csd/welch, as imureport.response), both on a uniform grid at the
  camera's own rate (≤ 15 Hz, vision/camd.py MAX_FPS: bands to its Nyquist only).
Clocks: camd and this record's tap read the same monotonic clock (felix), mapped to link time by clock.jsonl's offset (imuana.load_imu).

    SP2_STATE_DIR=~/sp2-state uv run python -m host.analysis.camtrack NAME [--every K]      (writes <record>/camtrack.json)
"""

from __future__ import annotations

import argparse
import json
import tempfile
from pathlib import Path

import numpy as np
from scipy.signal import csd, welch

from core import paths
from host.cal.visionlimits import TRUST_PX
from host.camera import visiondelay as VD

BANDS = ((0.1, 1.0), (1.0, 3.0), (3.0, 7.5))  # Hz: the camera's ~15 Hz frames
SEG_S = 8.0  # s: Welch segments (0.125 Hz bins)
MOVING = 0.05  # rad/s of crank: a leg faster than this is moving (12-05 follow-1205c: at rest the reads differentiate to ≤ 0.012, p99 0.005; moving 92 % of rows above)
REFINE_S, STEP_S = 0.02, 2.5e-4  # s: τ refined within ±20 ms of the hub's estimate, on a 0.25 ms grid


def reader(t: np.ndarray, q: np.ndarray):
    """read_at(ts) -> (q, v) rad, rad/s (N, legs) of the encoders' reads (t (M,) link s, q (M, legs)); NaN outside them (visiondelay.estimate)."""
    v = np.gradient(q, t, axis=0)

    def at(ts):
        ts = np.asarray(ts, float)
        inside = (ts >= t[0]) & (ts <= t[-1])
        Q = np.column_stack([np.interp(ts, t, q[:, j]) for j in range(q.shape[1])])
        V = np.column_stack([np.interp(ts, t, v[:, j]) for j in range(q.shape[1])])
        Q[~inside], V[~inside] = np.nan, np.nan
        return Q, V

    return at


def compare(t_recv: np.ndarray, theta: np.ndarray, read_at) -> dict:
    """The camera's angles (t_recv (N,) link s of arrival, theta (N, legs) rad) against the encoders (read_at): τ, then per leg and band.
    The hub's τ (visiondelay.estimate: each leg's constant only) is biased by a step at each reversal (its residual correlates with the
    velocity: 12-05 synthetic, a 0.8° step read 0.68-0.72°), so τ is refined around it with the step in the model: per leg
    θ − q(t − τ) = c + s·sign(v), least squares over τ within REFINE_S of the hub's, on a STEP_S grid."""
    lag = VD.estimate(t_recv, theta, read_at)
    doc: dict = {"tau_hub": lag.as_dict()}
    if not lag.ok:
        return doc
    fits = [
        _fit(t_recv, theta, read_at, tau)
        for tau in np.arange(lag.tau - REFINE_S, lag.tau + REFINE_S + STEP_S / 2, STEP_S)
    ]
    tau, sse, ok, q, coef = min(fits, key=lambda f: sum(f[1]))
    th = theta[ok]
    legs = []
    for j in range(th.shape[1]):
        r = th[:, j] - q[:, j]
        legs.append(
            {
                "const_deg": float(np.degrees(coef[j][0])),
                "step_deg": float(np.degrees(2 * coef[j][1])),
                "rms_deg": float(np.degrees(np.std(r))),
                "rms_fit_deg": float(np.degrees(np.sqrt(sse[j] / len(r)))),
            }
        )
    doc |= {"tau_s": float(tau), "legs": legs, "bands": bands(t_recv[ok] - tau, th, q), "frames": int(ok.sum())}
    return doc


def _fit(t_recv, theta, read_at, tau: float) -> tuple:
    """(τ, sse per leg, rows used, q at them, [c, s] per leg) of θ − q(t − τ) = c + s·sign(v) per leg."""
    q, v = read_at(t_recv - tau)
    ok = np.isfinite(q).all(axis=1) & np.isfinite(theta).all(axis=1)
    q, v, th = q[ok], v[ok], theta[ok]
    coef, sse = [], []
    for j in range(th.shape[1]):
        X = np.column_stack([np.ones(len(q)), np.sign(v[:, j])])
        b, res = np.linalg.lstsq(X, th[:, j] - q[:, j], rcond=None)[:2]
        coef.append(b)
        sse.append(float(res[0]) if len(res) else float(np.sum((th[:, j] - q[:, j] - X @ b) ** 2)))
    return tau, sse, ok, q, coef


def bands(t: np.ndarray, th: np.ndarray, q: np.ndarray) -> list:
    """Per leg and band: gain, phase (deg), coherence of θ against q, each resampled to a uniform grid at the frames' median rate."""
    dt = float(np.median(np.diff(t)))
    g = np.arange(t[0], t[-1], dt)
    fs, n = 1 / dt, min(int(SEG_S / dt), len(g))
    out = []
    for j in range(th.shape[1]):
        x, y = np.interp(g, t, q[:, j]), np.interp(g, t, th[:, j])
        x, y = x - x.mean(), y - y.mean()
        f, pxy = csd(x, y, fs, nperseg=n)
        _, pxx = welch(x, fs, nperseg=n)
        _, pyy = welch(y, fs, nperseg=n)
        H, coh = pxy / np.where(pxx > 0, pxx, np.nan), np.abs(pxy) ** 2 / np.where(pxx * pyy > 0, pxx * pyy, np.nan)
        row = []
        for lo, hi in BANDS:
            b = (f >= lo) & (f < hi)
            if not b.any() or pxx[b].sum() <= 0:
                continue
            w = pxx[b] / pxx[b].sum()
            row.append(
                {
                    "hz": [lo, hi],
                    "gain": float(np.nansum(np.abs(H[b]) * w)),
                    "phase_deg": float(np.degrees(np.angle(np.nansum(H[b] * w)))),
                    "coherence": float(np.nansum(coh[b] * w)),
                    "motion_deg": float(np.degrees(np.sqrt(np.trapezoid(pxx[b], f[b])))),
                }
            )
        out.append(row)
    return out


def frames(cam_dir: Path, off: float, every: int = 1) -> tuple[np.ndarray, list]:
    """camd's rows of a recording: (link s of arrival (N,), [(ids, px)]), every `every`-th frame with corners."""
    rows = [json.loads(x) for x in (cam_dir / "rows.jsonl").read_text().splitlines()]
    rows = [r for r in rows if r.get("ids")][::every]
    return np.array([r["mono"] + off for r in rows]), [
        (np.asarray(r["ids"], int), np.asarray(r["px"], float).reshape(-1, 2)) for r in rows
    ]


def motion(work, geom, row: dict, off: float, tau0: float, every: int) -> dict:
    """One motion of the record: its tape's reads, its camd frames judged at the reads at arrival − tau0, compared."""
    from host.tapes.runlog import RunLog  # lazy: the tape reader
    from vision.camd_core import OUT  # lazy: the daemon's core (cv2)

    run = RunLog.from_tape(Path(row["tape"]))
    reads = [run.host_reads(i) for i in range(6)]  # (the hub's frame: its judge's, Follow's)
    t0, t1 = max(r[0][0] for r in reads), min(r[0][-1] for r in reads)
    t = np.arange(t0, t1, 0.002)
    q = np.column_stack([np.interp(t, *r) for r in reads])
    read_at = reader(t, q)
    t_recv, obs = frames(OUT / row["tag"][-40:], off, every)
    moving = np.flatnonzero(np.abs(np.gradient(q, t, axis=0)).max(axis=1) > MOVING)
    if len(
        moving
    ):  # only the frames while the cranks move: a still crank carries no τ, and a motion that faulted keeps recording at rest
        a, b = (
            t[moving[0]] + tau0,
            t[moving[-1]] + tau0,
        )  # (12-05 follow-1205c: 23 s of motion in 200 s of recording read "velocity barely changes")
        keep = [k for k, x in enumerate(t_recv) if a <= x <= b]
        t_recv, obs = t_recv[keep], [obs[k] for k in keep]
    q0, _ = read_at(t_recv - tau0)
    theta, kept, rms = [], [], []
    for k, (ids, px) in enumerate(obs):
        if not np.isfinite(q0[k]).all():
            continue
        try:
            j = work.judge(None, {"q": q0[k], "ids": ids, "px": px, "mono": float(t_recv[k])}, geom)
        except ValueError:  # (a frame no flat fits, too few corners: not judged, as the hub's stream drops it)
            continue
        if j["rms_px"] <= TRUST_PX:
            theta.append(q0[k] + np.radians(j["e_deg"]))
            kept.append(k)
            rms.append(j["rms_px"])
    doc = compare(t_recv[kept], np.array(theta).reshape(-1, 6), read_at) if len(kept) else {"tau_hub": None}
    return {
        "i": row["i"],
        "script": row["script"],
        "params": row["params"],
        "frames_seen": len(obs),
        "frames_judged": len(kept),
        "rms_px": float(np.median(rms)) if rms else None,
        **doc,
    }


def analyse(d: Path, every: int = 1) -> dict:
    from core.rig import rig_of  # lazy: the rig
    from host.camera.visionwork import VisionWork  # lazy: cv2, numba
    from host.rules.applied import (
        Applied,
        latency_of,
    )  # lazy: the hub's reading of the store (its identification, its latency)

    hdr = json.loads((d / "header.json").read_text())
    off = max(
        r["t"] - r["mono"]
        for r in map(json.loads, (d / "clock.jsonl").read_text().splitlines())
        if r.get("t") is not None
    )
    store = hdr["store"]
    tau0 = (latency_of(store) or (0.0, 0.0))[0]
    work = VisionWork(rig_of())
    with tempfile.TemporaryDirectory() as tmp:
        path = Path(tmp) / "calibration.json"
        path.write_text(json.dumps(store))
        geom = Applied.load(path).geom  # (the identification the hub drove and judged by when the record was taken)
        if (
            geom is None
        ):  # the judge takes only an accepted identification (visionwork): a record without one is not analysed, and says so
            return {
                "record": d.name,
                "tau0_s": tau0,
                "judge": None,
                "every": every,
                "motions": [],
                "why": "no accepted identification in this record: nothing to judge by",
            }
        rows = [json.loads(x) for x in (d / "motions.jsonl").read_text().splitlines()]
        out = [motion(work, geom, r, off, tau0, every) for r in rows if r.get("camd") and r["camd"].get("ok")]
    return {"record": d.name, "tau0_s": tau0, "judge": work.kind, "every": every, "motions": out}


def headline(doc: dict) -> str:
    lines = [
        f"camtrack {doc['record']}: judge {doc['judge']}, τ0 {doc['tau0_s'] * 1e3:.1f} ms, {len(doc['motions'])} motions"
    ]
    for m in doc["motions"]:
        hub = m.get("tau_hub") or {}
        if not m.get("legs"):
            lines.append(
                f"  {m['i']:2d} {m['script']:6s} {m['frames_judged']}/{m['frames_seen']} judged: {hub.get('why') if hub else 'no frames'}"
            )
            continue
        lines.append(
            f"  {m['i']:2d} {m['script']:6s} τ {m['tau_s'] * 1e3:6.1f} ms (hub's {hub['tau'] * 1e3:.1f}±{hub['sd'] * 1e3:.1f}), const {[round(x['const_deg'], 2) for x in m['legs']]}°, "
            f"rms {[round(x['rms_deg'], 2) for x in m['legs']]}°, step {[round(x['step_deg'], 2) for x in m['legs']]}°"
        )
    return "\n".join(lines)


def main() -> None:
    ap = argparse.ArgumentParser(description=(__doc__ or "").split("\n\n")[0])
    ap.add_argument("name")
    ap.add_argument("--every", type=int, default=1, help="judge every K-th frame (a quicker first look)")
    a = ap.parse_args()
    d = paths.imu_dir(a.name)
    doc = analyse(d, a.every)
    (d / "camtrack.json").write_text(json.dumps(doc, indent=1))
    print(headline(doc))


if __name__ == "__main__":
    main()
