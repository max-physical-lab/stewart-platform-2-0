"""彙整：raw/*.json.gz → summary.json + summary.md（表格）+ plots/（伺服量測圖：plots.py、plots2.py；trip/bus 圖不在此，由 bench.plots3／plots4 各自的 CLI 產生）。

用法：PYTHONPATH=. uv run python -m bench.report <results_dir>
"""
from __future__ import annotations

import json
import math
import sys
from pathlib import Path

import numpy as np

from . import metrics as M
from . import metrics2 as M2
from . import render

DISPATCH = [("latency", M.m_latency), ("static", M.m_static), ("steps", M.m_steps),
            ("repeat", M.m_repeat), ("speed_sweep", M.m_speed), ("accel", M.m_accel),
            ("coast_probe", lambda d: d["meta"]["notes"]), ("coast", M.m_coast), ("frame_offset", lambda d: d["meta"]["steps"]), ("track", M.m_track), ("commands", M2.m_commands),
            ("interrupt", M2.m_interrupt), ("slow", M2.m_slow),
            ("microstep_units", M2.m_microstep), ("min_current", M2.m_mincurrent)]


def analyze(raw_dir: Path):
    summary, docs = {}, {}
    for f in sorted(raw_dir.glob("*.json.gz")):
        block, test = f.name.removesuffix(".json.gz").split("__")
        d = M.load(f)
        docs[(block, test)] = d
        fn = next((fn for k, fn in DISPATCH if test.startswith(k)), None)
        if not fn:
            continue
        try:
            res = fn(d)
        except Exception as e:  # 單一測試分析失敗不影響其他
            res = {"error": repr(e)}
        summary.setdefault(block, {})[test] = {"cfg": d["cfg"], "meta": d["meta"], "result": res,
                                               "timeouts": len(d["timeouts"]), "errors": d["errors"]}
    return summary, docs


def clean(o):
    if isinstance(o, float):
        return None if math.isnan(o) or math.isinf(o) else round(o, 4)
    if isinstance(o, dict):
        return {k: clean(v) for k, v in o.items() if not str(k).startswith("_")}
    if isinstance(o, (list, tuple)):
        return [clean(v) for v in o]
    if isinstance(o, np.generic):
        return clean(o.item())
    return o


def med(rows, key, **flt):
    v = [r[key] for r in rows if all(r.get(k) == x for k, x in flt.items()) and r.get(key) is not None
         and not (isinstance(r[key], float) and math.isnan(r[key]))]
    return float(np.median(v)) if v else float("nan")


def fmt(x, nd=1):
    return "—" if x is None or (isinstance(x, float) and math.isnan(x)) else f"{x:.{nd}f}"


def tables(summary) -> str:
    out = ["# SERVO42D 量測摘要（自動產生，勿手改）", ""]
    out += ["## 步階響應（F5，acc=0，各尺寸 go 段中位數）", "",
            "| block | test | size° | dead ms | rise ms | overshoot % | settle ±0.5° ms | settle ±0.1° ms | final err ° | peak RPM |",
            "|---|---|---|---|---|---|---|---|---|---|"]
    for b, tests in summary.items():
        for t, r in tests.items():
            if not t.startswith("steps") or not isinstance(r["result"], list):
                continue
            rows = [x for x in r["result"] if x["phase"] == "go"]
            for size in sorted({x["nominal_deg"] for x in rows}):
                g = lambda k: med(rows, k, nominal_deg=size)  # noqa: B023 (called within this iteration)
                out.append(f"| {b} | {t} | {size:g} | {fmt(g('dead_ms'))} | {fmt(g('rise_ms'))} | {fmt(g('overshoot_pct'))} | "
                           f"{fmt(g('settle_0p5deg_ms'))} | {fmt(g('settle_0p1deg_ms'))} | {fmt(g('final_err_deg'), 3)} | {fmt(g('peak_rpm'), 0)} |")
    out += ["", "## 正弦追蹤（F5 串流 250 Hz）", "",
            "| block | test | f Hz | amp° | gain | phase° | eq. delay ms | rms err ° | peak err ° | 座標偏移 ° |", "|---|---|---|---|---|---|---|---|---|---|"]
    for b, tests in summary.items():
        for t, r in tests.items():
            if t.startswith("track") and isinstance(r["result"], list):
                for x in r["result"]:
                    out.append(f"| {b} | {t} | {x['freq_hz']:g} | {x['amp_deg']:g} | {x['gain']:.3f} | {x['phase_deg']:.1f} | "
                               f"{fmt(x['delay_ms'])} | {x['rms_err_deg']:.2f} | {x['peak_err_deg']:.2f} | {x['offset_deg']:.2f} |")
    out += ["", "## 速度掃描（F6，穩態）", "",
            "| block | cmd RPM | actual RPM | ratio | ripple sd 10ms | ripple sd 50ms | 主振盪 Hz | 振幅 RPM | 每圈次數 |",
            "|---|---|---|---|---|---|---|---|---|"]
    for b, tests in summary.items():
        r = tests.get("speed_sweep")
        if r and isinstance(r["result"], list):
            for x in r["result"]:
                out.append(f"| {b} | {x['cmd_rpm']} | {x['mean_rpm']:.1f} | {x['ratio']:.4f} | {x['ripple_sd_rpm']:.2f} | "
                           f"{x['ripple50_sd_rpm']:.2f} | {x['osc_hz']:.1f} | {x['osc_amp_rpm']:.1f} | {fmt(x['osc_per_rev'], 2)} |")
    out += ["", "## 加速（F6 由靜止）", "",
            "| block | cmd RPM | acc | nominal RPM/s | mean RPM/s (0→90%) | peak rad/s² | t90 ms | speed overshoot % |",
            "|---|---|---|---|---|---|---|---|"]
    for b, tests in summary.items():
        r = tests.get("accel")
        if r and isinstance(r["result"], list):
            for x in r["result"]:
                out.append(f"| {b} | {x['cmd_rpm']} | {x['acc']} | {fmt(x['nominal_rpm_per_s'], 0)} | {fmt(x['mean_rpm_per_s'], 0)} | "
                           f"{fmt(x['peak_rad_s2'], 0)} | {fmt(x['t90_ms'])} | {fmt(x['speed_overshoot_pct'])} |")
    out += ["", "## 重複定位（兩側逼近；已扣除整體座標偏移）", "", "| block | target° | range counts | sd counts | mean err ° | hysteresis counts |",
            "|---|---|---|---|---|---|"]
    for b, tests in summary.items():
        r = tests.get("repeat")
        if r and isinstance(r["result"], dict):
            for tgt, x in r["result"].items():
                if tgt.startswith("_"):
                    continue
                out.append(f"| {b} | {tgt} | {x['range_counts']:.1f} | {x['sd_counts']:.2f} | {x['mean_err_deg']:.3f} | {x['hysteresis_counts']:.1f} |")
    out += ["", "## 靜止（2 s）", "", "| block | sd counts | p-p counts | dominant Hz |", "|---|---|---|---|"]
    for b, tests in summary.items():
        r = tests.get("static")
        if r and isinstance(r["result"], dict):
            x = r["result"]
            out.append(f"| {b} | {x['sd_counts']:.2f} | {x['pp_counts']:.0f} | {fmt(x.get('dominant_hz'), 2)} |")
    out += ["", "## 指令比較（90° 去回，終點誤差°）", "", "| block | test | cmd | n | mean err ° | max |err| ° | move ms |", "|---|---|---|---|---|---|---|"]
    for b, tests in summary.items():
        for t, r in tests.items():
            if t.startswith("commands") and isinstance(r["result"], list):
                for c in dict.fromkeys(x["cmd"] for x in r["result"]):
                    e = [x["err_deg"] for x in r["result"] if x["cmd"] == c]
                    mv = med(r["result"], "move_ms", cmd=c)
                    out.append(f"| {b} | {t} | {c} | {len(e)} | {np.mean(e):.3f} | {np.max(np.abs(e)):.3f} | {fmt(mv, 0)} |")
    out += ["", "## 中途改指令（go 後 0.3 s 送 back）", "", "| block | cmd | peak rev | end rev | 接受 back |", "|---|---|---|---|---|"]
    for b, tests in summary.items():
        r = tests.get("interrupt")
        if r and isinstance(r["result"], list):
            for x in r["result"]:
                out.append(f"| {b} | {x['cmd']} | {x['peak_rev']:.2f} | {x['end_rev']:.2f} | {'是' if x['accepted_back'] else '否（忽略）'} |")
    out += ["", "## 滑行（失能後自由減速；dω/dt = −(c + b·ω)）", "", "| block | from RPM | c rad/s² | b 1/s | stop ms | stop angle ° |", "|---|---|---|---|---|---|"]
    for b, tests in summary.items():
        for t, r in tests.items():
            if not (t.startswith("coast") and t != "coast_probe" and isinstance(r["result"], list)):
                continue
            for x in r["result"]:
                if not x.get("coasted"):
                    out.append(f"| {b}/{t} ({r['meta'].get('method', 'F3 disable')}) | {x['from_rpm']} | "
                               f"未滑行：指令被忽略，轉速維持 {x['held_rpm']:.0f} RPM | — | — | — |")
                    continue
                out.append(f"| {b}/{t} ({r['meta'].get('method', 'F3 disable')}) | {x['from_rpm']} | {x['coulomb_rad_s2']:.1f} | {x['viscous_per_s']:.3f} | {x['stop_ms']:.0f} | {x['stop_angle_deg']:.0f} |")
    out += ["", "## 低速勻速（漣波與非線性）", "", "| block | test | dir | RPM | ripple sd RPM (50 ms) | residual p-p ° | top harmonics (per rev: amp°) |",
            "|---|---|---|---|---|---|---|"]
    for b, tests in summary.items():
        for t, r in tests.items():
            if t.startswith("slow") and isinstance(r["result"], dict):
                for dr, x in r["result"].items():
                    if not isinstance(x, dict):
                        continue
                    h = ", ".join(f"{z['per_rev']}:{z['amp_deg']:.3f}" for z in x["top_harmonics"][:4])
                    out.append(f"| {b} | {t} | {dr} | {x['rpm_mean']:.2f} | {fmt(x['ripple_sd_rpm_50ms'], 2)} | {x['residual_pp_deg']:.3f} | {h} |")
    out += ["", "## 細分 vs 脈衝當量與轉速（FD 3200 脈衝、speed=60）", "",
            "| block | microstep | dir | 位移 rev | 脈衝/圈 | 平均 RPM |", "|---|---|---|---|---|---|"]
    for b, tests in summary.items():
        r = tests.get("microstep_units")
        if r and isinstance(r["result"], list):
            for x in r["result"]:
                out.append(f"| {b} | {x['microstep']} | {x['dir']} | {x['disp_rev']:+.4f} | {fmt(x['pulses_per_rev'], 0)} | {fmt(x['mean_rpm'])} |")
    out += ["", "## 電流上限 vs 可維持轉速（F6；停止狀態設定電流）", ""]
    for b, tests in summary.items():
        r = tests.get("min_current")
        if r and isinstance(r["result"], list):
            mas = sorted({x["ma"] for x in r["result"]})
            cmds = sorted({x["cmd_rpm"] for x in r["result"]})
            out += [f"**{b}**（列=指令 RPM，欄=電流 mA，值=實際 RPM）", "",
                    "| cmd \\ mA | " + " | ".join(map(str, mas)) + " |", "|---" * (len(mas) + 1) + "|"]
            for c in cmds:
                vals = {x["ma"]: x["rpm"] for x in r["result"] if x["cmd_rpm"] == c}
                out.append(f"| {c} | " + " | ".join(f"{vals.get(m, float('nan')):.0f}" for m in mas) + " |")
            out.append("")
    for b, tests in summary.items():
        for t in ("frame_offset", "coast_probe"):
            r = tests.get(t)
            if r and isinstance(r["result"], list):
                out += ["", f"## {t}（{b}）", "", "```", *[json.dumps(x, ensure_ascii=False) for x in r["result"]], "```"]
    out += ["", "## 通訊往返（請求→回覆，µs）", "", "| block | code | n | min | med | p95 | max |", "|---|---|---|---|---|---|---|"]
    for b, tests in summary.items():
        r = tests.get("latency")
        if r and isinstance(r["result"], dict):
            for c, x in r["result"].items():
                if x:
                    out.append(f"| {b} | {c} | {x['n']} | {x['min']:.0f} | {x['med']:.0f} | {x['p95']:.0f} | {x['max']:.0f} |")
    return "\n".join(out) + "\n"


def main(results: str):
    root = Path(results)
    summary, docs = analyze(root / "raw")
    (root / "summary.json").write_text(json.dumps(clean(summary), ensure_ascii=False, indent=1))
    (root / "summary.md").write_text(tables(summary))
    (root / "plots").mkdir(exist_ok=True)
    render.render_all(summary, docs, root / "plots")
    print(f"blocks={len(summary)} tests={sum(len(v) for v in summary.values())}")


if __name__ == "__main__":
    main(sys.argv[1])
