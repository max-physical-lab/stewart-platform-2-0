"""指令比較、中途改指令、低速勻速（漣波與非線性）的指標。"""
from __future__ import annotations

import numpy as np

from .metrics import CPR, DEG, labeled, rpm, window


def _final(d, t2, span=0.1):
    _, pp = window(d, t2 - span - 0.02, t2 - 0.02)
    return float(pp.mean()) if len(pp) else np.nan


def m_commands(d):
    """每一段動作：實際位移 vs 指令應有位移（FD/FE 以脈衝當量換算）。"""
    """以相對位移判斷精度：絕對指令（F5/FE）與 0x31 之間可能有 0x92 遺留的整體偏移。"""
    ppr = d["meta"]["ppr"]
    rows, last_abs = [], {"F5": 0.0, "FE": 0.0}
    for t1, t2, f in labeled(d, "cmd:"):
        kind = f[1]
        _, pp = window(d, t1 - 0.01, t1)
        if not len(pp):
            continue
        start, end = float(pp[-1]), _final(d, t2)
        val = float(f[-1])
        if kind == "F5":
            want = start + val - last_abs["F5"]; last_abs["F5"] = val
        elif kind == "FE":
            want = start + (val - last_abs["FE"]) * CPR / ppr; last_abs["FE"] = val
        elif kind == "F4":
            want = start + val
        else:  # FD / FD10
            want = start + val * CPR / ppr
        tt, p = window(d, t1, t2)
        reached = np.nonzero(np.abs(p - end) < 0.5 * DEG)[0]
        rows.append(dict(cmd=kind, phase=f[-2], start=start, end=end, want=want,
                         err_deg=(end - want) / DEG,
                         move_ms=float((tt[reached[0]] - t1) * 1e3) if len(reached) else np.nan))
    return rows


def m_interrupt(d):
    """go 後 0.3 s 送 back：back 生效 → 峰值遠小於 5 圈且終點回到起點附近。"""
    rows = []
    gos = {f[1]: (t1, t2) for t1, t2, f in labeled(d, "int:") if f[2] == "go"}
    backs = {f[1]: (t1, t2) for t1, t2, f in labeled(d, "int:") if f[2] == "back"}
    for k, (g1, _) in gos.items():
        b1, b2 = backs[k]
        tt, pp = window(d, g1, b2)
        if not len(pp):
            continue
        p0 = pp[0]
        peak = float(np.max(np.abs(pp - p0)) / CPR)
        end = float((_final(d, b2) - p0) / CPR)
        _, v = rpm(*window(d, b1, b1 + 0.3), 0.01)
        rows.append(dict(cmd=k, peak_rev=peak, end_rev=end,
                         reversed=bool(len(v) and np.sign(v[-1]) != np.sign(v[0]) and abs(v[-1]) > 20),
                         accepted_back=bool(peak < 4.5) or (k == "F6" and end < 0)))
    return rows


def m_slow(d):
    """低速勻速：速度漣波 + 位置相對理想直線的殘差（含編碼器非線性與細分誤差）。"""
    out = {}
    for t1, t2, f in labeled(d, "slow:"):
        direction = f[3]
        tt, pp = window(d, t1, t2)
        if len(tt) < 100:
            continue
        mv = np.nonzero(np.abs(pp - pp[0]) > 5)[0]
        if not len(mv):
            continue
        tt, pp = tt[mv[0]:], pp[mv[0]:]
        _, v = rpm(tt, pp, 0.05)
        moving = np.abs(v) > 0.3 * np.median(np.abs(v))
        # 只取等速段：去掉頭尾 10%
        n = len(tt)
        a, b = int(0.1 * n), int(0.9 * n)
        ts, ps = tt[a:b], pp[a:b]
        k = np.polyfit(ts, ps, 1)
        res = ps - np.polyval(k, ts)
        ang = np.mod(ps, CPR) / DEG
        spec_order, spec_amp = harmonics(ps, res)
        out[direction] = dict(rpm_mean=float(k[0] / CPR * 60),
                              ripple_sd_rpm_50ms=float(v[moving].std()) if moving.any() else np.nan,
                              residual_pp_deg=float(np.ptp(res) / DEG),
                              residual_rms_deg=float(res.std() / DEG),
                              top_harmonics=[dict(per_rev=int(o), amp_deg=float(a_ / DEG))
                                             for o, a_ in zip(spec_order, spec_amp)],
                              _angle=ang.tolist()[::10], _res=(res / DEG).tolist()[::10])
    return out


def harmonics(p, res, top: int = 5):
    """把殘差當成「轉角」的函數做 DFT，回傳每圈幾次的諧波（50=每整步週期4步、200=每整步）。"""
    theta = 2 * np.pi * p / CPR
    revs = (p.max() - p.min()) / CPR
    if revs < 0.5:
        return [], []
    orders = np.arange(1, 401)
    amps = []
    for o in orders:
        c = np.exp(-1j * o * theta)
        amps.append(2 * abs(np.mean(res * c)))
    amps = np.array(amps)
    idx = np.argsort(amps)[::-1][:top]
    return orders[idx].tolist(), amps[idx].tolist()


def m_microstep(d):
    """固定 3200 脈衝、speed=60：各細分的實際轉角與轉速。"""
    rows = []
    for t1, t2, f in labeled(d, "mu:"):
        tt, pp = window(d, t1 - 0.02, t2)
        if len(pp) < 10:
            continue
        disp = (pp[-1] - pp[0]) / CPR
        # 等速段 = 位移 20%–80% 之間（避開起停與 vFOC 保持抖動）
        frac = (pp - pp[0]) / (pp[-1] - pp[0]) if pp[-1] != pp[0] else np.zeros_like(pp)
        m = (frac > 0.2) & (frac < 0.8)
        slope = np.polyfit(tt[m], pp[m], 1)[0] / CPR * 60 if m.sum() > 5 else np.nan
        rows.append(dict(microstep=int(f[1]), dir=f[2], pulses=int(f[3]), disp_rev=float(disp),
                         pulses_per_rev=float(abs(int(f[3]) / disp)) if disp else np.nan,
                         mean_rpm=float(abs(slope))))
    return rows


def m_mincurrent(d):
    """各（指令轉速, 電流上限）的實際穩態轉速。"""
    rows = []
    for t1, t2, f in labeled(d, "mc:"):
        tt, pp = window(d, t1 + 0.4, t2)
        _, v = rpm(tt, pp, 0.05)
        rows.append(dict(cmd_rpm=int(f[1]), ma=int(f[2]), rpm=float(np.median(np.abs(v))) if len(v) else 0.0))
    return rows
