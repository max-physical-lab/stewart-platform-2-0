"""The backlash jumps the camera measures directly (doc §4.3), free of any fit: for each still of a controlled scan (SCANS), the crank
error e = (the plate pose the camera sees, through CAD's legs' IK) - (the encoder read), with the anchored camera (anchor.json) and the
store's vision model; per scan and leg, the mean e on the side where that leg's load is >= +JUMP_LOAD less the side <= -JUMP_LOAD
(`jump`), and the step fitted apart from a slope through it (`step`: the side means take the slope in when a scan runs far).

A constant per leg (its zero, whatever frame the record was taken in: geom-1201d rev 88, geom-1201t and 1201u rev 92) and the camera's own offset
cancel in the difference, so the jump is the drive's backlash as the camera sees it, whatever main's fit trades it against (§8)."""

from __future__ import annotations

from pathlib import Path

import numpy as np

from host.cal import geomfit as GF
from host.cal import geomstore as GS
from kin.crank import CrankIK
from kin.lash import crank_ik, load

from . import DATA
from . import data as D

SCANS = ("geom-1201d", "geom-1201t", "geom-1201u")  # 1201d: legs 3, 4, 5 (scan-*.jsonl, loads to +-25); 1201t, 1201u: legs 0-2, 3-5 (geomrec scan)
FIGURE = ("geom-1201t", "geom-1201u")  # the symmetric scans, one line per leg, drawn (plots.jumps); 1201d's repeat is in the table only
JUMP_LOAD = 6.0  # load units (kin/lash.py): each side's rest, past the change (host/cal/geomfit.py REGION_LOAD)


def step(L: np.ndarray, e: np.ndarray) -> dict:
    """e = c + k L + (beta/2) sign(L) on the points with |L| >= JUMP_LOAD (linear least squares): the step (the backlash) apart from one
    slope through both sides (a load-proportional term: compliance, or the geometry's error along the line; one line cannot tell which).
    The side means are its k = 0 case; a scan that runs far (1201d, loads to +-25) takes the slope into them. {}: a side with < 2 points."""
    m = np.abs(L) >= JUMP_LOAD
    if (L[m] > 0).sum() < 2 or (L[m] < 0).sum() < 2:
        return {}
    A = np.column_stack([np.ones(m.sum()), L[m], np.sign(L[m]) / 2])
    x, *_ = np.linalg.lstsq(A, e[m], rcond=None)
    res = e[m] - A @ x
    return {
        "c": round(float(x[0]), 3),
        "beta": round(float(x[2]), 3),
        "k": round(float(x[1]), 4),
        "rms": round(float(np.sqrt(np.mean(res**2))), 3),
        "n": int(m.sum()),
    }


def _side(e: np.ndarray) -> dict:
    return {"n": len(e), "mean": round(float(e.mean()), 3), "sd": round(float(e.std()), 3)} if len(e) else {"n": 0}


def jumps(data: Path = DATA) -> dict:
    from .experiments import rig as rig_of  # lazy: defers numba/scipy

    rig = rig_of()
    ik = CrankIK(rig)
    geo = crank_ik(ik)
    vb, p = GS.board(D.store(data), rig)
    cam = np.asarray(D.read("anchor", data)["camera"], float)
    p = {**p, "camera": cam}
    rows, skipped = [], 0
    for r in D.rows_of(D.records(SCANS, data)):
        if r["tag"] != "scan":
            continue
        s = GF.still(r)
        pose, _ = vb.estimate(s.obs["board"], p)
        q, ok = ik.reach(pose)
        try:  # (the commanded pose's statics: the side the drive was pushed to)
            L = load(geo, np.asarray(r.get("target") or r["pose"], float))
        except (ValueError, np.linalg.LinAlgError):  # (a target the CAD legs do not reach, or a singular one)
            L = None
        if not ok.all() or L is None:  # (the camera's pose or the target out of CAD's reach: not judged, counted)
            skipped += 1
            continue
        e = np.degrees(q - s.q)
        leg = int(r["leg"])
        rows.append(
            {
                "rec": r["rec"],
                "scan": r.get("scan") or r["rec"],
                "leg": leg,
                "s": r["s"],
                "load": round(float(L[leg]), 2),
                "e": round(float(e[leg]), 3),
                "e_deg": np.round(e, 3).tolist(),
                "pose": np.round(pose, 3).tolist(),
            }
        )
    out = []
    for sc, leg in sorted({(r["scan"], r["leg"]) for r in rows}):
        sel = [r for r in rows if r["scan"] == sc and r["leg"] == leg]
        side = {k: np.array([r["e"] for r in sel if k * r["load"] >= JUMP_LOAD]) for k in (1, -1)}
        jump = round(float(side[1].mean() - side[-1].mean()), 3) if len(side[1]) and len(side[-1]) else None
        fit = step(np.array([r["load"] for r in sel]), np.array([r["e"] for r in sel]))
        out.append({"scan": sc, "rec": sel[0]["rec"], "leg": leg, "plus": _side(side[1]), "minus": _side(side[-1]), "jump": jump, "step": fit})
    return {"camera": cam.round(4).tolist(), "jump_load": JUMP_LOAD, "figure": list(FIGURE), "skipped": skipped, "rows": rows, "jumps": out}


def summary(j: dict) -> str:
    """The doc's table: one line per scan and leg."""

    def txt(s: dict) -> str:
        return f"{s['mean']:+.2f}（{s['n']}、{s['sd']:.2f}）" if s["n"] else "—"

    out = ["| 錄製／掃描 | 腿 | 正側 | 負側 | 跳變 ° | 階＋共同斜率：β ° | k °／負載 | rms ° | n |", "|---|---|---|---|---|---|---|---|---|"]
    for x in j["jumps"]:
        jump = "—" if x["jump"] is None else f"{x['jump']:.2f}"
        s = x["step"]
        fit = f"{s['beta']:.2f} | {s['k']:+.4f} | {s['rms']:.3f} | {s['n']}" if s else "— | — | — | —"
        out.append(f"| {x['scan']} | {x['leg']} | {txt(x['plus'])} | {txt(x['minus'])} | {jump} | {fit} |")
    return "\n".join(out)
