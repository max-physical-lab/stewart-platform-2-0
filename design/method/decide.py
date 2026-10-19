"""The decision with a certificate. Screen: maximize Q over the free lattice
(Search.maximize). Certify: best-first over the bounds of certify.py — per
screened point an upper bound of its certify Q that tightens with every
certify ray run (home, the screen rays the certify level reproduces, the
rays run, the IK-only stops), taken over the screen boundary design and the
next β; a point leaves once its bound is below (1 - tie)·(best certified
Q). An unscreened lattice point is bounded, Q being unimodal along the
boundary, by its screened neighbors' bounds; it is screened once that
reaches the band. So the certify-level tie set is complete under the
premises of certify.py and that one; the pick is the highest J in it
(spec.py). The pick and its ties then get the adaptive worst-direction
search (evaluator.worst).
"""

from __future__ import annotations

import asyncio
import math
import time

from .certify import Certifier

INF = math.inf


async def decide(ev, search, spec: dict, baseline: dict, log=lambda _x: None) -> dict:
    tie, n, f = spec["decision"]["tie"], len(search.f_vals), search.f_name
    K = len(search.b_vals)
    t0 = time.perf_counter()
    base = {"screen": await ev.score(baseline, "screen")}

    def rate(p, L):
        return ev.rate(p["res"], base[L])
    await search.maximize(lambda p: rate(p, "screen")["Q"])
    t_screen = time.perf_counter() - t0

    base["certify"] = await ev.score(baseline, "certify")
    b_name = next(iter(spec["design"]["boundary"]))

    def named(e):  # certify.py events and violations by lattice index: with the values
        out = dict(e)
        if e.get("id") is not None:
            out[f] = search.f_vals[e["id"]]
        if "k" in e:
            k = e["k"]
            out[b_name] = search.b_vals[k] if k is not None and 0 <= k < K else None
        return out
    C = Certifier(ev, spec, base["certify"], lambda e: log(named(e)))
    await C.init()
    added: dict = {}

    def add(i, p):
        if i not in added:
            async def certify(k, i=i):
                c = await search.point(i, "certify", k)
                return c and {**rate(c, "certify"), "k": c["k"], "c": c}
            added[i] = asyncio.ensure_future(C.add(i, lambda k, i=i: search.at(i, k), p["k"], K, certify))
        return added[i]

    async def screened() -> dict:
        return {i: await search.point(i, "screen") for i in range(n) if f"screen|{i}" in search.scored}

    while True:
        S = await screened()
        await asyncio.gather(*(add(i, p) for i, p in S.items() if p))
        await C.run()

        def ub(i, S=S):
            return C.bound_of(i) if S.get(i) else -INF

        def bound(i, S=S):
            a = max((j for j in S if j < i), default=None)
            b = min((j for j in S if j > i), default=None)
            return max(-INF if a is None else ub(a), -INF if b is None else ub(b))
        fill = sorted([{"i": i, "ub": bound(i)} for i in range(n) if i not in S],
                      key=lambda c: -c["ub"])
        fill = [c for c in fill if c["ub"] >= (1 - tie) * C.best() and c["ub"] > -INF]
        if not fill:
            break

        async def fill_one(c):
            await search.point(c["i"], "screen")
            log({"ev": "screen-fill", f: search.f_vals[c["i"]], "ub": c["ub"]})
        await asyncio.gather(*(fill_one(c) for c in fill[:2]))

    S = await screened()
    cert = [p for p in C.points.values() if p.result]
    rows = [{"p": p.result["c"], "J": p.result["J"], "Q": p.result["Q"], **C.summary(p)} for p in cert]
    q_max = max((r["Q"] for r in rows), default=-INF)
    tied = [r for r in rows if r["Q"] >= (1 - tie) * q_max]
    pick = None
    for r in tied:
        if pick is None or r["J"] > pick["J"]:
            pick = r
    t_certify = time.perf_counter() - t0 - t_screen

    async def worst_of(r):
        return {"design": r["p"]["design"], **(await ev.worst(r["p"]["design"], "certify"))}
    worst = list(await asyncio.gather(*(worst_of(r) for r in tied)))

    def row(p, L):  # a key the result lacks is left out, as JSON.stringify leaves out undefined
        res = p["res"]
        return {"design": p["design"], "valid": res["valid"], "sMin": res["sMin"],
                **{k: res[k] for k in ("sMean", "plateRadius") if k in res}, **rate(p, L),
                "Kt": res["stiff"]["stiffT"], "Kr": res["stiff"]["stiffR"]}

    def screen_row(i, p):
        if not p:
            return {f: search.f_vals[i], "none": True}
        s = summ(i)
        return {f: search.f_vals[i], **row(p, "screen"), **({"ub0": s["ub0"]} if s else {})}

    def summ(i):
        return C.summary(C.points[i]) if i in C.points else None

    def pruned_row(i):
        out = {f: search.f_vals[i], "screened": i in S}
        if s := summ(i):
            out.update({k: s[k] for k in ("bound", "ub0", "rays", "proof", "shifts", "rise", "none")})
        return out
    return {
        "pick": pick and row(pick["p"], "certify"), "Qmax": q_max, "tied": [r["p"]["design"] for r in tied], "worst": worst,
        "screen": [screen_row(i, p) for i, p in S.items()],
        "certify": [{f: search.f_vals[r["id"]], "ub": r["ub"], "ub0": r["ub0"], "rays": r["rays"], "rise": r["rise"],
                     "shifts": r["shifts"], **row(r["p"], "certify")} for r in rows],
        "boundViolations": [named(v) for v in C.violations()],  # premise (2) broken (certify.py)
        "pruned": [pruned_row(i) for i in range(n) if not (C.points.get(i) and C.points[i].result)],
        "rayCount": ev.ray_count(),
        "base": {L: {"design": b["design"], "sMin": b["sMin"], "stiffT": b["stiff"]["stiffT"], "stiffR": b["stiff"]["stiffR"]}
                 for L, b in base.items()},
        "ms": {"screen": round(1e3 * t_screen), "certify": round(1e3 * t_certify),
               "worst": round(1e3 * (time.perf_counter() - t0 - t_screen - t_certify))},
    }
