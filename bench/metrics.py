"""從原始 capture 算指標。只讀 raw/*.json.gz，不碰硬體。

單位：位置 counts（16384/圈）、時間 s、速度 RPM。
"""
from __future__ import annotations

import gzip
import json
from pathlib import Path
from typing import Any

import numpy as np

CPR = 16384
COUNTS_PER_DEG = CPR / 360


def load(path: Path) -> dict:
    with gzip.open(path, "rt") as f:
        d = json.load(f)
    pos = [(t, int.from_bytes(bytes.fromhex(h)[1:7], "big", signed=True))
           for t, _, h in d["frames"] if h.startswith("31") and len(h) == 16]
    a = np.array(pos, dtype=float).reshape(-1, 2)
    t0 = a[0, 0] if len(a) else (d["sends"][0][0] if d["sends"] else 0)
    d["t0"] = t0
    d["t"] = (a[:, 0] - t0) / 1e6
    d["p"] = a[:, 1]
    d["cmds"] = [((t - t0) / 1e6, h, lbl) for t, h, lbl in d["sends"]]
    return d


def window(d, t1, t2):
    m = (d["t"] >= t1) & (d["t"] < t2)
    return d["t"][m], d["p"][m]


def rpm(t, p, span: float = 0.005):
    """以 span 秒的差分求速度（1 ms 差分在低速只剩量化雜訊：1 count/ms = 3.66 RPM）。"""
    if len(t) < 3:
        return t, np.zeros_like(t)
    k = max(1, int(round(span / np.median(np.diff(t)))))
    v = (p[k:] - p[:-k]) / (t[k:] - t[:-k]) / CPR * 60
    return (t[k:] + t[:-k]) / 2, v


def labeled(d, prefix):
    """依 label 前綴取出指令，附上「到下一個指令為止」的時間窗。"""
    cmds = d["cmds"]
    out = []
    for i, (t, _h, lbl) in enumerate(cmds):
        if lbl.startswith(prefix):
            t_next = cmds[i + 1][0] if i + 1 < len(cmds) else d["t"][-1] + 1e-3
            out.append((t, t_next, lbl.split(":")))
    return out


# ---------------- 各測試 ----------------
def m_latency(d):
    sends = d["sends"]
    frames = d["frames"]
    res, j = {}, 0
    for t, h, _lbl in sends:
        h = h.upper()  # 送出幀是小寫 hex、收到的是大寫
        code = h[:2] if h[:2] != "00" else h[2:4]
        while j < len(frames) and frames[j][0] < t:
            j += 1
        k = j
        while k < len(frames) and not frames[k][2].startswith(code):
            k += 1
        if k < len(frames) and frames[k][0] - t < 20000:
            res.setdefault(h[:2] if h[:2] != "00" else "00/" + code, []).append(frames[k][0] - t)
    return {c: stats(np.array(v)) for c, v in res.items()}


def stats(v):
    v = np.asarray(v, float)
    if not len(v):
        return None
    return dict(n=len(v), min=float(v.min()), med=float(np.median(v)), p95=float(np.percentile(v, 95)),
                max=float(v.max()), mean=float(v.mean()), sd=float(v.std()))


def m_static(d):
    p = d["p"]
    out = dict(sd_counts=float(p.std()), pp_counts=float(np.ptp(p)), mean=float(p.mean()))
    if np.ptp(p) > 1:
        f = np.fft.rfftfreq(len(p), np.median(np.diff(d["t"])))
        a = np.abs(np.fft.rfft(p - p.mean()))
        out["dominant_hz"] = float(f[1:][np.argmax(a[1:])])
    return out


def step_metrics(t, p, t_cmd, target) -> dict[str, Any] | None:
    p0 = p[0]
    span = target - p0
    if abs(span) < 1:
        return None
    s = np.sign(span)
    moved = np.nonzero(s * (p - p0) > 2)[0]
    dead = t[moved[0]] - t_cmd if len(moved) else np.nan
    frac = (p - p0) / span
    i10, i90 = np.argmax(frac >= 0.1), np.argmax(frac >= 0.9)
    rise = t[i90] - t[i10] if frac.max() >= 0.9 else np.nan
    over = float(np.max(s * (p - target)))
    tail = p[t > t[-1] - 0.1]
    final = float(tail.mean() - target)

    def settle(tol):
        bad = np.nonzero((np.abs(p - target) > tol) & (t >= t_cmd))[0]
        if not len(bad):
            return 0.0
        return float(t[bad[-1] + 1] - t_cmd) if bad[-1] < len(t) - 1 else np.nan

    _, v = rpm(t, p, 0.003)
    return dict(size_deg=abs(span) / COUNTS_PER_DEG, dead_ms=dead * 1e3, rise_ms=rise * 1e3,
                overshoot_deg=max(over, 0.0) / COUNTS_PER_DEG, overshoot_pct=max(over, 0.0) / abs(span) * 100,
                settle_0p5deg_ms=settle(0.5 * COUNTS_PER_DEG) * 1e3, settle_0p1deg_ms=settle(0.1 * COUNTS_PER_DEG) * 1e3,
                final_err_deg=final / COUNTS_PER_DEG, tail_pp_counts=float(np.ptp(tail)),
                peak_rpm=float(np.abs(v).max()) if len(v) else np.nan)


def m_steps(d):
    """用相對位移判斷（0x92 不清除內部目標差，絕對座標可能整體偏移，見 README）。"""
    rows, prev = [], 0.0
    for t1, t2, f in labeled(d, "step:"):
        tt, pp = window(d, t1 - 0.002, t2)
        tgt = float(f[-1])
        r = step_metrics(tt, pp, t1, pp[0] + (tgt - prev)) if len(pp) else None
        prev = tgt
        if r:
            r.update(nominal_deg=float(f[1]), dir=int(f[2]), phase=f[4])
            rows.append(r)
    return rows


def m_repeat(d):
    by = {}
    for _t1, t2, f in labeled(d, "rep:go:"):
        tt, pp = window(d, t2 - 0.12, t2 - 0.02)
        if len(pp):
            by.setdefault(f[2], {}).setdefault(f[3], []).append(pp.mean() - float(f[-1]))
    # 整體座標偏移（0x92 遺留）另外報，重複性只看離散
    offset = float(np.median([x for sides in by.values() for v in sides.values() for x in v])) if by else 0.0
    by = {t: {k: [x - offset for x in v] for k, v in sides.items()} for t, sides in by.items()}
    out: dict[Any, float | dict[str, Any]] = {"_frame_offset_deg": offset / COUNTS_PER_DEG}
    for tgt, sides in by.items():
        allv = np.concatenate([np.array(v) for v in sides.values()])
        out[tgt] = dict(range_counts=float(np.ptp(allv)), sd_counts=float(allv.std()),
                        mean_err_deg=float(allv.mean() / COUNTS_PER_DEG),
                        hysteresis_counts=float(np.mean(sides.get("1", [0])) - np.mean(sides.get("-1", [0]))),
                        per_side={k: [float(x) for x in v] for k, v in sides.items()})
    return out


def m_speed(d, hold_tail: float = 0.4):
    rows = []
    for _t1, t2, f in labeled(d, "spd:"):
        cmd = int(f[1])
        tt, pp = window(d, t2 - hold_tail, t2)
        if len(tt) < 20:
            continue
        slope = np.polyfit(tt, pp, 1)[0] / CPR * 60
        _, v = rpm(tt, pp, 0.01)
        _, v50 = rpm(tt, pp, 0.05)
        # 1 ms 逐點速度的主頻：高速時是真實的速度振盪（平滑週期波形，非時戳抖動）
        inst = np.diff(pp) / np.diff(tt) / CPR * 60
        fr = np.fft.rfftfreq(len(inst), np.median(np.diff(tt)))
        amp = np.abs(np.fft.rfft(inst - inst.mean())) * 2 / len(inst)
        i = 1 + np.argmax(amp[1:]) if len(amp) > 1 else 0
        rot_hz = abs(slope) / 60
        rows.append(dict(cmd_rpm=cmd, mean_rpm=float(slope), ratio=float(slope / cmd),
                         ripple_sd_rpm=float(v.std()), ripple_pp_rpm=float(np.ptp(v)),
                         ripple50_sd_rpm=float(v50.std()), osc_hz=float(fr[i]), osc_amp_rpm=float(amp[i]),
                         osc_per_rev=float(fr[i] / rot_hz) if rot_hz else np.nan))
    return rows


def m_accel(d):
    rows = []
    for t1, t2, f in labeled(d, "acc:"):
        cmd, acc = int(f[1]), int(f[2])
        tt, pp = window(d, t1, t2)
        tv, v = rpm(tt, pp, 0.004)
        if not len(v):
            continue
        v = v * np.sign(cmd)
        a = np.gradient(v, tv) if len(v) > 2 else np.array([0])
        reach = np.nonzero(v >= 0.9 * abs(cmd))[0]
        nominal = 1 / ((256 - acc) * 50e-6) if acc else np.inf
        rows.append(dict(cmd_rpm=cmd, acc=acc, nominal_rpm_per_s=nominal,
                         t90_ms=float((tv[reach[0]] - t1) * 1e3) if len(reach) else np.nan,
                         mean_rpm_per_s=float(0.9 * abs(cmd) / (tv[reach[0]] - t1)) if len(reach) else np.nan,
                         peak_rpm_per_s=float(np.percentile(a, 99)),
                         peak_rad_s2=float(np.percentile(a, 99) * 2 * np.pi / 60),
                         max_rpm=float(v.max()), speed_overshoot_pct=float((v.max() / abs(cmd) - 1) * 100)))
    return rows


def m_coast(d):
    rows = []
    for t1, t2, f in labeled(d, "coast:"):
        if f[2] != "release":
            continue
        tt, pp = window(d, t1, t2)
        tv, v = rpm(tt, pp, 0.02)
        v = np.abs(v)
        if len(v) > 20 and np.median(v[-20:]) > 0.9 * np.median(v[:20]):
            # 失能/降流指令在運轉中被忽略 → 根本沒有滑行，擬合無意義
            rows.append(dict(from_rpm=int(f[1]), coasted=False, held_rpm=float(np.median(v))))
            continue
        moving = v > 5
        if moving.sum() < 10:
            continue
        stop_i = np.argmin(moving) if not moving.all() else len(v) - 1
        tv, v = tv[:stop_i], v[:stop_i]
        w = v * 2 * np.pi / 60
        dw = -np.gradient(w, tv)
        A = np.vstack([np.ones_like(w), w]).T
        (c, b), *_ = np.linalg.lstsq(A, dw, rcond=None)
        rows.append(dict(from_rpm=int(f[1]), coasted=True, coulomb_rad_s2=float(c), viscous_per_s=float(b),
                         stop_ms=float((tv[-1] - t1) * 1e3), stop_angle_deg=float(abs(pp[-1] - pp[0]) / COUNTS_PER_DEG)))
    return rows


def sine_fit(t, y, f):
    A = np.vstack([np.sin(2 * np.pi * f * t), np.cos(2 * np.pi * f * t), np.ones_like(t)]).T
    (a, b, c), *_ = np.linalg.lstsq(A, y, rcond=None)
    return np.hypot(a, b), np.arctan2(b, a), A @ np.array([a, b, c])


def m_track(d):
    rows = []
    groups = {}
    for t, _h, lbl in d["cmds"]:
        f = lbl.split(":")
        if f[0] == "trk" and f[3] != "end":
            groups.setdefault((float(f[1]), float(f[2])), []).append((t, float(f[4])))
    for (f, amp), cmd in groups.items():
        ct, cp = np.array(cmd).T
        t1, t2 = ct[0] + min(0.3, 0.5 / f), ct[-1]
        m = (ct >= t1) & (ct <= t2)
        tt, pp = window(d, t1, t2)
        if len(tt) < 20:
            continue
        ac, phc, _ = sine_fit(ct[m], cp[m], f)
        ap, php, fit = sine_fit(tt, pp, f)
        ph = np.degrees(np.angle(np.exp(1j * (php - phc))))
        ref = np.interp(tt, ct, cp)
        e = pp - ref
        rows.append(dict(freq_hz=f, amp_deg=amp, gain=float(ap / ac), phase_deg=float(ph),
                         delay_ms=float(-ph / 360 / f * 1e3), offset_deg=float(e.mean() / COUNTS_PER_DEG),
                         rms_err_deg=float(e.std() / COUNTS_PER_DEG), peak_err_deg=float(np.abs(e - e.mean()).max() / COUNTS_PER_DEG),
                         residual_rms_deg=float(np.sqrt(np.mean((pp - fit) ** 2)) / COUNTS_PER_DEG)))
    return sorted(rows, key=lambda r: (r["amp_deg"], r["freq_hz"]))
