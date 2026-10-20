"""伺服模型的負載驗證與轉矩單位重擬：PYTHONPATH=. uv run python -m bench.load_fit

1. 樣本外：mech/servo_fit.py 的空載參數（加速度單位、速度環純 P）在 n = 0/2/4 負載步階上的誤差，
   J0 = 實測 vs 假設。
2. 新結構（轉矩單位、速度環 PI、電壓限制）：負載步階的振盪頻率 ∝ 1/√J（n=2 ≈16 Hz、n=4 ≈12 Hz），
   且 acc=0 起步速度超越 ~50%（積分飽和）→ 速度環是固定轉矩增益的 PI：
       w_ref = clip(KP·(r − θ), ±v)
       e     = w_ref − ω；I += e·dt
       τ     = clip(KVP·e + KVI·I, ±τ_lim(ω))，τ_lim = min(τ_max, P/|ω|)（加速 P_acc、減速 P_brk）
       ω̇     = τ / J，J = J0 + J_load
   P_acc、P_brk 取自 τ(ω) 實測（n4_tw_*：加速 0.185 N·m@766 RPM、0.110@1243 → ≈14.5 W；
   減速 0.335@854、0.243@1239 → ≈31 W）。在空載 id3 + 負載 n=0/2/4 的步階上聯合擬合；J0 固定為實測 129（J0 放開時擬合會落到 80，用來吸收結構誤差）。
"""
from __future__ import annotations

import json
from pathlib import Path

import numpy as np
from scipy.optimize import least_squares

from bench import metrics as M
from mech import servo_fit as SF

ROOT = Path(__file__).resolve().parent.parent
RES = ROOT / "bench" / "results" / "2026-10-17-servo42d-load"
OUT = RES / "servo_pi_fit.json"
J_B = 293.0  # g·cm²，J0 + 零件（bench.load_report：1 A 三點共線）
J_PART, J_COIN = 164.1, 193.8  # 零件秤重 10.0 g；拾圓 7.5 g @ 50 mm
J0_MEAS, J0_ASSUMED = J_B - J_PART, 54.0
P_ACC, P_BRK = 14.5, 31.0  # W
G = 1e-7  # g·cm² → kg·m²
NAMES = ("td", "kp", "kvp", "kvi", "tmax", "imax")  # imax：積分項上限 |KVI·I| ≤ imax（N·m）


def j_load(n: int | None) -> float:
    """n = None：空載（只有轉子）；否則零件 + 2n 枚硬幣（g·cm²）。"""
    return 0.0 if n is None else J_PART + 2 * n * J_COIN


def segs(n: int) -> list[dict]:
    return SF.segments(M.load(RES / "raw" / f"n{n}_vfoc_3000_r500__steps.json.gz"))


def sim_pi(p: dict, cmd, t_end: float, jl: float):
    """單一 F5（acc=0）步階，DT 網格；回傳 t、θ。"""
    _, v, _, tgt = cmd
    J = (p.get("j0", J0_MEAS) + jl) * G
    n = int(t_end / SF.DT) + 1
    th = om = integ = 0.0
    out = np.empty(n)
    k_on = int(round(p["td"] / SF.DT))
    for i in range(n):
        r = tgt if i >= k_on else 0.0
        w = min(max(p["kp"] * (r - th), -v), v)
        e = w - om
        ilim = p["imax"] / p["kvi"]
        integ = min(max(integ + e * SF.DT, -ilim), ilim)
        tau = p["kvp"] * e + p["kvi"] * integ
        lim = min(p["tmax"], (P_ACC if tau * om > 0 else P_BRK) / max(abs(om), 1e-6))
        tau = min(max(tau, -lim), lim)
        om += tau / J * SF.DT
        th += om * SF.DT
        out[i] = th
    return np.arange(n) * SF.DT, out


def rel_err(model_fn, ss: list[dict]) -> np.ndarray:
    r = []
    for s in ss:
        t, th = model_fn(s)
        r.append((np.interp(s["t"], t, th) - s["p"]) / max(s["size"], 2 * np.pi / 180))
    return np.concatenate(r)


def rms(x) -> float:
    return float(np.sqrt(np.mean(np.asarray(x) ** 2)))


def legacy(p0: dict, n: int | None, j0: float):
    jr = (j0 + j_load(n)) / j0
    return lambda s: SF.simulate(p0, [s["cmd"]], s["t"][-1] + 0.003 + SF.DT, 0.0, jr)[:2]


def pi(p: dict, n: int | None):
    return lambda s: sim_pi(p, s["cmd"], s["t"][-1] + 0.003 + SF.DT, j_load(n))


def main() -> None:
    p0 = json.loads((ROOT / "web" / "assets" / "servo.json").read_text())["params"]
    data: dict[int | None, list[dict]] = {None: [s for s in SF.load_segs(SF.FIT) if s["cmd"][2] == np.inf]}
    data.update({n: segs(n) for n in (0, 2, 4)})
    lbl = {None: "空載轉子", 0: "n=0", 2: "n=2", 4: "n=4"}

    print("1) 現行模型（空載擬合，不重擬）：")
    for n, ss in data.items():
        print(f"   {lbl[n]:6s} J={J0_MEAS + j_load(n):6.0f}  RMS  J0=129: {rms(rel_err(legacy(p0, n, J0_MEAS), ss)):.3f}"
              f"   J0=54: {rms(rel_err(legacy(p0, n, J0_ASSUMED), ss)):.3f}")

    def res(x):
        p = dict(zip(NAMES, np.exp(x)))
        return np.concatenate([rel_err(pi(p, n), ss) for n, ss in data.items()])

    x0 = np.log([p0["td"], 277.6, 0.18, 2.8, 0.39, 0.2])
    sol = least_squares(res, x0, diff_step=1e-3, max_nfev=200)
    p = dict(zip(NAMES, map(float, np.exp(sol.x))), j0=J0_MEAS)
    print("\n2) 轉矩單位 PI 模型（聯合擬合）：", {k: round(v, 5) for k, v in p.items()})
    per = {lbl[n]: rms(rel_err(pi(p, n), ss)) for n, ss in data.items()}
    for k, v in per.items():
        print(f"   {k:6s} RMS {v:.3f}")
    OUT.write_text(json.dumps({"model": (__doc__ or "").split("\n\n")[1], "params": p, "p_acc_W": P_ACC,
                               "p_brk_W": P_BRK, "rms_rel": per, "j_b_load_report": J_B}, indent=1))
    print(f"→ {OUT.relative_to(ROOT)}")


if __name__ == "__main__":
    main()
