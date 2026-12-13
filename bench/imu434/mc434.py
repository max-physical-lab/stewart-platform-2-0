"""#434 offline check on the scratch copy of felix's corners434-1213 record.
(a) the probes' commanded prediction reproduces report.json; (b) zero-shift sensitivity of the predicted changes;
(c) Monte Carlo of the zero.apply imu verdict (choose's rule on the e2 table, host/calrun/imuturn.py) over every whole-turn truth,
with the world's crank zeros drawn ~ N(0, σz) per leg (linearised: J = d change / d q by central differences) and IMU noise.

usage: uv run python mc434.py <record dir> <out json> <trials per truth> <σz deg list, comma> [<D_OK list>] [<D_APART list>] [<extra poses jsonl>]
The extra poses (#434, 12-13: home and REAL's rest pose) are lines {"pose", "target" or "q", "leg", "d"}: no report rows, so no reproduce check for them.
"""

import itertools
import json
import math
import sys
from pathlib import Path

import numpy as np

from core.rig import rig_of
from host.cal import geomstore as GS
from host.cal import imucal
from host.calrun import imuturn as T

D, OUT = Path(sys.argv[1]), Path(sys.argv[2])
NT = int(sys.argv[3])
SIG_Z = [float(s) for s in sys.argv[4].split(",")]  # per-leg zero sd, deg
DOKS = [float(s) for s in (sys.argv[5] if len(sys.argv) > 5 else "0.17,0.20,0.25,0.30,0.35").split(",")]
DAPS = [float(s) for s in (sys.argv[6] if len(sys.argv) > 6 else "0.20,0.25,0.30,0.35,0.40").split(",")]
SIG_NOISE = math.radians(0.0052)  # per-axis IMU misfit noise: median |n| ≈ 0.008° (per probe)
H = math.radians(0.05)  # central difference step for the zero Jacobian
ZETA = math.radians(2.6)  # the largest disagreement between the fixed and free zeros on the same records

hdr = json.loads((D / "header.json").read_text())
ik = GS.ik(hdr["store"], rig_of())
axes = imucal.of(hdr["store"])
rep = {(r["pose"], r["leg"], r["d"]): r for r in json.loads((D / "report.json").read_text())["probes"]}
probes = [json.loads(x) for x in (D / "probes.jsonl").read_text().splitlines()]
if len(sys.argv) > 7:
    probes += [json.loads(x) for x in Path(sys.argv[7]).read_text().splitlines()]
poses = sorted({p["pose"] for p in probes}, key=str)
CH = np.array(list(itertools.product((-1, 0, 1), repeat=6)), float)  # 729 whole-turn choices on the six legs
T0 = int(np.flatnonzero((CH == 0).all(1))[0])
NK = len(CH)


def change_or_nan(q, p):
    try:
        return T.change(ik, q, p["leg"], p["d"], axes)
    except ValueError:
        return np.full(3, np.nan)


def misfit(dv, f):
    """_misfit, broadcast: dv (..., 3) predicted, f (..., 3) measured; squared, gain fitted within T.GAIN."""
    dd = np.sum(dv * dv, -1)
    k = np.clip(np.sum(f * dv, -1) / np.maximum(dd, 1e-30), *T.GAIN)
    return np.sum((f - k[..., None] * dv) ** 2, -1)


rng = np.random.default_rng(434)
out = {"sig_z_deg": SIG_Z, "trials": NT, "poses": {}}
for i in poses:
    pl = [p for p in probes if p["pose"] == i]
    q = np.array(pl[0]["q"], float) if "q" in pl[0] else ik.solve(pl[0]["target"])
    Q = q[None, :] + CH * T.TURN
    dv = np.array([[change_or_nan(Q[k], p) for k in range(NK)] for p in pl])  # (6, NK, 3)
    per = {}
    # (a) pipeline check: the commanded misfit at the commanded truth equals report.json's
    if all((i, p["leg"], p["d"]) in rep for p in pl):
        chk = [round(math.degrees(math.sqrt(misfit(dv[j, T0], np.array(rep[(i, p["leg"], p["d"])]["df"])))), 4) for j, p in enumerate(pl)]
        rec = [rep[(i, p["leg"], p["d"])]["commanded_deg"] for p in pl]
        per["reproduce_ok"] = bool(np.allclose(chk, rec, atol=2e-4))
        per["commanded_combined_deg"] = round(math.sqrt(sum(r**2 for r in rec)), 4)
    else:
        per["reproduce_ok"] = None
        per["commanded_combined_deg"] = None
    # (b) zero sensitivity at the commanded truth: single legs ±ZETA, and the bound's random all-leg draws
    single = 0.0
    for j, p in enumerate(pl):
        for leg in range(6):
            for s in (-1, 1):
                qz = q.copy()
                qz[leg] += s * ZETA
                single = max(single, math.degrees(math.sqrt(misfit(dv[j, T0], change_or_nan(qz, p)))))
    draws = []
    for _ in range(50):
        qz = q + rng.choice((-1, 1), 6) * ZETA
        draws.append(math.degrees(math.sqrt(sum(misfit(dv[j, T0], change_or_nan(qz, p)) for j, p in enumerate(pl)))))
    per["zero_bound_single_leg_max_deg"] = round(single, 4)
    per["zero_bound_all_legs_p50_p95"] = [round(float(np.percentile(draws, 50)), 4), round(float(np.percentile(draws, 95)), 4)]
    # (c) Monte Carlo over truths. Zero Jacobian per truth (central differences), then the world's zeros ~ N(0, σz) per leg.
    ok = np.all(np.isfinite(dv), axis=(0, 2))
    J = np.full((NK, len(pl), 6, 3), np.nan)
    for t in np.flatnonzero(ok):
        for l in range(6):
            e = np.zeros(6)
            e[l] = H
            for j, p in enumerate(pl):
                plus, minus = change_or_nan(Q[t] + e, p), change_or_nan(Q[t] - e, p)
                J[t, j, l] = (plus - minus) / (2 * H)
    ok &= np.all(np.isfinite(J), axis=(1, 2, 3))
    # probe-only separation of each truth from the others (deg)
    sep = np.full(NK, np.inf)
    for t in np.flatnonzero(ok):
        r = misfit(dv, dv[:, t][:, None, :]).sum(0)
        r[~ok] = np.inf
        r[t] = np.inf
        sep[t] = math.degrees(math.sqrt(r.min()))
    per["sep_min_deg"] = round(float(np.min(sep[ok])), 4)
    per["truths_sep_under_1deg"] = int(np.sum(ok & (sep < 1.0)))
    per["sigz"] = {}
    for sz in SIG_Z:
        zs = rng.normal(0.0, math.radians(sz), (NT, 6))
        best = np.full((NK, NT), -1)
        v1 = np.full((NK, NT), np.inf)
        v2 = np.full((NK, NT), np.inf)
        dd = np.sum(dv * dv, -1)  # (6, NK)
        for t in np.flatnonzero(ok):
            zero_part = np.einsum("pls,nl->nps", J[t], zs)  # (NT, 6, 3)
            f = dv[:, t][None] + zero_part + rng.normal(0.0, SIG_NOISE, (NT, len(pl), 3))
            dp = np.einsum("nps,pks->npk", f, dv)
            kk = np.clip(dp / np.maximum(dd, 1e-30)[None], *T.GAIN)
            r = np.sum((f[:, :, None, :] - kk[..., None] * dv[None]) ** 2, (1, 3))  # (NT, NK)
            r = np.where(ok[None] & np.isfinite(r), r, np.inf)
            o = np.argsort(r, axis=1)
            rows = np.arange(NT)
            best[t] = o[:, 0]
            v1[t] = np.degrees(np.sqrt(r[rows, o[:, 0]]))
            v2[t] = np.degrees(np.sqrt(r[rows, o[:, 1]]))
        t0ok = v1[T0][np.isfinite(v1[T0])]
        block = {"truth0_combined_p50_p95": [round(float(np.percentile(t0ok, 50)), 4), round(float(np.percentile(t0ok, 95)), 4)], "grid": {}}
        near = ok & (sep < 1.0)
        for dok in DOKS:
            for dap in DAPS:
                acc = (v1 <= dok) & (v2 >= dap)
                wrong = acc & (best != np.arange(NK)[:, None])
                block["grid"][f"{dok:.2f}/{dap:.2f}"] = {
                    "avail_truth0": round(float(acc[T0].mean()), 4),
                    "avail_near": round(float(acc[near].mean()), 4) if near.any() else None,
                    "wrong_all": round(float(wrong[ok].mean()), 6),
                    "wrong_near": round(float(wrong[near].mean()), 6) if near.any() else None,
                }
        per["sigz"][str(sz)] = block
        print(
            f"pose {i} sigz {sz}: truth0 {block['truth0_combined_p50_p95']} avail { ({k: v['avail_truth0'] for k, v in block['grid'].items()}) }",
            flush=True,
        )
    out["poses"][str(i)] = per
    print(
        f"pose {i}: reproduce={per['reproduce_ok']} commanded={per['commanded_combined_deg']} zero_single={per['zero_bound_single_leg_max_deg']} "
        f"zero_all={per['zero_bound_all_legs_p50_p95']} sep_min={per['sep_min_deg']}",
        flush=True,
    )
OUT.write_text(json.dumps(out, indent=1))
print("wrote", OUT)
