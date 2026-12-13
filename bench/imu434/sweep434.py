"""#434 limit sweep (D_OK fixed at 0.30; D_APART swept): the probes' verdict at three poses (home, the test's zero pose; REAL 12-05's
pose; REAL's rest pose, bench/results/2026-12-13-imu434/rest_last_pose.json, read as the host's crank angles), noise-free and under the
noise and model-off definitions of tests/test_imuturn_probe.py (copied here, so the counts are the test's; the seed is the test's 7).
At D_APART 0.30 the home counts reproduce the test's (noise-free 16 refused of 160; noisy 488 ok of 640).

usage: uv run python bench/imu434/sweep434.py <out json> <D_APART list, comma> [<D_OK, default 0.30>]
"""

import itertools
import json
import math
import sys
from collections import Counter
from pathlib import Path

import numpy as np

from host.base.refused import Refused
from host.calrun import imuturn as T
from host.sense import imumount as IM
from kin.crank import CrankIK
from tests.built import fresh_rig

OUT, DAPS = Path(sys.argv[1]), [float(s) for s in sys.argv[2].split(",")]
REST_Q = np.array(json.loads((Path(__file__).resolve().parents[1] / "results" / "2026-12-13-imu434" / "rest_last_pose.json").read_text())["q_rad"])
r = fresh_rig()
ik = CrankIK(r)
axes = IM.sensor_axes(r)
off = {k: CrankIK({**r, "legs": [dict(leg, **{k: float(leg[k]) * 1.01}) for leg in r["legs"]]}) for k in ("rod_len", "crank_len")}
Q = {"home": ik.solve(np.zeros(6)), "real-1205": ik.solve(np.array([-0.21, -0.29, 31.98, 3.46, 0.10, 0.0])), "real-rest": REST_Q}
D_OK = float(sys.argv[3]) if len(sys.argv) > 3 else 0.30


def cases_at(q):
    f = T.vertical(ik, q, axes)
    out = []
    for legs in itertools.combinations(range(6), 3):
        for ks in itertools.product((-1, 1), repeat=3):
            o = T.turned(q, list(legs), ks)
            if not np.isfinite(T.tilt(ik, o, axes, f)):
                continue
            tab = T.fits(ik, o, list(legs), axes, f)
            if tab[0][0] <= T.OK_DEG and len(T.candidates(tab)) >= 2:
                out.append((q, f, list(legs), ks))
    return out


def resolve(model, q, f, legs, ks, df_of):
    """(status, best, next) of the probes' verdict: status ok | wrong | refused (the test's `_resolve`, plus the table's best and next)."""
    o = T.turned(q, legs, ks)
    cands = T.candidates(T.fits(model, o, legs, axes, f))
    sift = T.Sift(model, o, legs, cands, axes)
    while (ask := sift.next()) is not None:
        sift.add(ask, df_of(q, *ask))
    tab = sorted((math.degrees(math.sqrt(e2)), c) for c, e2 in sift.e2.items())
    best, nxt = tab[0][0], (tab[1][0] if len(tab) > 1 else math.inf)
    try:
        out = T.turned(o, legs, sift.choose()[0][1])
    except Refused:
        return "refused", best, nxt
    return ("ok" if np.allclose(out, q) else "wrong"), best, nxt


def short(k):
    def df(q, leg, d):
        a = np.asarray(q, float).copy()
        a[leg] += d * np.radians(T.TAKEUP_DEG)
        b = a.copy()
        b[leg] += d * np.radians(T.PROBE_DEG) * k
        return T.vertical(ik, b, axes) - T.vertical(ik, a, axes)

    return df


def noise_free(cases):
    c, refused_next = Counter(), []
    for q, f, legs, ks in cases:
        st, _, nxt = resolve(ik, q, f, legs, ks, lambda q_, leg, d: T.change(ik, q_, leg, d, axes))
        c[st] += 1
        if st == "refused":
            refused_next.append(round(nxt, 4))
    return {"n": len(cases), "ok": c["ok"], "wrong": c["wrong"], "refused": c["refused"], "refused_next_deg": sorted(refused_next)}


def noisy(cases):
    rng = np.random.default_rng(7)  # (the test's seed; the draws in the test's order)
    readings = lambda q_, leg, d: T.change(ik, q_, leg, d, axes) + rng.normal(0, np.radians(0.02), 3)
    c = Counter()
    for q, f, legs, ks in cases:
        for model, df_of in [(ik, readings), *((m, short(0.9)) for m in (ik, *off.values()))]:
            st, _, _ = resolve(model, q, f, legs, ks, df_of)
            c[st] += 1
    return {"trials": sum(c.values()), "ok": c["ok"], "wrong": c["wrong"], "refused": c["refused"]}


result = {"D_OK_DEG": D_OK, "poses": {}}
for name, q in Q.items():
    result["poses"][name] = {"q_rad": np.asarray(q, float).round(6).tolist(), "cases": len(cases_at(q))}
for dap in DAPS:
    T.D_OK_DEG, T.D_APART_DEG = D_OK, dap
    row = {}
    for name, q in Q.items():
        cs = cases_at(q)
        row[name] = {"noise_free": noise_free(cs), "noisy": noisy(cs)}
    result.setdefault("sweep", {})[f"{dap:.2f}"] = row
    h = row["home"]
    print(
        f"D_APART {dap:.2f}: home noise-free {h['noise_free']} noisy {h['noisy']} | real-1205 nf {row['real-1205']['noise_free']['refused']}/"
        f"{row['real-1205']['noise_free']['n']} refused | real-rest nf {row['real-rest']['noise_free']['refused']}/{row['real-rest']['noise_free']['n']}",
        flush=True,
    )
OUT.write_text(json.dumps(result, indent=1))
print("wrote", OUT, flush=True)
