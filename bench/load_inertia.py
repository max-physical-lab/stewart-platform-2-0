"""列印負載（兩端硬幣杯）對馬達軸的轉動慣量、所需轉矩 τ(n) 與風阻 τ_air(ω)。

    PYTHONPATH=. uv run python -m bench.load_inertia [step] [--mass 秤重g] [--alpha rad/s²]

沿用分身 pipeline：`twin.step_parts` 讀 STEP、`twin.features.cylinder_axes` 找軸線（最小半徑的孔 = 軸孔），
OCCT 體積分求慣量。PLA 實際密度依填充而變，所以慣量用「迴轉半徑² × 秤重」，不依賴密度假設。
硬幣：新臺幣拾圓 Ø26 mm、7.5 g（中央銀行），平躺在杯內 → 自身軸平行馬達軸，J = m(R²/2 + d²)。
"""

from __future__ import annotations

import argparse
from pathlib import Path

import numpy as np
from OCP.BRepGProp import BRepGProp
from OCP.GProp import GProp_GProps
from build123d import GeomType

from twin.features import cylinder_axes
from twin.step_parts import load_parts

STEP = Path(__file__).parent / "load" / "motor_test.step"
COIN_G, COIN_R_MM = 7.5, 13.0
PLA_RHO = 1.24  # g/cm³，100% 填充；秤重後以 --mass 取代
J0_MEAS = 128.0  # g·cm²，轉子慣量（L2 實測，零件均勻密度；範圍 80–165；mech/servo_bench.py 從原始數據算）
MIN_BORE_R = 1.5  # mm：更小的圓柱面是圓角
AIR_RHO = 1.20  # kg/m³（25 °C）
CD_CUP = 0.8  # 短圓柱（高/徑 ≈ 0.46）橫向流，文獻約 0.6–1.2
CD_ARM = 1.2  # 鈍邊平板以厚度迎風，含兩面摩擦（摩擦約佔 30%）


def geometry(step: Path) -> dict:
    """單一實體：軸線 = 半徑最小的孔（排除 <1.5 mm 的圓角）；杯 = 平行於軸、半徑最大的兩個圓柱軸。"""
    (part,) = load_parts(step)
    axes = cylinder_axes(part.solid)
    a = axes[0]["dir"]
    par = [g for g in axes if np.linalg.norm(np.cross(g["dir"], a)) < 1e-6 and g["radii"][0] >= MIN_BORE_R]
    shaft = min(par, key=lambda g: g["radii"][0])
    cups = sorted(par, key=lambda g: -g["radii"][0])[:2]

    def dist(p):  # 點到軸線的距離
        v = p - shaft["foot"]
        return float(np.linalg.norm(v - v.dot(a) * a))

    def span(faces):  # 沿軸向的範圍 (mm)
        t = [float(np.dot(_xyz(v), a)) for f in faces for v in f.vertices()]
        return max(t) - min(t)

    cup_r = cups[0]["radii"]
    cup_faces = [
        f
        for f in part.solid.faces()
        if f.geom_type == GeomType.CYLINDER and f.radius is not None and round(f.radius, 3) == cup_r[0]
    ]
    g = GProp_GProps()
    BRepGProp.VolumeProperties_s(part.solid.wrapped, g)
    c = g.CentreOfMass()
    com = np.array([c.X(), c.Y(), c.Z()])
    m = g.MatrixOfInertia()
    i_com = np.array([[m.Value(i, j) for j in (1, 2, 3)] for i in (1, 2, 3)])
    i_axis = float(a @ i_com @ a) + g.Mass() * dist(com) ** 2  # mm⁵（密度 1），平行軸定理
    return {
        "volume_mm3": g.Mass(),
        "rg2_cm2": i_axis / g.Mass() / 100,
        "com_offset_mm": dist(com),
        "bore_mm": 2 * shaft["radii"][0],
        "cup_d_mm": [dist(cp["foot"]) for cp in cups],
        "cup_bore_mm": [2 * cp["radii"][0] for cp in cups],
        # 風阻用：杯外半徑、杯高、平板厚（總軸向長 − 杯高）、轂外半徑
        "cup_ro_mm": cup_r[-1],
        "cup_h_mm": span(cup_faces),
        "plate_t_mm": span(part.solid.faces()) - span(cup_faces),
        "hub_r_mm": shaft["radii"][-1],
    }


def _xyz(v) -> np.ndarray:
    return np.array([v.X, v.Y, v.Z])


def aero_k(geo: dict, cd_cup: float = CD_CUP, cd_arm: float = CD_ARM) -> dict:
    """風阻轉矩 τ_air = k·ω²（片條理論：每段迎風面積 dA 在半徑 r 的轉矩 ½ρC_d (ωr)² r dA）。
    杯 = 短圓柱橫向迎風（高 h、徑向 d±R）；臂 = 平板以厚度邊迎風（轂到杯內緣）。
    靜止空氣、不計空氣被帶著轉（→ 上界）；杯內硬幣不增加迎風面積（疊高 ≤ 杯高時）。"""
    mm = 1e-3
    d = float(np.mean(geo["cup_d_mm"])) * mm
    R, h = geo["cup_ro_mm"] * mm, geo["cup_h_mm"] * mm
    r1, r2, t = geo["hub_r_mm"] * mm, d - R, geo["plate_t_mm"] * mm
    k_cup = 2 * 0.5 * AIR_RHO * cd_cup * h * ((d + R) ** 4 - (d - R) ** 4) / 4
    k_arm = 2 * 0.5 * AIR_RHO * cd_arm * t * (r2**4 - r1**4) / 4
    return {"k_cup": k_cup, "k_arm": k_arm, "k": k_cup + k_arm}


def model(geo: dict, mass_g: float | None, j0: float = J0_MEAS) -> dict:
    m = mass_g if mass_g is not None else geo["volume_mm3"] / 1000 * PLA_RHO
    d = float(np.mean(geo["cup_d_mm"])) / 10  # cm
    j_coin = COIN_G * ((COIN_R_MM / 10) ** 2 / 2 + d**2)
    return {"part_g": m, "J_part": geo["rg2_cm2"] * m, "J_coin": j_coin, "J0": j0, "d_cm": d}


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("step", nargs="?", type=Path, default=STEP)
    ap.add_argument("--mass", type=float, help="秤重 (g)；預設以 PLA 1.24 g/cm³ 估")
    ap.add_argument("--alpha", type=float, default=1.0e4, help="角加速度 rad/s²（表格用）")
    a = ap.parse_args()
    geo = geometry(a.step)
    md = model(geo, a.mass)
    print(
        f"體積 {geo['volume_mm3']:.1f} mm³、迴轉半徑² {geo['rg2_cm2']:.3f} cm²、質心偏軸 {geo['com_offset_mm']:.3f} mm"
    )
    print(
        f"軸孔 Ø{geo['bore_mm']:.2f}、杯距軸 {', '.join(f'{d:.2f}' for d in geo['cup_d_mm'])} mm、杯內徑 {', '.join(f'Ø{b:.2f}' for b in geo['cup_bore_mm'])}"
    )
    print(
        f"零件 {md['part_g']:.2f} g → J_part {md['J_part']:.1f} g·cm²；每枚硬幣 J_coin {md['J_coin']:.1f} g·cm²；J0 {md['J0']:.0f}（實測）"
    )
    jb = md["J0"] + md["J_part"]
    print(f"J(n) = {jb:.1f} + {2 * md['J_coin']:.1f}·n  g·cm²   τ(n) = J(n)·α·1e-7 N·m")
    print(f"\n n  總幣  J(g·cm²)  τ@α={a.alpha:.0f}(N·m)")
    for n in range(0, 8):
        j = jb + 2 * n * md["J_coin"]
        print(f"{n:2d} {2 * n:4d} {j:9.1f} {j * a.alpha * 1e-7:10.4f}")
    ak = aero_k(geo)
    lo, hi = aero_k(geo, 0.6, 1.0)["k"], aero_k(geo, 1.2, 1.5)["k"]
    print(
        f"\n風阻 τ_air = k·ω²：k = {ak['k']:.3e} N·m·s²（杯 {ak['k_cup']:.2e}、臂 {ak['k_arm']:.2e}；"
        f"C_d 範圍 → {lo:.2e}…{hi:.2e}）；杯高 {geo['cup_h_mm']:.1f}、杯外徑 Ø{2 * geo['cup_ro_mm']:.1f}、"
        f"板厚 {geo['plate_t_mm']:.1f} mm；與 n 無關"
    )
    print(" RPM   τ_air(mN·m)  範圍         功率(W)")
    for rpm in (300, 1000, 1500, 2000, 3000):
        w = rpm * 2 * np.pi / 60
        print(
            f"{rpm:5d} {ak['k'] * w * w * 1e3:9.3f}   {lo * w * w * 1e3:.2f}–{hi * w * w * 1e3:.2f}   {ak['k'] * w**3:8.3f}"
        )


if __name__ == "__main__":
    main()
