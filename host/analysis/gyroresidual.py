"""The moving-gyro residual alarm of #1617, measured on the REAL tapes only (no hub, no bench).

A tape (host/tapes/tape.py) holds the encoders' reads and the commanded cranks per control tick and the plate IMU's lines (`aux`). The plate's
angular rate follows from the cranks through the forward kinematics (kin/crank.py CrankIK.forward, as host/analysis/imuana.py); the gyro reads
it directly. The residual is the gyro, in the plate's frame, less that rate. Stages, each a subcommand:

    survey   which tapes carry IMU samples with motion (the tape's own header, events and ticks)
    plan     the tapes the measurement reads (fit, held-out, anomaly)
    extract  one compact file per tape (pose on the grid and the IMU's samples), a tape at a time, so the measurement reads megabytes
    run      the whole measurement over the compact files: mount fit on the fit tapes, then on the held-out tapes the lag, the rest bias against
             temperature, the residual envelope per speed band, a one-tooth slip injected into the held-out traces, and stale and missing IMU
             telemetry; figures and the result document into the output directory

    uv run --frozen python -m host.analysis.gyroresidual survey TAPEDIR SURVEY_OUT
    uv run --frozen python -m host.analysis.gyroresidual plan SURVEY_OUT TAPEDIR
    uv run --frozen python -m host.analysis.gyroresidual extract [--sent] COMPACTDIR TAPE...
    uv run --frozen python -m host.analysis.gyroresidual run COMPACTDIR SURVEY_OUT OUTDIR

Assumptions that the data does not settle are named where they are used (SLIP_S, DLPF_HZ); a slip's duration is not measured by any tape."""

from __future__ import annotations

import argparse
import hashlib
import json
import math
from dataclasses import dataclass, replace
from pathlib import Path

import numpy as np
from scipy.signal import butter
from scipy.spatial.transform import Rotation

from core.peak import parabola_vertex
from core.rig import rig_of
from host.cal import imudyn as D
from host.rules import zeros
from host.sense import imumount as IM
from host.tapes import imutape
from host.tapes.runlog import RunLog
from kin.crank import CrankIK
from space.scene import home_pose

GRID = 0.005  # s: the common grid (the IMU's 200 Hz; the encoders' reads are interpolated to it, as host/analysis/imuana.py)
DPS = 180.0 / math.pi
REST_RATE = D.HOLD_RATE  # rad/s: the encoders' rate under which the plate is still (0.3 deg/s)
REST_MIN_S = 0.5  # s: the least still stretch whose gyro mean is taken as the bias (the live window needs 0.4 s, host/sense/motionwindow.py)
MAX_GAP_S = 0.025  # s: the live comparison's longest allowed sample gap (host/sense/motionwindow.py MAX_SAMPLE_GAP)
MOVING_DPS = 1.0  # deg/s: the plate counts as moving above this (encoders' rate)
BANDS_DPS = (0.0, 0.5, 1.0, 2.0, 5.0, 10.0, 20.0, 40.0, 1e9)  # |predicted rate| bands
LAG_SPAN_S = 0.25
TOOTH_STAGE2_DEG = (
    zeros.TOOTH_CRANK_DEG
)  # 360/80: one tooth of the 80-tooth crank pulley (docs/mechanics.md, the gearbox table), at the crank
TOOTH_STAGE1_DEG = (
    TOOTH_STAGE2_DEG / 4
)  # one tooth of the 80-tooth intermediate pulley (the first 20:80 stage), at the crank
SLIP_S = (0.01, 0.02, 0.05, 0.1, 0.2, 0.5)  # s: the slip's duration, not measured by any tape: swept
SLIP_MAIN_S = 0.05  # s: the one the headline numbers use
DLPF_HZ = (
    IM.RANGE.gyro_bw_hz
)  # the sensor's gyro filter in every recording (imu cfg 1 1 3): modelled as a 2nd-order Butterworth
WINDOWS_S = (0.2, 0.5, 1.0)  # s: the angle residual's windows
FIT_RECORDINGS = 12  # the mount fit takes the fit recordings with the most motion (its cost grows with the samples)
TRIALS = 100  # injected slips per recording and duration
SEED = 20261221


# ---------------------------------------------------------------- loading


@dataclass
class Rec:
    """What the comparison keeps of a tape: its identity and the IMU's samples (the tick columns are used once, to prepare the grid)."""

    name: str
    nbytes: int
    sha256: str
    label: str
    machine: str
    secs: float  # the tape's span, host s
    ticks: int
    t_imu: np.ndarray  # host s of each IMU sample (ESP stamp mapped by the least arrival delay)
    w: np.ndarray  # (n, 3) rad/s: the gyro in the sensor's axes
    temp: np.ndarray  # (n,) deg C: the die's temperature


def sha256_of(path: Path) -> str:
    h = hashlib.sha256()
    with path.open("rb") as f:
        for chunk in iter(lambda: f.read(1 << 20), b""):
            h.update(chunk)
    return h.hexdigest()


def load(path: Path, *, digest: bool = False) -> tuple[Rec, RunLog, dict]:
    """The tape's identity and IMU samples, its tick columns apart, and what the survey records of it (faults, whether the IMU's ranges were assumed)."""
    run, rec = RunLog.read_tape(path, frames=False)
    imu = imutape.of(rec)
    t_imu = D.host_times(imu.stamp, imu.t) if len(imu) > 2 else imu.t.copy()
    secs = float(run.tick_t[-1] - run.tick_t[0]) if len(run.tick_t) > 1 else 0.0
    r = Rec(
        path.name.removesuffix(".tape.mcap"),
        path.stat().st_size,
        sha256_of(path) if digest else "",
        str(rec.header.get("label") or ""),
        str(rec.header.get("machine", "")),
        secs,
        int(len(run.tick_t)),
        t_imu,
        imu.w,
        imu.temp,
    )
    info = {
        "faults": faults_of([e for e in rec.events if e.get("type") == "log"], rec.end or {}),
        "imu_range_assumed": bool(imu.assumed),
    }
    return r, run, info


def grid_poses(ik: CrankIK, q: np.ndarray) -> tuple[np.ndarray, np.ndarray]:
    """(pose per row, valid per row): the forward kinematics warm-started row to row; a row that does not close keeps the last pose."""
    out, ok, g = np.zeros((len(q), 6)), np.zeros(len(q), bool), np.asarray(home_pose(), float)
    for i, qi in enumerate(q):
        if np.isfinite(qi).all():
            try:
                g = ik.forward(qi, g)
                ok[i] = True
            except ValueError:
                pass
        out[i] = g
    return out, ok


def encoder_motion(ik: CrankIK, run: RunLog) -> tuple[D.Motion, np.ndarray]:
    """The plate's motion from the encoders' reads (each leg's own, trim applied) on the GRID, and the grid's validity (FK closed, all legs read)."""
    reads = [run.host_reads(i) for i in range(6)]
    t0, t1 = max(x[0][0] for x in reads), min(x[0][-1] for x in reads)
    t = np.arange(t0, t1, GRID)
    q = np.column_stack([np.interp(t, *x) for x in reads])
    pose, ok = grid_poses(ik, q)
    return D.motion(t, pose), ok


def sent_motion(ik: CrankIK, run: RunLog, t: np.ndarray) -> tuple[D.Motion, np.ndarray]:
    """The same from the cranks the host sent (the command the drives were given), on the grid `t`."""
    q = np.column_stack([np.interp(t, run.tick_t, run.sent[:, i]) for i in range(6)])
    pose, ok = grid_poses(ik, q)
    return D.motion(t, pose), ok


def temps_at(r: Rec, t: np.ndarray) -> np.ndarray:
    return np.interp(t, r.t_imu, r.temp)


# ---------------------------------------------------------------- survey


def faults_of(log: list, end: dict) -> list[str]:
    """What the tape's own log and end line say went wrong: a fault, a trip, a stop, a stall or a write failure."""
    out = []
    for e in log:
        f = e.get("fields") or {}
        what = e.get("what")
        if what == "state" and f.get("fault"):
            out.append(f"state fault {f.get('fault')}")
        elif (
            what in ("process_stall", "thread_stall", "write_stall", "continuity")
            or "trip" in str(what)
            or "stop" in str(what)
        ):
            out.append(str(what))
    if end.get("ended") not in ("done", "ended", "off"):
        out.append(f"ended={end.get('ended')}")
    if (end.get("dropped") or 0) > 0:
        out.append(f"dropped={end.get('dropped')}")
    return sorted(set(out))


def survey_one(ik: CrankIK, path: Path) -> dict:
    r, run, info = load(path)
    doc = {
        "name": r.name,
        "machine": r.machine,
        "bytes": path.stat().st_size,
        "mtime": path.stat().st_mtime,
        "ticks": r.ticks,
        "secs": r.secs,
        "imu_samples": int(len(r.t_imu)),
        "imu_range_assumed": info["imu_range_assumed"],
        "faults": info["faults"],
        "label": r.label,
    }
    if len(r.t_imu) < 100 or not r.machine.startswith("real"):
        return doc
    dt = np.diff(r.t_imu)
    doc["imu_rate_hz"] = float(1.0 / np.median(dt))
    doc["imu_gap_max_ms"] = float(dt.max() * 1e3)
    doc["imu_gaps_over_limit"] = int((dt > MAX_GAP_S).sum())
    doc["temp_c"] = [float(r.temp.min()), float(r.temp.max())]
    try:
        m, ok = encoder_motion(ik, run)
    except (ValueError, IndexError):
        doc["motion"] = None
        return doc
    w = np.linalg.norm(m.filt(m.w), axis=1) * DPS
    valid = ok & (np.convolve(ok, np.ones(9), "same") == 9)
    doc["motion"] = {
        "valid_secs": float(valid.sum() * GRID),
        "moving_secs": float(((w > MOVING_DPS) & valid).sum() * GRID),
        "rate_dps_p50": float(np.percentile(w[valid], 50)) if valid.any() else None,
        "rate_dps_p99": float(np.percentile(w[valid], 99)) if valid.any() else None,
        "rate_dps_max": float(w[valid].max()) if valid.any() else None,
        "rest_windows": int(len(D.holds(m, REST_RATE, REST_MIN_S))),
    }
    return doc


# ---------------------------------------------------------------- one recording prepared for the comparison


@dataclass
class Prep:
    rec: Rec
    m: D.Motion  # the encoders' motion on the grid
    ok: (
        np.ndarray
    )  # grid: FK closed with every read in the smoothing window, and the IMU's samples no further apart than MAX_GAP_S
    rests: list  # [(start, end)] host s the encoders say the plate is still
    ms: D.Motion  # the cranks the host sent, same grid (the encoders' motion again when has_sent is False)
    ok_sent: np.ndarray
    has_sent: bool

    @property
    def t(self) -> np.ndarray:
        return self.m.t


def erode(ok: np.ndarray, width: int) -> np.ndarray:
    return np.convolve(ok.astype(float), np.ones(width), "same") >= width - 1e-9


def imu_ok(t_imu: np.ndarray, grid: np.ndarray, tau: float = 0.0) -> np.ndarray:
    """Whether the IMU's two samples around each grid time (+tau) are no further apart than the live comparison allows."""
    i = np.clip(np.searchsorted(t_imu, grid + tau), 1, len(t_imu) - 1)
    return (t_imu[i] - t_imu[i - 1]) <= MAX_GAP_S


def assemble(r: Rec, m: D.Motion, ok: np.ndarray, ms: D.Motion | None, ok_sent: np.ndarray | None) -> Prep:
    k = D._k(m.win, m.dt)
    ok = erode(ok, k + 4) & imu_ok(r.t_imu, m.t)
    ms, ok_sent = (m, ok) if ms is None or ok_sent is None else (ms, erode(ok_sent, k + 4))
    return Prep(r, m, ok, D.holds(m, REST_RATE, REST_MIN_S), ms, ok_sent, has_sent=ok_sent is not ok)


# ---------------------------------------------------------------- the compact form of a tape (what the measurement job reads)


def cmd_extract(args) -> None:
    """One compact file per tape: the encoders' pose on the grid (float32), the IMU's samples, and (--sent) the sent cranks' pose. A tape is read
    and released one at a time, so the measurement job reads tens of megabytes instead of the tapes."""
    ik = CrankIK(rig_of())
    out = Path(args.out)
    out.mkdir(parents=True, exist_ok=True)
    for tape_path in args.tapes:
        r, run, _ = load(Path(tape_path), digest=True)
        m, ok = encoder_motion(ik, run)
        arrays = {
            "t0": np.array(m.t[0]),
            "pose": m.pose.astype(np.float32),
            "ok": ok,
            "t_imu": r.t_imu,
            "w": r.w.astype(np.float32),
            "temp": r.temp.astype(np.float32),
        }
        if args.sent:
            ms, ok_s = sent_motion(ik, run, m.t)
            arrays |= {"pose_sent": ms.pose.astype(np.float32), "ok_sent": ok_s}
        meta = {k: getattr(r, k) for k in ("name", "nbytes", "sha256", "label", "machine", "secs", "ticks")}
        np.savez_compressed(out / f"{r.name}.npz", meta=np.array(json.dumps(meta)), **arrays)
        print("extracted", r.name, flush=True)


def load_compact(path: Path) -> Prep:
    z = np.load(path)
    meta = json.loads(str(z["meta"]))
    r = Rec(**meta, t_imu=z["t_imu"], w=z["w"].astype(float), temp=z["temp"].astype(float))
    pose = z["pose"].astype(float)
    t = float(z["t0"]) + np.arange(len(pose)) * GRID
    m = D.motion(t, pose)
    if "pose_sent" not in z:
        return assemble(r, m, z["ok"], None, None)
    return assemble(r, m, z["ok"], D.motion(t, z["pose_sent"].astype(float)), z["ok_sent"])


def sensor_rates(p: Prep, tau: float) -> np.ndarray:
    """The IMU's raw (sensor-axes) rates through the same filter as the encoders' motion, at the grid's times plus tau: (n, 3) rad/s."""
    return p.m.data(p.rec.t_imu, p.rec.w, tau)


# ---------------------------------------------------------------- the mount fit (on the fit recordings only)


def fit_mount(preps: list[Prep]) -> D.GyroFit:
    """host/cal/imudyn.py fit_gyro over the fit recordings as one: each recording's clock is offset by 1e4 s so the records never meet, and its
    motion is cut to where its FK closed and its IMU samples are continuous, a second inside the record's ends."""
    ms, ts, ws = [], [], []
    moving = [float((np.linalg.norm(p.m.w, axis=1) * DPS > MOVING_DPS).sum()) for p in preps]
    chosen = sorted(np.argsort(moving)[::-1][:FIT_RECORDINGS])
    for k, p in enumerate(preps):
        if k not in chosen:
            continue
        t_imu = p.rec.t_imu
        keep = np.flatnonzero(p.ok & (p.t > t_imu[0] + 1.0) & (p.t < t_imu[-1] - 1.0))
        if len(keep) < 400:
            continue
        a, b = keep[0], keep[-1] + 1
        off = 1e4 * k
        m = p.m
        ms.append(replace(m, t=m.t[a:b] + off, pose=m.pose[a:b], R=m.R[a:b], w=m.w[a:b], al=m.al[a:b], acc=m.acc[a:b]))
        ts.append(t_imu + off)
        ws.append(p.rec.w)
    t, w = np.concatenate(ts), np.concatenate(ws)
    A0 = IM.candidates(IM.plate_frame())[IM.FRAME]
    return D.fit_gyro(ms, t, w, A0)


# ---------------------------------------------------------------- the residual


@dataclass
class Resid:
    name: str
    t: np.ndarray
    rate: np.ndarray  # (n,) deg/s: |predicted rate|
    r: np.ndarray  # (n, 3) rad/s: the residual in the plate's frame (NaN where not armed or not valid)
    ok: np.ndarray  # armed and valid
    temp: np.ndarray


def rest_bias(p: Prep, seen: np.ndarray) -> np.ndarray:
    """(n, 3): per grid point the sensor-axes mean over the latest finished rest window (NaN before the first one is over): what the
    live comparison carries into a move (host/sense/motionwindow.py)."""
    out = np.full_like(seen, np.nan)
    t = p.t
    marks = []
    for a, b in p.rests:
        sel = (t >= a) & (t <= b) & p.ok
        if sel.sum() >= 20:
            marks.append((b, seen[sel].mean(axis=0)))
    for j, (b, v) in enumerate(marks):
        end = marks[j + 1][0] if j + 1 < len(marks) else t[-1] + 1
        out[(t > b) & (t <= end)] = v
    return out


def residual(p: Prep, fit: D.GyroFit, bias: str, reference: str = "encoder", lag: float | None = None) -> Resid:
    """bias: 'rest' the latest rest window's mean; 'fit' the fit's constant. reference: 'encoder' reads or 'sent' command, `lag` its tau."""
    m = p.m if reference == "encoder" else p.ms
    ok0 = p.ok if reference == "encoder" else (p.ok & p.ok_sent)
    tau = fit.tau if lag is None else lag
    seen = sensor_rates(p, tau)
    pred = fit.k * (m.filt(m.w) @ fit.A)
    b = rest_bias(p, seen) if bias == "rest" else np.broadcast_to(fit.b, seen.shape)
    r = ((seen - b - pred) / fit.k) @ fit.A.T
    ok = ok0 & imu_ok(p.rec.t_imu, p.t, tau) & np.isfinite(r).all(axis=1)
    r = np.where(ok[:, None], r, np.nan)
    return Resid(
        p.rec.name,
        p.t,
        np.linalg.norm(m.filt(m.w), axis=1) * DPS,
        r,
        ok,
        temps_at(p.rec, p.t + tau),
    )


def angle_window(res: Resid, width_s: float) -> tuple[np.ndarray, np.ndarray]:
    """(deg, valid): the residual rate's integral over the trailing window (the first-order rotation the gyro and the encoders disagree by)."""
    n = max(1, int(round(width_s / GRID)))
    x = np.where(res.ok[:, None], res.r, 0.0)
    c = np.vstack([np.zeros(3), np.cumsum(x, axis=0)]) * GRID
    bad = np.concatenate([[0], np.cumsum(~res.ok)])
    out = np.full(len(res.t), np.nan)
    valid = np.zeros(len(res.t), bool)
    idx = np.arange(n, len(res.t) + 1)
    valid[idx - 1] = (bad[idx] - bad[idx - n]) == 0
    out[idx - 1] = np.linalg.norm(c[idx] - c[idx - n], axis=1) * DPS
    out[~valid] = np.nan
    return out, valid


def band_index(rate: np.ndarray) -> np.ndarray:
    return np.clip(np.searchsorted(BANDS_DPS, rate, side="right") - 1, 0, len(BANDS_DPS) - 2)


def band_name(i: int) -> str:
    hi = BANDS_DPS[i + 1]
    return f"{BANDS_DPS[i]:g}-{hi:g}" if hi < 1e8 else f">{BANDS_DPS[i]:g}"


def pct(x: np.ndarray, qs=(50, 99)) -> dict:
    if len(x) == 0:
        return {"n": 0}
    out = {"n": int(len(x)), "max": float(np.max(x))}
    out |= {f"p{q}": float(np.percentile(x, q)) for q in qs}
    return out


def envelope(rs: list[Resid]) -> list[dict]:
    """|residual| (deg/s) per speed band, pooled over the recordings: N grid samples, p50, p99, max, and how many recordings contribute."""
    rows = []
    for i in range(len(BANDS_DPS) - 1):
        vals, recs = [], 0
        for res in rs:
            sel = res.ok & (band_index(res.rate) == i)
            if sel.any():
                recs += 1
                vals.append(np.linalg.norm(res.r[sel], axis=1) * DPS)
        v = np.concatenate(vals) if vals else np.zeros(0)
        rows.append({"band_dps": band_name(i), "recordings": recs, **pct(v)})
    return rows


def aff_p99(env_rows: list[dict]) -> tuple[float, float]:
    """(a, c): |r|_p99(rate) = a + c rate, least squares through the bands' p99 against their centre rate."""
    xs, ys = [], []
    for i, row in enumerate(env_rows):
        if row["n"] >= 200:
            hi = BANDS_DPS[i + 1] if BANDS_DPS[i + 1] < 1e8 else 60.0
            xs.append(0.5 * (BANDS_DPS[i] + hi))
            ys.append(row["p99"])
    c, a = np.polyfit(xs, ys, 1) if len(xs) >= 2 else (0.0, ys[0])
    return float(a), float(max(c, 0.0))


# ---------------------------------------------------------------- lag, bias, temperature


def lag_scan(p: Prep, ref: D.Motion, ok: np.ndarray, b0: np.ndarray, sel: np.ndarray) -> tuple[float, float] | None:
    """(lag s, peak correlation) between |gyro - bias| and |predicted rate| over the grid points `sel`: the mount-independent lag (host/cal/imudyn.py
    fit_gyro does the same); positive: the gyro is later than the encoders' clock."""
    G = sensor_rates(p, 0.0)
    x = np.linalg.norm(ref.filt(ref.w), axis=1)
    lags = np.arange(-LAG_SPAN_S, LAG_SPAN_S + 1e-9, 1e-3)
    idx = np.flatnonzero(sel & ok)
    if len(idx) < 100 or x[idx].std() < np.radians(0.5):
        return None
    xc = x[idx] - x[idx].mean()
    c = np.empty(len(lags))
    for i, lag in enumerate(lags):
        y = np.linalg.norm(np.column_stack([np.interp(p.t[idx] + lag, p.t, G[:, j]) for j in range(3)]) - b0, axis=1)
        yc = y - y.mean()
        c[i] = xc @ yc / math.sqrt((xc @ xc) * (yc @ yc) + 1e-300)
    i = int(np.argmax(c))
    v = parabola_vertex(-c, i)
    if v is None:
        return None
    return float(lags[i] + 1e-3 * v), float(c[i])


def lags_of(p: Prep, reference: str = "encoder", seg_s: float = 10.0) -> dict:
    ref, ok = (p.m, p.ok) if reference == "encoder" else (p.ms, p.ok & p.ok_sent)
    G = sensor_rates(p, 0.0)
    still = np.zeros(len(p.t), bool)
    for a, b in p.rests:
        still |= (p.t >= a) & (p.t <= b)
    b0 = np.median(G[still & ok], axis=0) if (still & ok).sum() > 100 else np.median(G[ok], axis=0)
    out = {"whole": None, "segments": []}
    w = lag_scan(p, ref, ok, b0, np.ones(len(p.t), bool))
    out["whole"] = None if w is None else {"lag_ms": w[0] * 1e3, "corr": w[1]}
    n = int(seg_s / GRID)
    for a in range(0, len(p.t) - n + 1, n):
        sel = np.zeros(len(p.t), bool)
        sel[a : a + n] = True
        s = lag_scan(p, ref, ok, b0, sel)
        if s is not None and s[1] > 0.5:
            out["segments"].append({"t0": float(p.t[a]), "lag_ms": s[0] * 1e3, "corr": s[1]})
    return out


def rest_biases(p: Prep) -> list[dict]:
    """Each rest window's gyro mean (sensor axes, deg/s) with the die's temperature."""
    G = sensor_rates(p, 0.0)
    rows = []
    for a, b in p.rests:
        sel = (p.t >= a) & (p.t <= b) & p.ok
        if sel.sum() >= 20:
            rows.append(
                {
                    "t": float((a + b) / 2),
                    "secs": float(b - a),
                    "n": int(sel.sum()),
                    "bias_dps": (G[sel].mean(axis=0) * DPS).tolist(),
                    "temp_c": float(temps_at(p.rec, p.t[sel]).mean()),
                }
            )
    return rows


# ---------------------------------------------------------------- what one slipped tooth does to the plate


def slip_move(ik: CrankIK, pose: np.ndarray, legs: tuple, signs: tuple, deg: float) -> dict:
    """The plate's step when the cranks of `legs` turn by deg*sign without the encoders (the belts' teeth skip downstream of the motor shaft):
    the rotation (body frame, rad), the pose change (mm, deg). ValueError when the platform cannot close there."""
    q = ik.solve(pose)
    dq = np.zeros(6)
    dq[list(legs)] = np.radians(deg) * np.asarray(signs, float)
    pose1 = ik.forward(q + dq, pose)
    R0, R1 = D.rotations(np.array([pose, pose1]))
    rv = Rotation.from_matrix(R0.T @ R1).as_rotvec()
    return {"rotvec": rv, "dpose": pose1 - pose, "rot_deg": float(np.linalg.norm(rv) * DPS)}


def kinematics_table(ik: CrankIK) -> dict:
    home = np.asarray(home_pose(), float)
    single = []
    for leg in range(6):
        for s in (1, -1):
            for name, deg in (("stage2", TOOTH_STAGE2_DEG), ("stage1", TOOTH_STAGE1_DEG)):
                try:
                    mv = slip_move(ik, home, (leg,), (s,), deg)
                except ValueError:
                    single.append({"leg": leg, "sign": s, "stage": name, "closes": False})
                    continue
                d = mv["dpose"]
                single.append(
                    {
                        "leg": leg,
                        "sign": s,
                        "stage": name,
                        "crank_deg": deg,
                        "rot_deg": mv["rot_deg"],
                        "tilt_deg": float(np.hypot(d[3], d[4])),
                        "yaw_deg": float(d[5]),
                        "dz_mm": float(d[2]),
                        "dxy_mm": float(np.hypot(d[0], d[1])),
                    }
                )
    triple = []
    for legs in ((0, 2, 4), (1, 3, 5)):
        for signs in (
            (1, 1, 1),
            (-1, -1, -1),
            (1, -1, 1),
            (-1, 1, -1),
            (1, 1, -1),
            (1, -1, -1),
            (-1, 1, 1),
            (-1, -1, 1),
        ):
            try:
                mv = slip_move(ik, home, legs, signs, TOOTH_STAGE2_DEG)
            except ValueError:
                triple.append({"legs": legs, "signs": signs, "closes": False})
                continue
            d = mv["dpose"]
            triple.append(
                {
                    "legs": list(legs),
                    "signs": list(signs),
                    "closes": True,
                    "rot_deg": mv["rot_deg"],
                    "tilt_deg": float(np.hypot(d[3], d[4])),
                    "yaw_deg": float(d[5]),
                    "dz_mm": float(d[2]),
                    "dxy_mm": float(np.hypot(d[0], d[1])),
                }
            )
    return {"home_pose": home.tolist(), "single": single, "three_alternating": triple}


def slip_profile(rv: np.ndarray, dur: float, t: np.ndarray) -> np.ndarray:
    """The plate's rate (rad/s, body frame) over `t` s after the slip begins: the rotation `rv` made in `dur` s on a minimum-jerk path (a smooth,
    one-piece step; the real shape is not measured)."""
    x = np.clip(t / dur, 0.0, 1.0)
    shape = np.where((t > 0) & (t < dur), 30 * x**2 * (1 - x) ** 2 / dur, 0.0)
    return shape[:, None] * rv[None, :]


def dlpf_sos():
    return butter(2, DLPF_HZ, fs=1000.0, output="sos")


def pulse_on_grid(m: D.Motion, rv: np.ndarray, dur: float, i0: int, n: int) -> np.ndarray:
    """(n, 3) rad/s: the slip beginning at grid index i0, through the sensor's filter (causal, 2nd order at DLPF_HZ) and the comparison's own
    smoothing, on grid indices i0 .. i0+n-1."""
    from scipy.signal import sosfilt

    span = n * GRID + 0.1
    tf = np.arange(0.0, span, 1e-3)
    y = sosfilt(dlpf_sos(), slip_profile(rv, dur, tf), axis=0)
    tg = np.arange(n) * GRID
    g = np.column_stack([np.interp(tg, tf, y[:, j]) for j in range(3)])
    pad = 8
    big = np.vstack([np.zeros((pad, 3)), g, np.zeros((pad, 3))])
    return m.filt(big)[pad:-pad]


# ---------------------------------------------------------------- detectors on the residual


@dataclass(frozen=True)
class Rule:
    kind: str  # 'rate' or 'angle'
    thr: float  # rate: deg/s (constant), or k when affine=True; angle: deg
    n: int = 1  # rate: consecutive grid samples (5 ms each)
    window_s: float = 0.0  # angle: trailing window
    affine: tuple | None = None  # rate: (a, c) deg/s, deg/s per deg/s: threshold = thr * (a + c * predicted rate)

    @property
    def label(self) -> str:
        if self.kind == "rate":
            base = f"k={self.thr:g}x(a+c*rate)" if self.affine else f"{self.thr:g}dps"
            return f"rate {base} N={self.n}"
        return f"angle {self.thr:g}deg W={self.window_s:g}s"


def alarm_series(rule: Rule, r: np.ndarray, rate: np.ndarray) -> np.ndarray:
    """Whether the rule is alarming at each row of the residual `r` (rad/s, rows consecutive on the grid, all valid)."""
    if rule.kind == "rate":
        thr = rule.thr * (rule.affine[0] + rule.affine[1] * rate) if rule.affine else rule.thr
        above = np.linalg.norm(r, axis=1) * DPS > thr
        if rule.n == 1:
            return above
        run = np.convolve(above.astype(int), np.ones(rule.n, int), "full")[: len(above)]
        return run >= rule.n
    n = int(round(rule.window_s / GRID))
    c = np.vstack([np.zeros(3), np.cumsum(r, axis=0)]) * GRID
    eps = np.zeros(len(r))
    eps[n - 1 :] = np.linalg.norm(c[n:] - c[:-n], axis=1) * DPS if len(r) >= n else 0
    return eps > rule.thr


def episodes(alarm: np.ndarray, gap: int) -> int:
    """Alarm episodes in a series: runs of alarming samples closer than `gap` samples count as one."""
    idx = np.flatnonzero(alarm)
    return 0 if len(idx) == 0 else int(1 + (np.diff(idx) > gap).sum())


def rule_grid(aff: tuple[float, float]) -> list[Rule]:
    out = [Rule("rate", th, n) for th in (2, 3, 5, 8, 10, 15, 20, 30) for n in (1, 3)]
    out += [Rule("rate", k, n, affine=aff) for k in (1.5, 2.0, 3.0, 4.0) for n in (1, 3)]
    out += [Rule("angle", th, window_s=w) for w in WINDOWS_S for th in (0.1, 0.2, 0.3, 0.5, 0.75, 1.0)]
    return out


def false_alarms(rule: Rule, rs: list[Resid]) -> dict:
    """The rule on nominal recordings: alarm episodes, and the hours they came from (armed time, and armed time with the plate moving)."""
    ep, armed, moving = 0, 0.0, 0.0
    per = []
    for res in rs:
        # a run of valid, armed grid points is a stretch the detector watches; a stretch ends where the residual is unavailable
        ok = res.ok
        edges = np.flatnonzero(np.diff(np.concatenate([[0], ok.astype(int), [0]])))
        n_rec = 0
        for a, b in zip(edges[::2], edges[1::2], strict=True):
            if b - a < 3:
                continue
            seg_r, seg_rate = res.r[a:b], res.rate[a:b]
            n_rec += episodes(alarm_series(rule, seg_r, seg_rate), int(0.5 / GRID))
            armed += (b - a) * GRID
            moving += float((seg_rate > MOVING_DPS).sum()) * GRID
        ep += n_rec
        per.append(n_rec)
    return {"episodes": ep, "armed_h": armed / 3600, "moving_h": moving / 3600, "per_recording": per}


def poisson_upper(k: int, hours: float, conf: float = 0.95) -> float | None:
    """The one-sided upper bound on a rate (per hour) after k events in `hours`."""
    from scipy.stats import chi2

    return None if hours <= 0 else float(chi2.ppf(conf, 2 * (k + 1)) / 2 / hours)


def wilson_upper(k: int, n: int, conf: float = 0.95) -> float | None:
    from scipy.stats import beta

    return None if n == 0 else (1.0 if k == n else float(beta.ppf(conf, k + 1, n - k)))


def pick_threshold(rule_of, values, fit_rs: list[Resid], margin: float = 1.25) -> float:
    """The smallest of `values` whose rule raises no alarm episode on the fit recordings, times `margin`."""
    for v in values:
        if false_alarms(rule_of(v), fit_rs)["episodes"] == 0:
            return float(v) * margin
    return float(values[-1]) * margin


# ---------------------------------------------------------------- injected slips


def draw_onsets(
    res: Resid, rng: np.random.Generator, count: int, pre: int, post: int, min_rate: float = 0.0
) -> np.ndarray:
    """Grid indices at which a slip may begin: the residual is valid from `pre` samples before to `post` after, and the plate's rate is at least `min_rate`."""
    good = res.ok.astype(int)
    c = np.concatenate([[0], np.cumsum(good)])
    n = len(good)
    i = np.arange(pre, n - post)
    full = (c[i + post] - c[i - pre]) == pre + post
    cand = i[full & (res.rate[i] >= min_rate)]
    if len(cand) == 0:
        return cand
    return np.sort(rng.choice(cand, size=min(count, len(cand)), replace=False))


def stratum(rate: float) -> str:
    return "rest" if rate < MOVING_DPS else ("slow" if rate < 10.0 else "fast")


def inject_trials(
    ik, p: Prep, res: Resid, rules: list[Rule], rng, durations, count, legs_pool, deg, signs_of=None
) -> list[dict]:
    """Each trial: one slip begun at a random valid grid point of a held-out recording, added to that recording's own residual; per rule the first
    alarm at or after the onset within 0.5 s of the slip's end, or none. A trial whose nominal residual already alarms there is not a detection."""
    longest = max(durations)
    pre = int(max(WINDOWS_S) / GRID) + 8
    post = int((longest + 0.6) / GRID)
    on = draw_onsets(res, rng, count, pre, post)
    out = []
    for i0 in on:
        pose = p.m.pose[i0]
        legs = legs_pool[rng.integers(len(legs_pool))]
        signs = signs_of(legs, rng) if signs_of else tuple(int(s) for s in rng.choice([-1, 1], len(legs)))
        try:
            mv = slip_move(ik, pose, legs, signs, deg)
        except ValueError:
            continue
        for dur in durations:
            n = int((dur + 0.6) / GRID)
            a, b = i0 - pre, i0 + n
            r0, rate = res.r[a:b], res.rate[a:b]
            pulse = np.zeros_like(r0)
            pulse[pre:] = pulse_on_grid(p.m, mv["rotvec"], dur, i0, n)
            r1 = r0 + pulse
            row = {
                "rec": res.name,
                "t": float(res.t[i0]),
                "legs": list(legs),
                "signs": list(signs),
                "dur": dur,
                "rot_deg": mv["rot_deg"],
                "yaw_deg": float(mv["dpose"][5]),
                "tilt_deg": float(np.hypot(mv["dpose"][3], mv["dpose"][4])),
                "stratum": stratum(float(res.rate[i0])),
                "first": {},
            }
            for rule in rules:
                nom = alarm_series(rule, r0, rate)[pre - int(0.2 / GRID) :]
                if nom.any():
                    row["first"][rule.label] = "nominal"
                    continue
                al = np.flatnonzero(alarm_series(rule, r1, rate)[pre:])
                row["first"][rule.label] = None if len(al) == 0 else float(al[0] * GRID)
            out.append(row)
    return out


def trial_row(rule: Rule, dur: float, st: str, sel: list[dict], causal_s: float) -> dict:
    lat = np.array([t["first"][rule.label] for t in sel if t["first"][rule.label] is not None]) + causal_s
    miss = len(sel) - len(lat)
    has = len(lat) > 0
    return {
        "rule": rule.label,
        "slip_s": dur,
        "stratum": st,
        "trials": len(sel),
        "missed": miss,
        "miss_rate": miss / len(sel),
        "miss_upper95": wilson_upper(miss, len(sel)),
        "latency_ms_p50": float(np.percentile(lat, 50) * 1e3) if has else None,
        "latency_ms_p95": float(np.percentile(lat, 95) * 1e3) if has else None,
        "latency_ms_max": float(lat.max() * 1e3) if has else None,
    }


def summarise_trials(trials: list[dict], rules: list[Rule], causal_s: float) -> list[dict]:
    """Per rule and slip duration and background stratum: trials, misses (with a one-sided 95 % bound) and the detection latency, with the half
    smoothing window added (the comparison's smoother looks 20 ms ahead; a causal one would be that late). A trial whose nominal residual
    already alarmed there is left out."""
    rows = []
    for rule in rules:
        for dur in sorted({t["dur"] for t in trials}):
            for st in ("all", "rest", "slow", "fast"):
                sel = [t for t in trials if t["dur"] == dur and (st == "all" or t["stratum"] == st)]
                sel = [t for t in sel if t["first"][rule.label] != "nominal"]
                if sel:
                    rows.append(trial_row(rule, dur, st, sel, causal_s))
    return rows


# ---------------------------------------------------------------- stale and missing IMU telemetry


def run_lengths(same: np.ndarray) -> np.ndarray:
    """Lengths of the runs of True in `same`."""
    edges = np.flatnonzero(np.diff(np.concatenate([[0], same.astype(int), [0]])))
    return edges[1::2] - edges[::2]


def identical_runs(r: Rec) -> np.ndarray:
    """Lengths (samples) of the runs of consecutive IMU samples whose three gyro counts are all equal to the sample before, +1 for the first of each."""
    return run_lengths(np.all(r.w[1:] == r.w[:-1], axis=1)) + 1


def telemetry_trials(
    p: Prep, res: Resid, fit: D.GyroFit, rules: list[Rule], rng, count: int, stuck_m: int
) -> list[dict]:
    """A gap (samples absent, the grid's linear interpolation bridging it) or a freeze (the last value held, samples still arriving) of 20 ms .. 2 s
    begun while the plate moves at 5 deg/s or more. `naive`: the rules on the bridged or held signal. The guard: a gap over MAX_GAP_S, or `stuck_m`
    identical samples, makes the comparison blind at once and for the window after; it never alarms while blind."""
    gaps = (0.02, 0.05, 0.1, 0.5, 2.0)
    pre = int(max(WINDOWS_S) / GRID) + 8
    post = int((max(gaps) + 1.0) / GRID)
    on = draw_onsets(res, rng, count, pre, post, min_rate=5.0)
    t_imu, w = p.rec.t_imu, p.rec.w
    out = []
    for i0 in on:
        t0 = res.t[i0] + fit.tau
        j0 = int(np.searchsorted(t_imu, t0))
        for g in gaps:
            gone = (t_imu >= t0) & (t_imu < t0 + g)
            for mode in ("gap", "freeze"):
                n = int((g + 0.6) / GRID)
                a, b = i0 - pre, i0 + n
                tg = res.t[a:b] + fit.tau
                orig = np.column_stack([np.interp(tg, t_imu, w[:, j]) for j in range(3)])
                if mode == "gap":
                    mod = np.column_stack([np.interp(tg, t_imu[~gone], w[~gone, j]) for j in range(3)])
                else:
                    w2 = w.copy()
                    w2[gone] = w[max(j0 - 1, 0)]
                    mod = np.column_stack([np.interp(tg, t_imu, w2[:, j]) for j in range(3)])
                d = p.m.filt(mod - orig)
                r1 = res.r[a:b] + (d / fit.k) @ fit.A.T
                row = {"rec": res.name, "gap_s": g, "mode": mode, "naive": {}, "guarded_before_blind": {}}
                blind_at = MAX_GAP_S if mode == "gap" else stuck_m * GRID
                row["blind_after_ms"] = blind_at * 1e3 if (mode == "freeze" or g > MAX_GAP_S) else None
                for rule in rules:
                    if alarm_series(rule, res.r[a:b], res.rate[a:b])[pre - int(0.2 / GRID) :].any():
                        row["naive"][rule.label] = "nominal"
                        continue
                    al = alarm_series(rule, r1, res.rate[a:b])[pre:]
                    row["naive"][rule.label] = bool(al.any())
                    cut = int((blind_at) / GRID) if row["blind_after_ms"] is not None else 0
                    row["guarded_before_blind"][rule.label] = bool(al[: max(cut, 0)].any()) if cut else bool(al.any())
                out.append(row)
    return out


def summarise_telemetry(tr: list[dict], rules: list[Rule]) -> list[dict]:
    rows = []
    for mode in ("gap", "freeze"):
        for g in sorted({t["gap_s"] for t in tr}):
            sel = [t for t in tr if t["mode"] == mode and t["gap_s"] == g]
            for rule in rules:
                s = [t for t in sel if t["naive"][rule.label] != "nominal"]
                if not s:
                    continue
                trips = sum(bool(t["naive"][rule.label]) for t in s)
                before = sum(bool(t["guarded_before_blind"][rule.label]) for t in s)
                rows.append(
                    {
                        "mode": mode,
                        "gap_s": g,
                        "rule": rule.label,
                        "trials": len(s),
                        "naive_false_trips": trips,
                        "naive_false_trip_rate": trips / len(s),
                        "blind_after_ms": sel[0]["blind_after_ms"],
                        "alarms_before_blind": before,
                    }
                )
    return rows


# ---------------------------------------------------------------- the whole measurement


KNOWN_DISCREPANCY = (
    "imufast-261220-064840-71877",
)  # the 35 % recording of job 38749 (#1617: a real discrepancy, not a healthy baseline)


BENIGN = (
    "ended=limit",
    "ended=yielded",
    "write_stall",
    "process_stall",
    "thread_stall",
)  # a script's own end and the host's stalls are not machine faults


def blocking(row: dict) -> list[str]:
    return [f for f in row.get("faults", []) if f not in BENIGN]


def eligible(row: dict) -> bool:
    mo = row.get("motion") or {}
    return (
        str(row.get("machine", "")).startswith("real")
        and row.get("imu_samples", 0) > 2000
        and not row.get("imu_range_assumed")
        and not blocking(row)
        and mo.get("valid_secs", 0) > 20
        and mo.get("moving_secs", 0) >= 2.0
        and not row["name"].startswith(KNOWN_DISCREPANCY)
    )


def split(rows: list[dict]) -> tuple[list[dict], list[dict]]:
    """Fit and held-out recordings: eligible ones in file-time order, alternately (the split is by recording, never by sample)."""
    rows = sorted(rows, key=lambda r: (r["mtime"], r["name"]))
    return rows[0::2], rows[1::2]


def jsonable(x):
    if isinstance(x, dict):
        return {str(k): jsonable(v) for k, v in x.items()}
    if isinstance(x, (list, tuple)):
        return [jsonable(v) for v in x]
    if isinstance(x, np.ndarray):
        return x.tolist()
    if isinstance(x, (np.floating, np.integer)):
        return x.item()
    return x


def fit_doc(f: D.GyroFit) -> dict:
    return {
        "tau_ms": f.tau * 1e3,
        "k": f.k.tolist(),
        "bias_dps": (f.b * DPS).tolist(),
        "rms_dps": f.rms * DPS,
        "corr": f.corr,
        "n": f.n,
        "sd": {k: (np.asarray(v) * (1e3 if k == "tau" else 1.0)).tolist() for k, v in f.sd.items()},
        "mount_vs_cad_deg": float(
            np.degrees(Rotation.from_matrix(f.A @ IM.candidates(IM.plate_frame())[IM.FRAME].T).magnitude())
        ),
        "gains_held": f.gains_held,
    }


def style():
    from bench.plot_style import apply_common_style, create_figure, style_axes  # lazy: matplotlib (the figures only)

    apply_common_style()
    return create_figure, style_axes


def save(fig, ax, xlabel: str, ylabel: str, path: Path, legend: bool = True, loc: str = "best", ncol: int = 1) -> None:
    _, style_axes = style()
    ax.set_xlabel(xlabel)
    ax.set_ylabel(ylabel)
    style_axes(ax)
    if legend and ax.get_legend_handles_labels()[0]:
        ax.legend(frameon=False, fontsize="small", loc=loc, ncol=ncol)
    fig.savefig(path)


def figures(out: Path, doc: dict, aux: dict) -> list[str]:
    import matplotlib.pyplot as plt

    create_figure, _ = style()
    made = []

    fig, ax, _ = create_figure()
    lags = [s["lag_ms"] for r in doc["lag"]["per_recording"] for s in r["encoder"]["segments"]]
    ax.hist(lags, bins=30, color="tab:blue", edgecolor="white", linewidth=0.6)
    save(fig, ax, "Gyro lag behind encoders (ms)", "Segments", out / "lag_hist.png", legend=False)
    made.append("lag_hist.png")

    fig, ax, _ = create_figure()
    for j, (name, col) in enumerate(zip("xyz", ("tab:blue", "tab:orange", "tab:green"), strict=True)):
        xs = [w["temp_c"] for r in doc["bias"]["per_recording"] for w in r["rests"]]
        ys = [w["bias_dps"][j] for r in doc["bias"]["per_recording"] for w in r["rests"]]
        ax.scatter(xs, ys, s=14, color=col, edgecolor="white", linewidth=0.4, label=f"sensor ${name}$")
    save(
        fig,
        ax,
        "Die temperature ($^{\\circ}$C)",
        "Gyro bias at rest (deg/s)",
        out / "bias_temp.png",
        loc="center",
        ncol=3,
    )
    made.append("bias_temp.png")

    fig, ax, _ = create_figure()
    env = doc["envelope"]["fit_bias_mode"]["encoder"]
    xs = [0.5 * (BANDS_DPS[i] + (BANDS_DPS[i + 1] if BANDS_DPS[i + 1] < 1e8 else 60.0)) for i in range(len(env))]
    for key, mk in (("p50", "o"), ("p99", "s"), ("max", "^")):
        ax.plot(xs, [e.get(key, np.nan) for e in env], marker=mk, label=key)
    rec = doc["recommendation"]
    if rec.get("rate_thr_dps"):
        ax.axhline(rec["rate_thr_dps"], linestyle=":", color="0.4", linewidth=0.8, label="rate rule")
    ax.set_yscale("log")
    save(fig, ax, "Predicted plate rate (deg/s)", "Held-out residual $|r|$ (deg/s)", out / "envelope.png")
    made.append("envelope.png")

    fig, ax, _ = create_figure()
    for rule, mk in aux["detect_curves"].items():
        ax.plot(mk["dur"], mk["miss"], marker="o", label=rule)
    ax.set_xscale("log")
    save(fig, ax, "Slip duration (s)", "Missed fraction", out / "miss_vs_duration.png", loc="center left")
    made.append("miss_vs_duration.png")

    ex = aux.get("example")
    if ex is not None:
        fig, ax, _ = create_figure()
        ax.plot(ex["t"], ex["nominal"], label="nominal $|r|$")
        ax.plot(ex["t"], ex["injected"], label="with slip")
        ax.axhline(ex["thr"], linestyle=":", color="0.4", linewidth=0.8, label="rate threshold")
        save(fig, ax, "Time from slip onset (s)", "$|r|$ (deg/s)", out / "slip_example.png")
        made.append("slip_example.png")
    plt.close("all")
    return made


@dataclass
class Ctx:
    ik: CrankIK
    rng: np.random.Generator
    fit_p: list[Prep]
    held_p: list[Prep]
    anomaly_p: list[Prep]
    fit: D.GyroFit
    held_fit: list[Resid]  # held-out recordings, the fit's constant bias
    held_rest: list[Resid]  # held-out recordings, the latest rest window's bias
    fit_fit: list[Resid]
    fit_rest: list[Resid]

    @property
    def all_p(self) -> list[Prep]:
        return self.fit_p + self.held_p


def build_ctx(compact: Path, survey: Path) -> Ctx:
    rows = [r for r in json.loads(survey.read_text()) if eligible(r)]
    fit_rows, held_rows = split(rows)
    print(f"{len(rows)} eligible: {len(fit_rows)} fit, {len(held_rows)} held-out", flush=True)
    ik = CrankIK(rig_of())
    fit_p = [load_compact(compact / f"{r['name']}.npz") for r in fit_rows]
    held_p = [load_compact(compact / f"{r['name']}.npz") for r in held_rows]
    anomaly_p = [load_compact(f) for f in sorted(compact.glob("imufast-*.npz"))]
    fit = fit_mount(fit_p)
    print("fit:", fit_doc(fit), flush=True)
    return Ctx(
        ik,
        np.random.default_rng(SEED),
        fit_p,
        held_p,
        anomaly_p,
        fit,
        [residual(p, fit, "fit") for p in held_p],
        [residual(p, fit, "rest") for p in held_p],
        [residual(p, fit, "fit") for p in fit_p],
        [residual(p, fit, "rest") for p in fit_p],
    )


def section_recordings(c: Ctx) -> list[dict]:
    out = []
    for p in c.all_p + c.anomaly_p:
        which = "fit" if p in c.fit_p else ("held-out" if p in c.held_p else "anomaly (excluded from nominal)")
        out.append(
            {
                "name": p.rec.name,
                "set": which,
                "bytes": p.rec.nbytes,
                "sha256": p.rec.sha256,
                "secs": p.rec.secs,
                "imu_samples": int(len(p.rec.t_imu)),
                "temp_c": [float(p.rec.temp.min()), float(p.rec.temp.max())],
                "rest_windows": len(p.rests),
                "label": p.rec.label,
            }
        )
    return out


def lag_summary(vals: np.ndarray) -> dict | None:
    if len(vals) == 0:
        return None
    return {
        "n": int(len(vals)),
        "median_ms": float(np.median(vals)),
        "sd_ms": float(vals.std()),
        "iqr_ms": np.percentile(vals, [25, 75]).tolist(),
    }


def section_lag(c: Ctx) -> dict:
    per = [
        {
            "name": p.rec.name,
            "set": "fit" if p in c.fit_p else "held-out",
            "encoder": lags_of(p, "encoder"),
            "sent": lags_of(p, "sent") if p.has_sent else {"whole": None, "segments": []},
        }
        for p in c.all_p
    ]
    seg = {k: np.array([s["lag_ms"] for r in per for s in r[k]["segments"]]) for k in ("encoder", "sent")}
    whole = np.array([r["encoder"]["whole"]["lag_ms"] for r in per if r["encoder"]["whole"]])
    return {
        "per_recording": per,
        "segments_encoder": lag_summary(seg["encoder"]),
        "segments_sent": lag_summary(seg["sent"]),
        "whole_recording_encoder": lag_summary(whole),
        "fit_tau_ms": c.fit.tau * 1e3,
        "note": "positive: the gyro (its ESP stamp mapped by the least arrival delay) is later than the reference",
    }


def section_bias(c: Ctx) -> dict:
    rows = [{"name": p.rec.name, "rests": rest_biases(p)} for p in c.all_p]
    flat = [w for b in rows for w in b["rests"]]
    out: dict = {"per_recording": rows, "windows": len(flat)}
    if len(flat) > 3:
        temp = np.array([w["temp_c"] for w in flat])
        bias = np.array([w["bias_dps"] for w in flat])
        out["temp_range_c"] = [float(temp.min()), float(temp.max())]
        out["slope_dps_per_c"] = [
            float(np.polyfit(temp, bias[:, j], 1)[0]) if np.ptp(temp) > 0.5 else None for j in range(3)
        ]
        out["sd_across_windows_dps"] = bias.std(axis=0).tolist()
        fit_b = c.fit.b * DPS
        out["abs_rest_minus_fit_bias_dps"] = {
            "p50": float(np.median(np.abs(bias - fit_b))),
            "max": float(np.max(np.abs(bias - fit_b))),
        }
    dev, first_last = [], []
    for b in rows:
        if len(b["rests"]) < 2:
            continue
        arr = np.array([w["bias_dps"] for w in b["rests"]])
        dev.append(arr - arr.mean(axis=0))
        first_last.append(
            {
                "name": b["name"],
                "d_bias_dps": (arr[-1] - arr[0]).tolist(),
                "d_temp_c": b["rests"][-1]["temp_c"] - b["rests"][0]["temp_c"],
                "span_s": b["rests"][-1]["t"] - b["rests"][0]["t"],
            }
        )
    if dev:
        out["within_recording_sd_dps"] = np.vstack(dev).std(axis=0).tolist()
        out["within_recording_windows"] = int(len(np.vstack(dev)))
    out["first_vs_last_rest"] = first_last
    return out


def angle_envelope(rs: list[Resid]) -> dict:
    out = {}
    for w in WINDOWS_S:
        wins = [angle_window(res, w) for res in rs]
        rows = []
        for i in range(len(BANDS_DPS) - 1):
            v = np.concatenate([a[ok & (band_index(res.rate) == i)] for (a, ok), res in zip(wins, rs, strict=True)])
            rows.append({"band_dps": band_name(i), **pct(v)})
        out[f"W={w}s"] = {"per_band": rows, "all": pct(np.concatenate([a[ok] for a, ok in wins]))}
    return out


def rate_proportional(c: Ctx) -> dict | None:
    def stack(ps: list[Prep], rs: list[Resid]) -> tuple[np.ndarray, np.ndarray]:
        x = np.vstack([p.m.filt(p.m.w)[res.ok] for p, res in zip(ps, rs, strict=True)])
        return x, np.vstack([res.r[res.ok] for res in rs])

    xf, ef = stack(c.fit_p, c.fit_fit)
    xh, eh = stack(c.held_p, c.held_fit)
    if len(xf) < 100:
        return None
    mx, *_ = np.linalg.lstsq(xf, ef, rcond=None)

    def rms(e: np.ndarray) -> float:
        return float(np.sqrt((e**2).sum(1).mean()) * DPS)

    return {"matrix": mx.T.tolist(), "held_rms_dps_before": rms(eh), "held_rms_dps_after": rms(eh - xh @ mx)}


def section_envelope(c: Ctx, sent_lag: float) -> dict:
    held_sent = [residual(p, c.fit, "fit", "sent", sent_lag) for p in c.held_p]
    per_rec = [{"name": r.name, **pct(np.linalg.norm(r.r[r.ok], axis=1) * DPS)} for r in c.held_fit if r.ok.any()]
    return {
        "bands_dps": [band_name(i) for i in range(len(BANDS_DPS) - 1)],
        "fit_bias_mode": {"encoder": envelope(c.held_fit), "sent": envelope(held_sent)},
        "rest_bias_mode": {"encoder": envelope([r for r in c.held_rest if r.ok.any()])},
        "fit_set_fit_bias": envelope(c.fit_fit),
        "per_recording_fit_bias": per_rec,
        "angle_residual_deg_fit_bias": angle_envelope(c.held_fit),
        "angle_residual_deg_rest_bias": angle_envelope([r for r in c.held_rest if r.ok.any()]),
        "rate_proportional": rate_proportional(c),
    }


def fpr_rows(rules: list[Rule], c: Ctx) -> list[dict]:
    modes = {"fit_bias": c.held_fit, "rest_bias": [r for r in c.held_rest if r.ok.any()]}
    out = []
    for rule in rules:
        for mode, rs in modes.items():
            fa = false_alarms(rule, rs)
            out.append(
                {
                    "rule": rule.label,
                    "bias": mode,
                    "recordings": len(rs),
                    "episodes": fa["episodes"],
                    "armed_h": fa["armed_h"],
                    "moving_h": fa["moving_h"],
                    "upper95_per_h_moving": poisson_upper(fa["episodes"], fa["moving_h"]),
                    "upper95_per_h_armed": poisson_upper(fa["episodes"], fa["armed_h"]),
                }
            )
    return out


def choose_rules(c: Ctx, aff: tuple[float, float]) -> tuple[list[Rule], dict]:
    fit_both = [r for r in c.fit_fit + c.fit_rest if r.ok.any()]
    thr_rate = pick_threshold(lambda v: Rule("rate", v, 3), (1, 2, 3, 5, 8, 10, 15, 20, 30, 50), fit_both)
    thr_ang = pick_threshold(lambda v: Rule("angle", v, window_s=0.5), (0.1, 0.2, 0.3, 0.5, 0.75, 1.0, 1.5), fit_both)
    rules = [Rule("rate", thr_rate, 3), Rule("angle", thr_ang, window_s=0.5)]
    note = {
        "rate_thr_dps": thr_rate,
        "rate_n_samples": 3,
        "angle_thr_deg": thr_ang,
        "angle_window_s": 0.5,
        "selection": "smallest threshold with zero alarm episodes on the fit recordings (both bias modes), times 1.25",
        "affine_p99_fit_set": {"a_dps": aff[0], "c": aff[1]},
    }
    return rules, note


def signs_all_equal(legs: tuple, g: np.random.Generator) -> tuple:
    return (1,) * len(legs) if g.random() < 0.5 else (-1,) * len(legs)


def section_slips(c: Ctx, rules: list[Rule]) -> tuple[dict, list[dict]]:
    single, triple = [(i,) for i in range(6)], [(0, 2, 4), (1, 3, 5)]
    t2, t1, t3 = [], [], []
    for p, res in zip(c.held_p, c.held_fit, strict=True):
        t2 += inject_trials(c.ik, p, res, rules, c.rng, SLIP_S, TRIALS, single, TOOTH_STAGE2_DEG)
        t1 += inject_trials(c.ik, p, res, rules, c.rng, SLIP_S, TRIALS // 2, single, TOOTH_STAGE1_DEG)
        t3 += inject_trials(
            c.ik, p, res, rules, c.rng, SLIP_S, TRIALS // 2, triple, TOOTH_STAGE2_DEG, signs_of=signs_all_equal
        )
    causal = 0.5 * c.held_p[0].m.win
    first = SLIP_S[0]

    def spread(trials: list[dict], key: str, absolute: bool = False) -> dict:
        v = np.array([t[key] for t in trials if t["dur"] == first])
        return pct(np.abs(v) if absolute else v, (5, 50, 95))

    doc = {
        "assumed_duration_s": list(SLIP_S),
        "headline_duration_s": SLIP_MAIN_S,
        "sensor_filter": f"2nd-order Butterworth at {DLPF_HZ:g} Hz applied to the slip's rate",
        "causal_allowance_ms": causal * 1e3,
        "stage2_one_tooth_single_leg": summarise_trials(t2, rules, causal),
        "stage1_one_tooth_single_leg": summarise_trials(t1, rules, causal),
        "stage2_three_legs_same_sign": summarise_trials(t3, rules, causal),
        "rotation_deg_stage2_single": spread(t2, "rot_deg"),
        "rotation_deg_stage1_single": spread(t1, "rot_deg"),
        "triple_yaw_deg_abs": spread(t3, "yaw_deg", True),
        "triple_tilt_deg": spread(t3, "tilt_deg"),
        "kinematics_at_home": kinematics_table(c.ik),
    }
    return doc, t2


def section_telemetry(c: Ctx, rules: list[Rule]) -> dict:
    runs = np.concatenate([identical_runs(p.rec) for p in c.all_p])
    stuck_m = int(runs.max()) + 1
    tele = []
    for p, res in zip(c.held_p, c.held_fit, strict=True):
        tele += telemetry_trials(p, res, c.fit, rules, c.rng, 10, stuck_m)
    dts = [np.diff(p.rec.t_imu) for p in c.all_p]
    gaps = np.concatenate(dts)
    return {
        "identical_triplet_run_hist": {int(k): int((runs == k).sum()) for k in np.unique(runs)},
        "freeze_guard_samples": stuck_m,
        "real_sample_gaps": {
            "samples": int(len(gaps)),
            "over_25ms": int((gaps > MAX_GAP_S).sum()),
            "max_ms": float(gaps.max() * 1e3),
            "p99_ms": float(np.percentile(gaps, 99) * 1e3),
            "recordings_over_25ms": [p.rec.name for p, d in zip(c.all_p, dts, strict=True) if d.max() > MAX_GAP_S],
        },
        "injected": summarise_telemetry(tele, rules),
        "guard": f"blind when the sample gap exceeds {MAX_GAP_S * 1e3:g} ms or {stuck_m} consecutive samples are bit-identical on all three axes; never alarms while blind",
    }


def section_anomaly(c: Ctx, rules: list[Rule]) -> list[dict]:
    out = []
    for p in c.anomaly_p:
        res = residual(p, c.fit, "fit")
        a5, v5 = angle_window(res, 0.5)
        out.append(
            {
                "name": p.rec.name,
                "rate_resid_dps": pct(np.linalg.norm(res.r[res.ok], axis=1) * DPS),
                "angle_resid_0p5s_deg": pct(a5[v5]),
                "moving_dps_max": float(res.rate[res.ok].max()),
                "alarm_episodes": {r.label: false_alarms(r, [res])["episodes"] for r in rules},
                "imu_gaps_over_25ms": int((np.diff(p.rec.t_imu) > MAX_GAP_S).sum()),
            }
        )
    return out


def example_of(c: Ctx, trials: list[dict], thr: float) -> dict | None:
    first = [t for t in trials if t["dur"] == SLIP_MAIN_S]
    if not first:
        return None
    tr = first[0]
    k = next(i for i, p in enumerate(c.held_p) if p.rec.name == tr["rec"])
    p, res = c.held_p[k], c.held_fit[k]
    i0, n, pre = int(np.searchsorted(res.t, tr["t"])), int(0.6 / GRID), int(0.2 / GRID)
    mv = slip_move(c.ik, p.m.pose[i0], tuple(tr["legs"]), tuple(tr["signs"]), TOOTH_STAGE2_DEG)
    base = res.r[i0 - pre : i0 + n].copy()
    inj = base.copy()
    inj[pre:] += pulse_on_grid(p.m, mv["rotvec"], SLIP_MAIN_S, i0, n)
    return {
        "t": (np.arange(-pre, n) * GRID).tolist(),
        "nominal": (np.linalg.norm(base, axis=1) * DPS).tolist(),
        "injected": (np.linalg.norm(inj, axis=1) * DPS).tolist(),
        "thr": thr,
    }


def miss_curves(trials: list[dict], rules: list[Rule]) -> dict:
    out = {}
    for rule in rules:
        xs, ys = [], []
        for dur in SLIP_S:
            s = [t for t in trials if t["dur"] == dur and t["first"][rule.label] != "nominal"]
            if s:
                xs.append(dur)
                ys.append(sum(t["first"][rule.label] is None for t in s) / len(s))
        out[rule.label] = {"dur": xs, "miss": ys}
    return out


def cmd_run(args) -> None:
    out = Path(args.out)
    out.mkdir(parents=True, exist_ok=True)
    c = build_ctx(Path(args.compact), Path(args.survey))
    doc: dict = {
        "split_rule": "eligible recordings in file-time order, alternately fit and held-out",
        "recordings": section_recordings(c),
        "fit": fit_doc(c.fit),
        "lag": section_lag(c),
        "bias": section_bias(c),
    }
    seg = doc["lag"]["segments_sent"]
    envelope_doc = section_envelope(c, seg["median_ms"] * 1e-3 if seg else c.fit.tau)
    doc["envelope"] = envelope_doc
    aff = aff_p99(envelope(c.fit_fit))
    rules, doc["recommendation"] = choose_rules(c, aff)
    doc["false_alarms_held_out"] = fpr_rows(rule_grid(aff) + rules, c)
    doc["slip_detection"], trials = section_slips(c, rules)
    doc["telemetry"] = section_telemetry(c, rules)
    doc["anomaly_recordings"] = section_anomaly(c, rules)
    aux = {"detect_curves": miss_curves(trials, rules), "example": example_of(c, trials, rules[0].thr)}
    doc["figures"] = figures(out, doc, aux)
    per_recording = {"lag": doc["lag"].pop("per_recording"), "bias": doc["bias"].pop("per_recording")}
    (out / "per_recording.json").write_text(json.dumps(jsonable(per_recording), separators=(",", ":")))
    (out / "result.json").write_text(json.dumps(jsonable(doc), separators=(",", ":")))
    print("wrote", out / "result.json", flush=True)


def cmd_plan(args) -> None:
    """Print the tapes the measurement reads, one per line: 'fit', 'held' or 'anomaly' then the tape's path."""
    rows = [r for r in json.loads(Path(args.survey).read_text()) if eligible(r)]
    fit_rows, held_rows = split(rows)
    tapes = Path(args.tapes)
    for kind, rs in (("fit", fit_rows), ("held", held_rows)):
        for r in rs:
            print(kind, tapes / f"{r['name']}.tape.mcap")
    for f in sorted(tapes.glob("imufast-*.tape.mcap")):
        print("anomaly", f)


def cmd_survey(args) -> None:
    ik = CrankIK(rig_of())
    out = []
    for p in sorted(Path(args.tapes).glob("*.tape.mcap")):
        try:
            out.append(survey_one(ik, p))
        except Exception as e:  # noqa: BLE001 a tape that does not read is a row in the survey, not a stop
            out.append(
                {
                    "name": p.name.removesuffix(".tape.mcap"),
                    "bytes": p.stat().st_size,
                    "error": f"{type(e).__name__}: {e}",
                }
            )
    Path(args.out).write_text(json.dumps(out, indent=1))
    print(f"{len(out)} tapes surveyed -> {args.out}")


def main() -> None:
    ap = argparse.ArgumentParser(description=(__doc__ or "").split("\n")[0])
    sub = ap.add_subparsers(dest="cmd", required=True)
    s = sub.add_parser("survey")
    s.add_argument("tapes")
    s.add_argument("out")
    s.set_defaults(fn=cmd_survey)
    r = sub.add_parser("run")
    r.add_argument("compact")
    r.add_argument("survey")
    r.add_argument("out")
    r.set_defaults(fn=cmd_run)
    x = sub.add_parser("extract")
    x.add_argument("out")
    x.add_argument("--sent", action="store_true", help="also the pose of the cranks the host sent (the held-out tapes)")
    x.add_argument("tapes", nargs="+")
    x.set_defaults(fn=cmd_extract)
    pl = sub.add_parser("plan")
    pl.add_argument("survey")
    pl.add_argument("tapes")
    pl.set_defaults(fn=cmd_plan)
    args = ap.parse_args()
    args.fn(args)


if __name__ == "__main__":
    main()
