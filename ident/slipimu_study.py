"""The feasibility study of the plate IMU as a resident tripwire for a crank slipping against its motor (#487): offline, on recorded tapes.

    uv run python -I ident/slipimu_study.py --data DIR [--out result.json] [--quick]

DIR holds tapes/sweep6-1211-real.tape.jsonl.gz, tapes/sweep6-2hz-1207134018.tape.jsonl.gz, tapes/imu-follow-1205c-0.tape.jsonl.gz,
calibration.json (its `imu` section is the stored calibration used) and follow/follow-1205c/{header,clock,vision-before}.json.
Q1 sensitivity by FK; Q2 the slip-free noise floor (each half fitted, the other evaluated); Q3-Q4 detection and localisation of injected
slips at the stored calibration; Q5 the real slip against the IMU records. The model is ident/slipimu.py; its tests are tests/test_slipimu.py."""

from __future__ import annotations

import argparse
import json
import sys
from dataclasses import dataclass, replace
from datetime import datetime, timedelta, timezone
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))  # the repo's packages (core, host, ident) under `python -I`

import numpy as np
from scipy.optimize import least_squares
from scipy.spatial.transform import Rotation

from core.rig import rig_of
from host.cal import geomstore as GS
from host.analysis import imuana
from host.cal import imudyn as D
from host.sense import imumount as IM
from host.tapes import tape as TP
from host.tapes.runlog import RunLog
from ident import slipimu as S

SLIP_DEG = (1.125, 4.5, 9.0, 22.5)  # the stage-1 tooth, the stage-2 tooth, and two larger slips
WINDOWS_S = (0.1, 0.25, 0.5, 1.0)
FC_HZ = (5.0, 8.0, 12.0)
PRIMARY_FC, PRIMARY_DEC, PRIMARY_W = 8.0, 1, 0.5  # the primary configuration: LP cutoff (Hz), decimation, window (s)
TAIL_S = 0.3  # s past a detection window the causal filter needs to settle
N_ONSETS = 30  # injected onsets per session, the primary configuration
N_ONSETS_VAR = 10  # per session, the sensitivity configurations
GRID = np.radians(np.arange(-30.0, 30.0 + 1e-9, 0.05))  # localisation hypotheses: each leg, −30° … +30° in 0.05°
SEED = 487
TZ = timezone(timedelta(hours=8))  # the records' `at` is local Taipei time


@dataclass
class Sess:
    """A tape's plate motion on the grid (encoders through the stored kinematics) and its raw IMU lines."""

    name: str
    t: np.ndarray
    q: np.ndarray
    poses: np.ndarray
    mot: D.Motion
    ti: np.ndarray
    w: np.ndarray
    f: np.ndarray

    def sub(self, idx: slice) -> Sess:
        m = self.mot
        mot = D.Motion(m.t[idx], m.pose[idx], m.R[idx], m.w[idx], m.al[idx], m.acc[idx], m.win)
        return Sess(self.name, self.t[idx], self.q[idx], self.poses[idx], mot, self.ti, self.w, self.f)


SWEEP_RANGE = IM.Range(accel=1, gyro=1, dlpf=3)  # 4 g, 500 dps, DLPF 3: the sweep tapes carry no range answer (it preceded the recording), so
# host/tapes/imutape.py decodes them at the reset ranges (2 g, 250 dps), half the true scale: the gains fit 0.5 there and 1.0 here (report Deviations)


def tape_imu(path: Path, cfg: IM.Range):
    """(host times, rate rad/s, specific force g, stamps) of a tape's `imu` lines decoded at `cfg` (later range answers update it), as
    host/tapes/imutape.py `of` does except for the starting range: that one is the reset unless the tape holds the answer."""
    rec = TP.read(str(path))
    rows, cur = [], cfg
    for e in rec.events:
        if e.get("type") != "aux":
            continue
        if (new := IM.parse_cfg(e["text"])) is not None:
            cur = new
            continue
        s = IM.parse(e["text"], cur)
        if s is not None:
            rows.append((e["t"], e["seq"], *s))
    t = np.array([r[0] for r in rows], float)
    f = np.array([r[2] for r in rows], float).reshape(-1, 3)
    w = np.array([r[3] for r in rows], float).reshape(-1, 3)
    stamp = np.array([r[5] for r in rows], float)
    return D.host_times(stamp, t), w, f


def load(name: str, path: Path, ik, c: S.Cal, record: Path | None = None, cfg: IM.Range | None = None) -> Sess:
    """A tape's encoders, with its IMU lines from the tape (`record` None; decoded at `cfg`, the tape's own answer if it has one) or from the
    campaign record's tap (host/analysis/imurec.py: the follow-1205c tape holds no IMU lines; its record's imu.jsonl does, decoded as
    host/analysis/imuana.py load_imu with the header's range)."""
    run = RunLog.from_tape(str(path))
    reads = [run.host_reads(i) for i in range(6)]
    if record is None:
        ti, w, f = tape_imu(path, cfg or IM.RESET)
    else:
        hdr = json.loads((record / "header.json").read_text())
        cfg = next((x for x in map(IM.parse_cfg, hdr.get("cfg", [])) if x is not None), IM.Range(*hdr["range"]))
        li = imuana.load_imu(record, cfg)
        ti, w, f = D.host_times(li["stamp"], li["arrive"]), li["w"], li["f"]
    t0 = max(max(r[0][0] for r in reads), ti[0] - c.tau)
    t1 = min(min(r[0][-1] for r in reads), ti[-1] - c.tau)
    t = np.arange(t0, t1, 1.0 / S.FS)
    q = np.column_stack([np.interp(t, *r) for r in reads])
    poses = S.chain(ik, q)
    return Sess(name, t, q, poses, D.motion(t, poses), ti, w, f)


def residuals(s: Sess, c: S.Cal):
    """(gyro innovation rad/s, accelerometer tilt innovation rad, model specific force g) for the calibration `c` (stored or fitted)."""
    rg = S.gyro_res(S.imu_at_plate(s.ti, s.w, s.t, c.tau), s.mot, c)
    sm = S.accel_model(s.mot, c)
    ta = S.accel_tilt(S.accel_res(S.imu_at_plate(s.ti, s.f, s.t, c.tau), sm, c), sm)
    return rg, ta, sm


def fit_gyro(h: Sess, c: S.Cal, fc: float = 8.0) -> S.Cal:
    """Fit on the half `h` only: the gyro's delay (0–25 ms, the least rms of the zero-phase low-passed residual), then the mount (a rotvec
    about the stored A), k and b by least squares on the same low-passed residual."""
    best = min(
        np.arange(0.0, 0.0251, 0.0025),
        key=lambda tau: np.sqrt(np.mean(S.lowpass(residuals(h, replace(c, tau=float(tau)))[0], fc, True) ** 2)),
    )
    wf = S.lowpass(S.imu_at_plate(h.ti, h.w, h.t, float(best)), fc, True)
    wm = S.lowpass(h.mot.w, fc, True)

    def res(p):
        A = c.A @ Rotation.from_rotvec(p[:3]).as_matrix()
        return (((wf - p[6:9]) / p[3:6]) @ A.T - wm).ravel()

    p = least_squares(res, np.r_[np.zeros(3), c.kg, c.bg]).x
    return replace(c, A=c.A @ Rotation.from_rotvec(p[:3]).as_matrix(), kg=p[3:6], bg=p[6:9], tau=float(best))


def fit_accel(h: Sess, c: S.Cal, fc: float = 8.0) -> S.Cal:
    """Fit on the half `h` only: the accelerometer's gain and bias per axis, a line of the low-passed IMU specific force on the model's (Aᵀ s)."""
    sm = S.lowpass(S.accel_model(h.mot, c), fc, True)
    f = S.lowpass(S.imu_at_plate(h.ti, h.f, h.t, c.tau), fc, True)
    x = sm @ c.A
    fit = [np.polyfit(x[:, j], f[:, j], 1) for j in range(3)]
    return replace(c, ka=np.array([v[0] for v in fit]), ba=np.array([v[1] for v in fit]))


def window_mags(x: np.ndarray, n: int, mean: bool) -> np.ndarray:
    """deg, one per full window: the magnitude of the trailing window's integral (rad·s → rad) or its mean."""
    ws = S.window_sum(x, n)[n - 1 :]
    return np.degrees(np.linalg.norm(ws / n if mean else ws / S.FS, axis=1))


def _pool(acc: dict, rg: np.ndarray, ta: np.ndarray) -> None:
    for fc in FC_HZ:
        g, a = S.lowpass(rg, fc, True), S.lowpass(ta, fc, True)
        for w in WINDOWS_S:
            n = max(1, round(w * S.FS))
            acc[(fc, w)][0].append(window_mags(g, n, mean=False))
            acc[(fc, w)][1].append(window_mags(a, n, mean=True))


def _summ(acc: dict) -> dict:
    out: dict = {}
    for (fc, w), (g, a) in acc.items():
        g, a = np.concatenate(g), np.concatenate(a)
        out.setdefault(str(fc), {})[str(w)] = [
            float(np.sqrt(np.mean(g**2))),
            float(np.percentile(g, 99.9)),
            float(np.sqrt(np.mean(a**2))),
            float(np.percentile(a, 99.9)),
        ]
    return out


def q2_noise(sessions: list[Sess], c: S.Cal) -> dict:
    """Out-of-sample noise floor: each half fitted and the other evaluated, both directions pooled; and the stored calibration on the whole
    session (in-sample for the 1207 tape it was fitted from). Each entry: {fc: {W: [gyro rms, gyro p99.9, tilt rms, tilt p99.9]}} deg."""
    out: dict = {}
    for s in sessions:
        h = len(s.t) // 2
        halves = (s.sub(slice(0, h)), s.sub(slice(h, None)))
        oos = {(fc, w): ([], []) for fc in FC_HZ for w in WINDOWS_S}
        for fit_h, ev in ((halves[0], halves[1]), (halves[1], halves[0])):
            cf = fit_accel(fit_h, fit_gyro(fit_h, c))
            rg, ta, _ = residuals(ev, cf)
            _pool(oos, rg, ta)
        stored = {(fc, w): ([], []) for fc in FC_HZ for w in WINDOWS_S}
        rg, ta, _ = residuals(s, c)
        _pool(stored, rg, ta)
        out[s.name] = {"oos": _summ(oos), "stored": _summ(stored)}
    return out


def q1_sensitivity(ik, s: Sess, floor_g: float, floor_a: float) -> dict:
    """The FK effect of each slip (leg × size) at home and at the poses the sweep visited (its per-DOF extremes and 16 evenly spaced):
    rotation (rotvec of R_uᵀR_s, deg) and tilt (roll and pitch change, deg), with the share of poses where it is at or below the noise floor."""
    n = len(s.t)
    idx = {0} | {int(i) for k in range(6) for i in (np.argmax(s.poses[:, k]), np.argmin(s.poses[:, k]))}
    idx |= {int(i) for i in np.linspace(0, n - 1, 16)}
    cases = [(np.zeros(6), ik.forward(np.zeros(6), np.zeros(6)))] + [(s.q[i], s.poses[i]) for i in sorted(idx)]
    dth = np.full((len(cases), 6, len(SLIP_DEG)), np.nan)
    dtl = np.full_like(dth, np.nan)
    for ci, (q0, p0) in enumerate(cases):
        for leg in range(6):
            for si, size in enumerate(SLIP_DEG):
                q1 = np.array(q0, float)
                q1[leg] += np.radians(size)
                try:
                    p1 = ik.forward(q1, p0)
                except ValueError:
                    continue
                dth[ci, leg, si] = np.degrees(np.linalg.norm(S.rotvec_body(p0, p1)))
                dtl[ci, leg, si] = np.linalg.norm(p1[3:5] - p0[3:5])  # roll and pitch are already in degrees (the FK's units)
    table = {}
    for si, size in enumerate(SLIP_DEG):
        for leg in range(6):
            g, a = dth[:, leg, si], dtl[:, leg, si]
            table[f"{size}/{leg}"] = {
                "rot_min_med_max_deg": [float(np.nanmin(g)), float(np.nanmedian(g)), float(np.nanmax(g))],
                "tilt_min_med_max_deg": [float(np.nanmin(a)), float(np.nanmedian(a)), float(np.nanmax(a))],
                "rot_at_or_below_floor": int(np.sum(g <= floor_g)),
                "tilt_at_or_below_floor": int(np.sum(a <= floor_a)),
                "poses": int(np.sum(np.isfinite(g))),
                "rot_hidden_poses": [int(i) for i in np.flatnonzero(g <= floor_g)],
            }
    return {"table": table, "cases": len(cases), "floor_rot_deg": floor_g, "floor_tilt_deg": floor_a}


def block(x: np.ndarray, dec: int) -> np.ndarray:
    """Block means over `dec` samples (the gyro's preintegrated angle over the block, divided by its time): the decimated stream."""
    m = len(x) // dec
    return x[: m * dec].reshape(m, dec, -1).mean(axis=1)


def base_stream(s: Sess, c: S.Cal, fc: float, dec: int, Wd: int) -> dict:
    """A session's slip-free stream as the detector sees it: causal low-pass, block means, the trailing-window statistics: `Sg` the gyro's
    integral (rad), `Sa` the tilt innovation's mean (rad)."""
    rg, ta, _ = residuals(s, c)
    dt = dec / S.FS
    lg, la = block(S.lowpass(rg, fc), dec), block(S.lowpass(ta, fc), dec)
    motion = block(np.linalg.norm(s.mot.w, axis=1)[:, None], dec)  # the plate's rate, the model's error scale (see `thresholds`)
    return {
        "lg": lg,
        "la": la,
        "Sg": S.window_sum(lg, Wd) * dt,
        "Sa": S.window_sum(la, Wd) / Wd,
        "I": S.window_sum(motion, Wd) * dt,
    }


def tail_threshold(m2: np.ndarray, W: float, probs=(1e-1, 3e-2, 1e-2)) -> float:
    """The squared statistic's one-per-hour threshold by extrapolating the slip-free data's exponential tail: log P(m² > x) fitted linearly
    over the probabilities the data has (10 % to 1 %), read at P = W/3600 (one independent window per W). Two decades past the data."""
    xs = np.quantile(m2, 1.0 - np.array(probs))
    b, a = np.polyfit(xs, np.log(probs), 1)
    return float((np.log(W / 3600.0) - a) / b)


def thresholds(bases: list[dict], Wd: int, dt: float, arm_max: float = np.inf) -> dict:
    """The slip-free statistic's offset and per-axis sd (pooled over the sessions, the first window dropped, only the armed windows: the
    integral of |ω| over the window at most `arm_max` rad) and the one-per-hour thresholds on Σ(x/σ)² two ways: χ²(3) (Gaussian), and the
    slip-free tail extrapolated (`tail_threshold`). The model's error scales with the rate (imuana: ~9 % of |ω| in the sweeps), so the
    ungated statistic is heteroscedastic: `arm_max` gates it to the slow windows."""
    arm = [b["I"][Wd:, 0] <= arm_max for b in bases]
    sg_all = [b["Sg"][Wd:] for b in bases]
    sa_all = [b["Sa"][Wd:] for b in bases]
    sg = np.concatenate([x[m] for x, m in zip(sg_all, arm, strict=True)])
    sa = np.concatenate([x[m] for x, m in zip(sa_all, arm, strict=True)])
    mu_g, mu_a = sg.mean(axis=0), sa.mean(axis=0)
    sig_g, sig_a = (sg - mu_g).std(axis=0), (sa - mu_a).std(axis=0)
    W = Wd * dt
    m2g, m2a = S.mahal2(sg - mu_g, sig_g), S.mahal2(sa - mu_a, sig_a)
    total = sum(len(b["Sg"]) for b in bases) * dt / 3600.0
    return {
        "mu_g": mu_g,
        "mu_a": mu_a,
        "sig_g": sig_g,
        "sig_a": sig_a,
        "thr": {
            "chi2": {"g": S.sigma_threshold(sig_g, W), "a": S.sigma_threshold(sig_a, W)},
            "tail": {"g": tail_threshold(m2g, W), "a": tail_threshold(m2a, W)},
            "max": {"g": float(m2g.max()), "a": float(m2a.max())},  # no false alarm in the slip-free data it was taken from (in-sample)
        },
        "armed_frac": float(sum(m.sum() for m in arm) / sum(len(m) for m in arm)),
        "arm_max_rad": float(arm_max),
        "hours": total * float(sum(m.sum() for m in arm) / sum(len(m) for m in arm)),
        "dt": dt,
        "Wd": Wd,
    }


def fa_check(bases: list[dict], th: dict) -> dict:
    """The slip-free data against each threshold, armed windows only: the statistic's rising edges per armed hour (observed; the only rate the
    data can measure, so a threshold for one per hour shows its count here, not its proof) and the share of armed time above."""
    out = {}
    arm = np.concatenate([b["I"][th["Wd"] :, 0] <= th["arm_max_rad"] for b in bases])
    for name, thr in th["thr"].items():
        for key in ("g", "a"):
            sv = np.concatenate([(b["Sg"] if key == "g" else b["Sa"])[th["Wd"] :] for b in bases])
            mu, sig = (th["mu_g"], th["sig_g"]) if key == "g" else (th["mu_a"], th["sig_a"])
            above = (S.mahal2(sv - mu, sig) > thr[key]) & arm
            edges = int(np.count_nonzero(above[1:] & ~above[:-1]))
            out[f"{name}/{key}"] = {
                "thr_sq": thr[key],
                "frac_above": float(np.sum(above) / max(1, arm.sum())),
                "edges": edges,
                "edges_per_armed_h": edges / th["hours"],
            }
    return out


def inject(ik, s: Sess, bs: dict, j: int, leg: int, size_rad: float, c: S.Cal, fc: float, dec: int, th: dict, hyp: np.ndarray) -> dict:
    """One injected slip at grid sample j (a multiple of dec) on session s. The slip's causal-filtered increment is added to the slip-free
    statistic (the filter is linear and the increment is zero before j): the alarms and delays of the gyro and tilt statistics, and the
    localisation of the window's rotation step against the onset's hypotheses."""
    dt, Wd = th["dt"], th["Wd"]
    a = (j - S.PAD) // dec * dec
    b = min(len(s.t), j + int((Wd * dt + 0.1 + TAIL_S) * S.FS))
    dw, dta = S.slip_increment(ik, s.q[a:b], s.t[a:b], j - a, leg, size_rad, s.poses[a], c)
    dg, da = block(S.lowpass(dw, fc), dec), block(S.lowpass(dta, fc), dec)
    ad, jd = a // dec, j // dec
    sg = S.window_sum(dg, Wd) * dt
    sa = S.window_sum(da, Wd) / Wd
    n = len(dg)
    base_g, base_a = bs["Sg"][ad : ad + n], bs["Sa"][ad : ad + n]
    arm = bs["I"][ad : ad + n, 0] <= th["arm_max_rad"]
    lo = jd - ad
    hz = int(round((Wd * dt + 0.1) / dt))
    out: dict = {}
    for key, bstat, inc, mu, sig in (
        ("g", base_g, sg, th["mu_g"], th["sig_g"]),
        ("a", base_a, sa, th["mu_a"], th["sig_a"]),
    ):
        stat = np.where(arm, S.mahal2(bstat + inc - mu, sig), 0.0)  # gated: no alarm while the plate is faster than the armed level
        for tname in ("chi2", "tail", "max"):
            hit = S.first_cross(stat, th["thr"][tname][key], lo, min(hz, n - lo))
            out[f"{key}_{tname}"] = None if hit is None else (hit - lo) * dt
    end = lo + Wd
    theta_meas = base_g[end] + sg[end] - th["mu_g"]
    theta_true = S.rotvec_body(s.poses[j], ik.forward(s.q[j] + np.eye(6)[leg] * size_rad, s.poses[j]))
    leg_hat, s_hat, _ = S.localise(theta_meas, hyp, GRID)
    out.update(
        gate_open=bool(arm[lo : min(lo + hz, n)].any()),  # the detector had any armed sample inside the horizon (the only chance to alarm)
        leg=leg,
        size_deg=float(np.degrees(size_rad)),
        leg_hat=leg_hat,
        s_hat_deg=float(np.degrees(s_hat)),
        mismatch_deg=float(np.degrees(np.linalg.norm(theta_meas - theta_true))),
    )
    return out


def onsets(s: Sess, rng, n_on: int, dec: int, W: float) -> list[int]:
    lo = S.PAD + 2
    hi = len(s.t) - int((W + 0.1 + TAIL_S) * S.FS) - 2
    return [int(j) // dec * dec for j in rng.integers(lo, hi, size=n_on)]


def summ(rs: list[dict]) -> dict:
    """Per (leg, size): the share of slips detected by each statistic and threshold, the median and p90 delay of the gyro's detections, the
    correct-leg rate and the size error of the localisation, and the median mismatch of the measured step against the true slip's."""
    opened = [r for r in rs if r["gate_open"]]
    out: dict = {"n": len(rs), "gate_open_share": len(opened) / len(rs)}
    out.update({f"det_{k}": float(np.mean([r[k] is not None for r in rs])) for k in ALL_KEYS})
    out.update({f"det_open_{k}": _share(opened, k) for k in GYRO_KEYS})  # detection given the gate was open for some of the horizon
    out.update(_delays(rs))
    out["leg_correct"] = float(np.mean([r["leg_hat"] == r["leg"] for r in rs]))
    out["size_err_med_deg"] = float(np.median([abs(r["s_hat_deg"] - r["size_deg"]) for r in rs]))
    out["mismatch_med_deg"] = float(np.median([r["mismatch_deg"] for r in rs]))
    return out


ALL_KEYS = ("g_chi2", "g_tail", "g_max", "a_chi2", "a_tail", "a_max")
GYRO_KEYS = ("g_chi2", "g_tail", "g_max")


def _share(rs: list[dict], k: str) -> float | None:
    return float(np.mean([r[k] is not None for r in rs])) if rs else None


def _delays(rs: list[dict]) -> dict:
    out: dict = {}
    for k in GYRO_KEYS:
        dl = [r[k] for r in rs if r[k] is not None]
        out[f"delay_{k}_med_s"] = float(np.median(dl)) if dl else None
        out[f"delay_{k}_p90_s"] = float(np.percentile(dl, 90)) if dl else None
    return out


def run_config(ik, sessions: list[Sess], c: S.Cal, fc: float, dec: int, W: float, n_on: int, tag: str, arm_q: float | None = None) -> dict:
    """One detector configuration. `arm_q`: None the ungated statistic; else the detector is armed only in the windows whose |ω| integral is at
    or below that quantile of the slip-free data's (the slow windows)."""
    Wd = max(1, round(W * S.FS / dec))
    dt = dec / S.FS
    bases = [base_stream(s, c, fc, dec, Wd) for s in sessions]
    arm_max = np.inf if arm_q is None else float(np.quantile(np.concatenate([b["I"][Wd:, 0] for b in bases]), arm_q))
    th = thresholds(bases, Wd, dt, arm_max)
    rng = np.random.default_rng(SEED)
    rows: dict[str, list[dict]] = {}
    for s, bs in zip(sessions, bases, strict=True):
        for j in onsets(s, rng, n_on, dec, W):
            hyp = S.hypotheses(ik, s.q[j], s.poses[j], GRID)
            for leg in range(6):
                for size in SLIP_DEG:
                    r = inject(ik, s, bs, j, leg, np.radians(size), c, fc, dec, th, hyp)
                    rows.setdefault(f"{size}/{leg}", []).append(r)
    return {
        "tag": tag,
        "fc": fc,
        "dec": dec,
        "hz": S.FS / dec,
        "W": Wd * dt,
        "sig_g_deg": np.degrees(th["sig_g"]).tolist(),
        "mu_g_deg": np.degrees(th["mu_g"]).tolist(),
        "sig_a_rad": th["sig_a"].tolist(),
        "thr_sq": th["thr"],
        "arm_q": arm_q,
        "arm_max_deg_window": float(np.degrees(th["arm_max_rad"])),
        "armed_frac": th["armed_frac"],
        "slip_free_armed_hours": th["hours"],
        "fa": fa_check(bases, th),
        "rows": {k: summ(v) for k, v in rows.items()},
        "by_size": {str(sz): summ([r for k, v in rows.items() if k.startswith(f"{sz}/") for r in v]) for sz in SLIP_DEG},
    }


def real_check(d: Path) -> dict:
    """Q5: the real slip's time (the camera's rows and its slip, epoch s, local time) against the IMU record's span (its header's `at`)."""
    base = d / "follow" / "follow-1205c"
    vb = json.loads((base / "vision-before.json").read_text())
    trusted_big = [r["at"] for r in vb["rows"] if r.get("trusted") and r.get("e_deg") and max(abs(x) for x in r["e_deg"]) > 2.0]
    hdr = json.loads((base / "header.json").read_text())
    start = datetime.fromisoformat(hdr["at"]).replace(tzinfo=TZ).timestamp()
    clock = [json.loads(x) for x in (base / "clock.jsonl").read_text().splitlines()]
    slip_at = vb["slip"]["at"]
    return {
        "slip_at_local": datetime.fromtimestamp(slip_at, TZ).isoformat(timespec="seconds"),
        "slip_legs": vb["slip"]["legs"],
        "slip_e_deg": vb["slip"]["e_deg"],
        "rezero_at_local": datetime.fromtimestamp(vb["result"]["at"], TZ).isoformat(timespec="seconds"),
        "rezero_before_deg": vb["result"]["before"],
        "camera_trusted_rows_over_2deg": len(trusted_big),
        "camera_trusted_rows_over_2deg_span_s": [min(trusted_big) - slip_at, max(trusted_big) - slip_at] if trusted_big else None,
        "imu_record_start_local": datetime.fromtimestamp(start, TZ).isoformat(timespec="seconds"),
        "imu_record_start_minus_slip_s": start - slip_at,
        "imu_record_span_s": clock[-1]["t"] - clock[0]["t"],
    }


def main() -> None:
    ap = argparse.ArgumentParser(description=(__doc__ or "").split("\n\n")[0])
    ap.add_argument("--data", type=Path, required=True)
    ap.add_argument("--out", type=Path, default=None)
    ap.add_argument("--quick", action="store_true", help="the primary configuration only, fewer onsets")
    a = ap.parse_args()
    d = a.data
    cal_doc = json.loads((d / "calibration.json").read_text())
    c = S.cal_of(cal_doc)
    ik = GS.ik({}, rig_of())  # the host's kinematics on the CAD geometry (the store has no identified legs)
    sess = [
        load("sweep1211", d / "tapes" / "sweep6-1211-real.tape.jsonl.gz", ik, c, cfg=SWEEP_RANGE),
        load("sweep2hz", d / "tapes" / "sweep6-2hz-1207134018.tape.jsonl.gz", ik, c, cfg=SWEEP_RANGE),
        load("follow1205c", d / "tapes" / "imu-follow-1205c-0.tape.jsonl.gz", ik, c, record=d / "follow" / "follow-1205c"),
    ]
    out: dict = {"stored_cal": {"tau_s": c.tau, "source": cal_doc["imu"]["source"], "rev": cal_doc["rev"]}}
    out["q2"] = q2_noise(sess[:2], c)
    fl = out["q2"]["sweep1211"]["oos"]["8.0"]["0.5"]
    out["q1"] = q1_sensitivity(ik, sess[0], fl[1], fl[3])
    out["real"] = real_check(d)
    inj = [sess[0], sess[2]]  # the real motion with no slip in it: the injections and the slip-free thresholds
    n_primary = 6 if a.quick else N_ONSETS
    out["configs"] = [run_config(ik, inj, c, PRIMARY_FC, PRIMARY_DEC, PRIMARY_W, n_primary, "primary")]
    for arm_q in (0.5, 0.25):
        out["configs"].append(run_config(ik, inj, c, PRIMARY_FC, PRIMARY_DEC, PRIMARY_W, n_primary, f"gate{arm_q:g}", arm_q))
    if not a.quick:
        for fc in (5.0, 12.0):
            out["configs"].append(run_config(ik, inj, c, fc, 1, 0.5, N_ONSETS_VAR, f"fc{fc:g}"))
        for dec in (2, 4, 8):
            out["configs"].append(run_config(ik, inj, c, 8.0, dec, 0.5, N_ONSETS_VAR, f"dec{dec}"))
        for W in (0.25, 1.0):
            out["configs"].append(run_config(ik, inj, c, 8.0, 1, W, N_ONSETS_VAR, f"W{W:g}"))
    text = json.dumps(out, indent=1, default=float)
    if a.out is not None:
        a.out.write_text(text)
    print(text)


if __name__ == "__main__":
    main()
