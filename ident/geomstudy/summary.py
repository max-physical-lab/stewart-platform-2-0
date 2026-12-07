"""The doc's tables (docs/geometric-identification.md), printed as markdown from the study's JSON files and the frozen records only:
a number in the doc is a number here."""

from __future__ import annotations

import json
from collections import Counter
from pathlib import Path

import numpy as np

from . import DATA
from . import data as D

BINS = {  # the error map's bins (doc §4.4): the worst leg's |crank error| per still against the pose
    "rxy mm": (lambda r, h: float(np.hypot(r["pose"][0], r["pose"][1])), (0, 10, 20, 30, 40, 60)),
    "tilt deg": (lambda r, h: float(np.hypot(r["pose"][3], r["pose"][4])), (0, 3, 6, 9, 12, 15, 25)),
    "abs(z - home) mm": (lambda r, h: abs(r["pose"][2] - h[2]), (0, 10, 20, 30, 50)),
    "abs(yaw) deg": (lambda r, h: abs(r["pose"][5]), (0, 10, 20, 35)),
    "min abs(load)": (lambda r, h: float(np.min(np.abs(r["load"]))), (0, 6, 10, 15, 20, 40)),
}


def _f(x, d: int = 2) -> str:
    return "—" if x is None else f"{x:.{d}f}"


def _p(card: dict, key: str, i: int, d: int = 2) -> str:
    return _f((card.get(key) or [None] * 3)[i], d)


def records(data: Path) -> str:
    out = ["| 錄製 | 開始 | 種子 | ρ | train／test／home | 結束 |", "|---|---|---|---|---|---|"]
    for d in sorted((data / "records").glob("geom-*")):
        lines = [json.loads(x) for x in (d / "stills.jsonl").read_text().splitlines() if x.strip()]
        h, n = lines[0]["header"], Counter(r.get("tag") for r in lines[1:])
        end = json.loads((d / "link.json").read_text())["ended"] if (d / "link.json").exists() else "(no link.json)"
        out.append(
            f"| {d.name} | {h.get('at', '')[11:16]} | {h.get('seed')} | {h.get('rho') or '—'} | "
            f"{n.get('train', 0)}／{n.get('test', 0)}／{n.get('home', 0)} | {end[:90]} |"
        )
    return "\n".join(out)


def models(data: Path) -> str:
    docs = [("B@all", D.read("main", data))] + [(p.stem, json.loads(p.read_text())) for p in sorted((data / "study" / "variants").glob("*.json"))]
    out = [
        "| 擬合 | 自由區塊 | 留出 n | 曲柄 p95 ° | 尖端 p50／p95／max mm | 區域 ρ（尖端 p95 mm） | 離 CAD mm | px | 代價 |",
        "|---|---|---|---|---|---|---|---|---|",
    ]
    for name, s in docs:
        h, reg = s["held_out"], s["region"]
        rc = reg["cards"].get(str(reg["rho"])) or {}
        free = ", ".join(b.split(".")[1] for b in s["free"]) + "".join(f"（{k} 先驗 ×{np.round(v, 3).tolist()}）" for k, v in s["widen"].items())
        out.append(
            f"| {name} | {free} | {h.get('n')} | {_p(h, 'crank_deg', 1)} | {_p(h, 'tip_mm', 0)}／{_p(h, 'tip_mm', 1)}／{_p(h, 'tip_mm', 2)} | "
            f"{reg['rho'] if reg['rho'] is not None else '無'}（{_p(rc, 'tip_mm', 1)}） | {_f(s['cad']['max_mm'], 1)} | "
            f"{_f(s['px_rms'].get('board'), 3)} | {s['cost']:.0f} |"
        )
    return "\n".join(out)


def region(m: dict) -> str:
    out = ["| 區域 | 留出 n | 曲柄 p95 ° | 尖端 p50／p95／max mm | 平台 p95 mm、° |", "|---|---|---|---|---|"]
    for k, c in [*m["region"]["cards"].items(), ("全部留出", m["held_out"])]:
        name = k if k == "全部留出" else f"ρ ≤ {k}" + ("（接受）" if float(k) == m["region"]["rho"] else "")
        out.append(
            f"| {name} | {c.get('n', 0)} | {_p(c, 'crank_deg', 1)} | {_p(c, 'tip_mm', 0)}／{_p(c, 'tip_mm', 1)}／{_p(c, 'tip_mm', 2)} | "
            f"{_p(c, 'plate_mm', 1)}、{_p(c, 'plate_deg', 1)} |"
        )
    return "\n".join(out)


def legs(m: dict) -> str:
    h = m["held_out"]
    out = ["| 腿 | 零點 ° | 背隙 β ° | 背隙兩側看到（train 張） | 留出 rms ° |", "|---|---|---|---|---|"]
    for i in range(6):
        out.append(f"| {i} | {m['zero_deg'][i]:+.2f} | {m['lash_deg'][i]:.2f} | {h['lash_seen'][i]} | {h['leg_rms_deg'][i]:.2f} |")
    return "\n".join(out)


def bins(m: dict) -> str:
    from space.scene import home_pose

    home = home_pose()
    rows = [r for r in m["rows"] if "pose" in r and r["tag"] in ("train", "test", "home")]
    out = ["| 依 | 分箱 | n | 最差腿 \\|e\\| 中位 ° | p90 ° |", "|---|---|---|---|---|"]
    for name, (f, edges) in BINS.items():
        v = np.array([f(r, home) for r in rows])
        e = np.array([np.max(np.abs(r["e_deg"])) for r in rows])
        for a, b in zip(edges[:-1], edges[1:], strict=True):
            sel = (v >= a) & (v < b)
            if sel.any():
                out.append(f"| {name} | {a}–{b} | {int(sel.sum())} | {np.median(e[sel]):.2f} | {np.percentile(e[sel], 90):.2f} |")
    return "\n".join(out)


def noise(m: dict, rep: dict) -> str:
    rows = [r for r in m["rows"] if "sd_vis_deg" in r and r["tag"] != "scan"]
    sd = np.array([r["sd_vis_deg"] for r in rows]).ravel()
    out = [
        f"相機雜訊傳到曲柄角（J C Jᵀ，{len(rows)} 張）：中位 {np.median(sd):.3f}°、p95 {np.percentile(sd, 95):.3f}°",
        "",
        "| 重複 | n | 每腿標準差 ° | 每腿全距 ° |",
        "|---|---|---|---|",
    ]
    for rec in sorted({r["rec"] for r in rows}):
        E = np.array([r["e_deg"] for r in rows if r["rec"] == rec and r["tag"] == "home"])
        if len(E) >= 2:
            out.append(f"| {rec} home | {len(E)} | {np.round(E.std(0, ddof=1), 3).tolist()} | {np.round(np.ptp(E, 0), 3).tolist()} |")
    for tag, c in rep["poses"].items():
        out.append(f"| rep-1201 {tag} | {c['n']} | {c['sd_deg']} | {c['range_deg']} |")
    return "\n".join(out)


def load(ld: dict) -> str:
    out = [
        f"質量（CAD）：平台 {ld['plate_kg']} kg、每腿 {ld['leg_kg']} kg",
        "",
        "| 姿態 | n | 同側 | 不同側 | 不同側處 \\|g\\| 最大 N·m | \\|g\\| 中位 N·m |",
        "|---|---|---|---|---|---|",
    ]
    for k in ("stills", "box"):
        c = ld[k]
        out.append(f"| {k} | {c['poses']} | {100 * c['agree']:.1f} % | {c['differ']} | {c['differ_g_max_Nm']} | {c['g_abs_median_Nm']} |")
    out.append(f"\n每腿重力轉矩範圍（stills，N·m）：{ld['stills']['g_range_Nm']}")
    return "\n".join(out)


def gauge(m: dict, data: Path) -> str:
    docs = [("B@all", m)] + [(p.stem, json.loads(p.read_text())) for p in sorted((data / "study" / "variants").glob("*@all.json"))]
    out = [
        "| 擬合 | 起點 | 結束（status、nfev） | 代價 | px | 全部留出尖端 p95 mm | 相機相對起點移動（mm、°） | 主機的 home 實際在（mm、°） | 背隙 ° |",
        "|---|---|---|---|---|---|---|---|---|",
    ]
    for name, s in docs:
        out.append(
            f"| {name} | {s.get('start', 'store')} | {s['status']}、{s['nfev']} | {s['cost']:.0f} | {s['px_rms']['board']:.3f} | "
            f"{_p(s['held_out'], 'tip_mm', 1)} | {s['gauge']['camera']} | {s['gauge']['home_moves']} | {np.round(s['lash_deg'], 2).tolist()} |"
        )
    return "\n".join(out)


def anchor(a: dict) -> str:
    o, r = a["offset"], a["rods"]
    out = ["| 每張靜照的差（x y z mm、roll pitch yaw °） | n | 平均 | sd | 扣掉對姿態的線性項後的 sd |", "|---|---|---|---|---|"]
    for name, c in (
        ("相機的位姿 − 編碼器 FK，store 的相機", o["before"]),
        ("舊桿長的 FK − CAD 的 FK，同一組編碼器", r["stills"]),
        ("相機的位姿 − 編碼器 FK，重新錨定的相機", o["after"]),
    ):
        out.append(f"| {name} | {c['n']} | {c['mean']} | {c['sd']} | {c['sd_pose_linear']} |")
    out += [
        "",
        f"舊桿長（`board.model.rod_mm`，相對 CAD）：{r['rod_mm']} mm；它們在 home 讓平台位於 {r['home']}（mm、°）。",
        f"重新錨定：相機移動 {a['moved']}（eye mm、turn °），加權差的 rms 各迭代 {a['refit_rms']}。",
        "",
        "| 相機（零點照 store、無背隙項） | train 尖端 p50／p95／max mm | test 尖端 p50／p95／max mm | test 平板 p95 mm、° | 區域 ρ |",
        "|---|---|---|---|---|",
    ]
    for name, c in (("store", a["cards"]["before"]), ("重新錨定", a["cards"]["after"])):
        t, h = c["train"], c["test"]
        out.append(
            f"| {name} | {_p(t, 'tip_mm', 0)}／{_p(t, 'tip_mm', 1)}／{_p(t, 'tip_mm', 2)} | "
            f"{_p(h, 'tip_mm', 0)}／{_p(h, 'tip_mm', 1)}／{_p(h, 'tip_mm', 2)} | {_p(h, 'plate_mm', 1)}、{_p(h, 'plate_deg', 1)} | "
            f"{c['region']['rho'] if c['region']['rho'] is not None else '無'} |"
        )
    return "\n".join(out)


JUMP_LOAD = 6.0  # a scan step counts to a side when its leg's |load| is at least this (geomfit REGION_LOAD: clear of the change)


def scan(m: dict) -> str:
    rows = [r for r in m["rows"] if r["tag"] == "scan" and r["scan"] and "pose" in r]
    out = ["| 掃描 | 腿 | s | 負載 | 誤差（無背隙項）° |", "|---|---|---|---|---|"]
    for r in rows:
        out.append(f"| {r['scan']} | {r['leg']} | {r['s']:.3f} | {r['load'][r['leg']]:+.1f} | {r['e_geo_deg'][r['leg']]:+.2f} |")
    out += [
        "",
        f"每條掃描的跳變（與零點、相機的常數偏移無關）：負載 ≥ +{JUMP_LOAD:g} 那側的平均誤差減去 ≤ −{JUMP_LOAD:g} 那側的（°，括號是各側的 n 與 sd）。",
        "",
        "| 掃描 | 腿 | 正側 | 負側 | 跳變 ° | 主擬合的 β ° |",
        "|---|---|---|---|---|---|",
    ]
    for sc, leg in sorted({(r["scan"], r["leg"]) for r in rows}):
        sel = [r for r in rows if r["scan"] == sc and r["leg"] == leg]
        side = {k: np.array([r["e_geo_deg"][leg] for r in sel if k * r["load"][leg] >= JUMP_LOAD]) for k in (1, -1)}
        txt = {k: f"{v.mean():+.2f}（{len(v)}、{v.std():.2f}）" if len(v) else "—" for k, v in side.items()}
        jump = f"{side[1].mean() - side[-1].mean():.2f}" if len(side[1]) and len(side[-1]) else "—"
        out.append(f"| {sc} | {leg} | {txt[1]} | {txt[-1]} | {jump} | {m['lash_deg'][leg]:.2f} |")
    return "\n".join(out)


def vision(m: dict) -> str:
    from host.sense.lens import NAMES  # lazy: defers cv2

    L = dict(zip(NAMES, m["values"]["board"]["lens"], strict=True))
    return (
        f"鏡頭修正（相對手持標定）：fx {100 * L['fx']:+.2f} %、fy {100 * L['fy']:+.2f} %、cx {L['cx']:+.1f} px、cy {L['cy']:+.1f} px；"
        f"k1 {L['k1']:+.3f}、k2 {L['k2']:+.3f}；像素殘差 {m['px_rms']['board']:.3f} px；相機相對 store 移動 {m['gauge']['camera']}（mm、°）"
    )


def pilot(p: dict) -> str:
    return (
        f"前導 {p['train']} train／{p['test']} test：留出像素誤差 {p['held_px_before']['board']:.3f} → {p['held_px_after']['board']:.3f} px"
        f"（只擬合鏡頭與板子角點，姿態自由；train {p['train_px_after']['board']:.3f} px）"
    )


def parts(data: Path = DATA) -> dict[str, str]:
    """The doc's blocks by key (docs/geometric-identification.md: <!-- geomstudy:KEY --> ... <!-- /geomstudy:KEY -->)."""
    from .jumps import summary as jumps_table  # (here: the light steps do not load the IK at import)  # lazy: defers numba/scipy

    m = D.read("main", data)
    return {
        "records": records(data),
        "models": models(data),
        "region": region(m),
        "legs": legs(m),
        "bins": bins(m),
        "noise": noise(m, D.read("rep", data)),
        "load": load(D.read("load", data)),
        "vision": vision(m),
        "gauge": gauge(m, data),
        "anchor": anchor(D.read("anchor", data)),
        "scan": scan(m),
        "jumps": jumps_table(D.read("jumps", data)),
        "pilot": pilot(D.read("pilot", data)),
    }


def render(data: Path = DATA) -> str:
    return "\n\n".join(f"### {k}\n\n{body}" for k, body in parts(data).items())


def synced(text: str, blocks: dict[str, str]) -> str:
    """`text` with each marked block's body (between the lines <!-- geomstudy:KEY --> and <!-- /geomstudy:KEY -->) replaced by
    blocks[key]; a key marked but not given, or given but not marked, is an error."""
    out, rest, seen = [], text, set()
    while (i := rest.find("\n<!-- geomstudy:")) >= 0:  # (a marker is a line of its own)
        i += 1
        j = rest.index("-->", i)
        key = rest[i + len("<!-- geomstudy:") : j].strip()
        end = rest.index(f"\n<!-- /geomstudy:{key} -->", j) + 1
        if key not in blocks:
            raise KeyError(f"the doc marks {key!r}, which the study does not give")
        out.append(rest[: j + 3] + "\n" + blocks[key] + "\n")
        rest, seen = rest[end:], seen | {key}
    if missing := set(blocks) - seen:
        raise KeyError(f"the study gives {sorted(missing)}, which the doc does not mark")
    return "".join(out) + rest
