"""The funnel's stages 0–3 and its result (design/method/funnel.mjs run,
ported; funnel.py holds the points)."""

from __future__ import annotations

import asyncio
import math
import time

from .certify import Certifier

INF = math.inf


def _unique(xs, id_) -> list:
    return list({id_(x): x for x in xs}.values())


def _row(fun, p, L) -> dict:
    res = p["res"]
    return {"design": p["design"], "valid": res["valid"], "sMin": res["sMin"],
            **({"plateRadius": res["plateRadius"]} if "plateRadius" in res else {}), **fun.rate(p, L),
            "Kt": res["stiff"]["stiffT"], "Kr": res["stiff"]["stiffR"]}


async def run_funnel(fun, baseline: dict) -> dict:
    ev, log, free, b_vals, K = fun.ev, fun.log, fun.free, fun.b_vals, fun.K
    t0, ms = time.perf_counter(), {}

    def since():
        return time.perf_counter() - t0 - sum(ms.values())
    start = []
    for f in free:
        b = 0
        for i, v in enumerate(f["vals"]):
            if abs(v - baseline[f["name"]]) < abs(f["vals"][b] - baseline[f["name"]]):
                b = i
        start.append(b)

    # 0 calibration on the meshes: each point's boundary design and the invalid one below it, every ray
    fun.base["screen"] = await ev.score(baseline, "screen")
    fun.note(fun.base["screen"], "screen")
    calib = [start]
    if fun.calibrate == "axes":
        calib += [[i if n == j else v for n, v in enumerate(start)] for j, f in enumerate(free) for i in (0, len(f["vals"]) - 1)]
    await asyncio.gather(*(fun.point(x, "screen") for x in _unique(calib, fun.id)))
    ev.set_pairs("proxy", list(fun.pairs.values()))
    log({"ev": "calibrated", "pairs": ev.levels["proxy"]["pairs"]})
    ms["calibrate"] = since()

    # 1 proxy compass search
    fun.base["proxy"] = await ev.score(baseline, "proxy")
    x, fx = start, await fun.Q(start, "proxy")
    h = [max(1, math.floor((len(f["vals"]) - 1) / 4 + 0.5)) for f in free]
    while True:
        ys = fun.polls(x, h)
        qs = await asyncio.gather(*(fun.Q(y, "proxy") for y in ys))
        b = -1
        for n, q in enumerate(qs):
            if q > fx + 1e-12 and (b < 0 or q > qs[b]):
                b = n
        if b >= 0:
            x, fx = ys[b], qs[b]
            log({"ev": "proxy-move", **fun.named(x), "Q": fx, "h": h})
            continue
        if all(v == 1 for v in h):
            break
        h = [max(1, v >> 1) for v in h]
    ms["proxy"] = since()

    # 2 mesh screen: the proxy's best points, then compass polls at h = 1
    prox = sorted([{"p": p, "Q": fun.rate(p, "proxy")["Q"]} for p in await fun.level_points("proxy")], key=lambda c: -c["Q"])
    cand = [c["p"]["x"] for c in prox if c["Q"] >= (1 - fun.margin) * prox[0]["Q"]][:fun.top] if prox else []
    await asyncio.gather(*(fun.point(y, "screen") for y in cand))

    async def best_screen():
        a = None
        for p in await fun.level_points("screen"):
            if a is None or fun.rate(p, "screen")["Q"] > fun.rate(a, "screen")["Q"]:
                a = p
        return a
    s, local, ones = await best_screen(), False, [1] * len(free)
    while s:
        await asyncio.gather(*(fun.point(y, "screen") for y in fun.polls(s["x"], ones)))
        n = await best_screen()
        assert n is not None
        if fun.id(n["x"]) == fun.id(s["x"]):
            local = True
            break
        s = n
    ms["screen"] = since()

    # 3 certify, best-first over the screened points (certify.py)
    fun.base["certify"] = await ev.score(baseline, "certify")
    b_name = fun.b_name

    def val(e):  # certify events and violations by lattice index: with the values
        out = dict(e)
        if e.get("id"):
            out.update(fun.named([int(v) for v in e["id"].split(",")]))
        if "k" in e:
            out[b_name] = b_vals[e["k"]] if e["k"] is not None and 0 <= e["k"] < K else None
        return out
    C = Certifier(ev, fun.spec, fun.base["certify"], lambda e: log(val(e)))
    await C.init()
    added: dict = {}

    def add(p):
        key = fun.id(p["x"])
        if key not in added:
            async def certify(k, x=p["x"]):
                c = await fun.point(x, "certify", k)
                return c and {**fun.rate(c, "certify"), "k": c["k"], "c": c}
            added[key] = asyncio.ensure_future(C.add(key, lambda k, x=p["x"]: fun.at(x, k), p["k"], K, certify))
        return added[key]
    rows, q_max, tied, pick = [], -INF, [], None
    while True:
        await asyncio.gather(*(add(p) for p in await fun.level_points("screen")))
        await C.run()
        rows = [{"c": q.result["c"], "J": q.result["J"], "Q": q.result["Q"], **C.summary(q)} for q in C.points.values() if q.result]
        if not rows:
            break
        q_max = max(r["Q"] for r in rows)
        tied = [r for r in rows if r["Q"] >= (1 - fun.tie) * q_max]
        pick = None
        for r in tied:
            if pick is None or r["J"] > pick["J"]:
                pick = r
        around = [pick, next(r for r in rows if r["Q"] == q_max)]
        ys = [y for y in _unique([y for r in around for y in fun.polls(r["c"]["x"], ones)], fun.id)
              if f"screen|{fun.id(y)}" not in fun.scored]
        if not ys:
            break
        log({"ev": "certify-polls", "around": [fun.named(r["c"]["x"]) for r in around], "n": len(ys)})
        await asyncio.gather(*(fun.point(y, "screen") for y in ys))
    ms["certify"] = since()

    async def worst_of(r):
        return {"design": r["c"]["design"], **(await ev.worst(r["c"]["design"], "certify"))}
    worst = list(await asyncio.gather(*(worst_of(r) for r in tied)))
    ms["worst"] = since()

    async def level(L):
        return sorted([_row(fun, p, L) for p in await fun.level_points(L)], key=lambda r: -r["Q"])
    agree = [{**fun.named(p["x"]), "screen": None if p["k"] is None else b_vals[p["k"]],
              "proxy": None if (q := fun.found["proxy"][fun.id(p["x"])])["k"] is None else b_vals[q["k"]]}
             for p in fun.found["screen"].values() if fun.id(p["x"]) in fun.found["proxy"]]
    return {
        "pick": pick and _row(fun, pick["c"], "certify"), "Qmax": q_max, "tied": [r["c"]["design"] for r in tied],
        "worst": worst, "local": local,
        "atBound": [f["name"] for j, f in enumerate(free) if pick["c"]["x"][j] in (0, len(f["vals"]) - 1)] if pick else [],
        "calibration": {"pairs": ev.levels["proxy"]["pairs"], "misses": list(fun.misses.values()),
                        "homeOnly": list(fun.home_only.values()), "boundary": agree},
        "proxy": await level("proxy"), "screen": await level("screen"),
        "certify": [{"ub": r["ub"], "ub0": r["ub0"], "rays": r["rays"], "rise": r["rise"], "shifts": r["shifts"],
                     **_row(fun, r["c"], "certify")} for r in rows],
        "boundViolations": [val(v) for v in C.violations()],  # premise (2) broken (certify.py)
        "pruned": [{**fun.named([int(v) for v in q.id.split(",")]), **C.summary(q)} for q in C.points.values() if not q.result],
        "rayCount": ev.ray_count(),
        "base": {L: {"design": b["design"], "sMin": b["sMin"], "stiffT": b["stiff"]["stiffT"], "stiffR": b["stiff"]["stiffR"]}
                 for L, b in fun.base.items()},
        "ms": {k: round(1e3 * v) for k, v in ms.items()},
    }
