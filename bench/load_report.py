"""列印負載實驗分析：PYTHONPATH=. uv run python -m bench.load_report <results_dir> [--mass 零件秤重g] [--cap 500]

每個 n、每個電流取 acc=0 起步的角加速度，兩種量法：
- peak：4 ms 差分速度的梯度第 99 百分位（與 id3 的 m_accel 相同，會低估尖峰）；
- ramp：起步後跳過前 3 ms 的轉子–負載耦合尖峰（軸孔 Ø5.4 對 Ø5 軸、PLA 轂的扭轉柔度），
  對 1 ms 差分速度在 [起步+3 ms, 首次達 0.9·指令] 做線性回歸 → 轉矩飽和段的斜率。
擬合 1/α = (J_b + 2n·J_coin)/τ（每個電流各一條）：斜率 → τ = 2·J_coin/斜率；截距 → J_b = J0 + J_part。
J_part 由 STEP 幾何 × 秤重（bench.load_inertia）；未給 --mass 時用 100% PLA 估計，J0 只是暫估。
"""
from __future__ import annotations

import argparse
import re
from pathlib import Path

import numpy as np

from . import metrics as M
from .load_inertia import STEP, geometry, model

G_CM2 = 1e-7  # g·cm² → kg·m²


def ramp_alpha(d, t1: float, cmd_rpm: int) -> float:
    tt, pp = M.window(d, t1, t1 + 0.2)
    v = np.diff(pp) / np.diff(tt) / M.CPR * 2 * np.pi * np.sign(cmd_rpm)
    tv = (tt[1:] + tt[:-1]) / 2
    on = np.nonzero(v > 3)[0]
    w = 0.9 * abs(cmd_rpm) * 2 * np.pi / 60
    if not len(on):
        return np.nan
    t_on = tv[on[0]]
    top = np.nonzero((v >= w) & (tv > t_on + 0.003))[0]
    m = (tv >= t_on + 0.003) & (tv <= (tv[top[0]] if len(top) else tv[-1]))
    return float(np.polyfit(tv[m], v[m], 1)[0]) if m.sum() >= 3 else np.nan


def accel_table(raw: Path, cap: int) -> dict:
    """{(n, ma): {"peak": [...], "ramp": [...]}}（rad/s²）"""
    out = {}
    for f in sorted(raw.glob("n*_vfoc_*__accel.json.gz"), key=lambda p: f"_r{cap}_" not in p.name):
        n, ma = map(int, re.match(r"n(\d+)_vfoc_(\d+)_", f.name).groups())
        if (n, ma) in out and out[(n, ma)]["ramp"]:  # 指定 cap 優先；斜坡太短（n=0 ）才退到其他 cap
            continue
        rows = [r for r in M.m_accel(M.load(f)) if r["acc"] == 0]
        d = M.load(f)
        ramp = [ramp_alpha(d, t1, int(fl[1])) for t1, _, fl in M.labeled(d, "acc:")]
        out[(n, ma)] = {"peak": [r["peak_rad_s2"] for r in rows], "ramp": [a for a in ramp if np.isfinite(a)]}
    return out


def fit(tab: dict, md: dict, metric: str) -> dict:
    res = {}
    for ma in sorted({ma for _, ma in tab}):
        ns = sorted(n for n, m in tab if m == ma and tab[(n, m)][metric])
        if sum(n > 0 for n in ns) >= 2:  # n=0 起步 ~5 ms 就到速、與耦合振盪同尺度，不在轉矩飽和段 → 有兩個以上加幣點就排除
            ns = [n for n in ns if n > 0]
        if len(ns) < 2:
            continue
        x = np.array([2 * n * md["J_coin"] for n in ns]) * G_CM2  # 加上的慣量 kg·m²
        y = np.array([1 / np.mean(tab[(n, ma)][metric]) for n in ns])
        slope, icpt = np.polyfit(x, y, 1)
        tau = 1 / slope
        jb = icpt * tau / G_CM2
        res[ma] = {"n": ns, "tau_Nm": tau, "J_b": jb, "J0": jb - md["J_part"],
                   "resid_pct": float(np.max(np.abs((np.polyval([slope, icpt], x) - y) / y)) * 100)}
    return res


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("root", type=Path)
    ap.add_argument("--mass", type=float)
    ap.add_argument("--cap", type=int, default=500)
    a = ap.parse_args()
    md = model(geometry(STEP), a.mass)
    tab = accel_table(a.root / "raw", a.cap)
    print(f"J_part {md['J_part']:.1f} g·cm²（零件 {md['part_g']:.2f} g{'，秤重' if a.mass else '，PLA 估計'}）、"
          f"J_coin {md['J_coin']:.1f}")
    print(" n   mA   α_peak(rad/s²)        α_ramp(rad/s²)")
    for (n, ma), v in sorted(tab.items()):
        p, t = np.array(v["peak"]), np.array(v["ramp"])
        print(f"{n:2d} {ma:5d}  {p.mean():8.0f} ±{p.std():5.0f}   {t.mean():8.0f} ±{t.std():5.0f}")
    for metric in ("ramp", "peak"):
        for ma, r in fit(tab, md, metric).items():
            print(f"fit[{metric}] {ma} mA n={r['n']}: τ = {r['tau_Nm']:.3f} N·m、J0+J_part = {r['J_b']:.0f}、"
                  f"J0 = {r['J0']:.0f} g·cm²、殘差 ≤{r['resid_pct']:.1f}%")


if __name__ == "__main__":
    main()
