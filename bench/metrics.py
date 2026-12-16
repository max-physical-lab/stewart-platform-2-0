"""從原始 capture 算指標。只讀 raw/*.json.gz，不碰硬體。

單位：位置 counts（16384/圈）、時間 s、速度 RPM。
"""

from __future__ import annotations

import gzip
import json
from pathlib import Path

import numpy as np

CPR = 16384
COUNTS_PER_DEG = CPR / 360


def load(path: Path) -> dict:
    with gzip.open(path, "rt") as f:
        d = json.load(f)
    pos = [
        (t, int.from_bytes(bytes.fromhex(h)[1:7], "big", signed=True))
        for t, _, h in d["frames"]
        if h.startswith("31") and len(h) == 16
    ]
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
        rows.append(
            dict(
                cmd_rpm=cmd,
                acc=acc,
                nominal_rpm_per_s=nominal,
                t90_ms=float((tv[reach[0]] - t1) * 1e3) if len(reach) else np.nan,
                mean_rpm_per_s=float(0.9 * abs(cmd) / (tv[reach[0]] - t1)) if len(reach) else np.nan,
                peak_rpm_per_s=float(np.percentile(a, 99)),
                peak_rad_s2=float(np.percentile(a, 99) * 2 * np.pi / 60),
                max_rpm=float(v.max()),
                speed_overshoot_pct=float((v.max() / abs(cmd) - 1) * 100),
            )
        )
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
        rows.append(
            dict(
                freq_hz=f,
                amp_deg=amp,
                gain=float(ap / ac),
                phase_deg=float(ph),
                delay_ms=float(-ph / 360 / f * 1e3),
                offset_deg=float(e.mean() / COUNTS_PER_DEG),
                rms_err_deg=float(e.std() / COUNTS_PER_DEG),
                peak_err_deg=float(np.abs(e - e.mean()).max() / COUNTS_PER_DEG),
                residual_rms_deg=float(np.sqrt(np.mean((pp - fit) ** 2)) / COUNTS_PER_DEG),
            )
        )
    return sorted(rows, key=lambda r: (r["amp_deg"], r["freq_hz"]))
