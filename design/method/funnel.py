"""Multi-variable search (search.strategy "funnel"): proxy -> screen -> certify.
The stages are funnelrun.py's.

0 Calibrate. Mesh screen boundary searches at the start point (the lattice
  point nearest the baseline) and, with calibrate "axes", at each free
  variable's two ends (others at the start); then every ray of each
  boundary design and of the invalid design just below it. Every
  plate-caused or range stop the meshes report names a part pair: those
  pairs are the deciding features, and the proxy level checks only them
  (the home check stays full). IK-side stops (reach, branch, joint ranges)
  are exact at every level. Every later mesh screen does the same (its
  boundary design and the invalid one below it, every ray) and reports the
  pairs the proxy lacked (misses).
1 Proxy search: compass search on the free lattice (each variable polled
  ± h, h from a quarter of its range halving to 1), at every point the
  boundary design b*(x) by boundary tracking (boundary.py; predicted from
  the nearest point already tracked), Q at the proxy level.
2 Screen: the proxy's best points (Q within `margin` of the best, at most
  `top`) on the meshes (b* predicted by the proxy's), then mesh compass
  polls at h = 1 from the best until no neighbor is better: a screen-level
  local optimum.
3 Certify: best-first over the screened points by the bounds of certify.py
  (tightening with every certify ray run, over the screen boundary design
  and the next β); the certified ties within `tie` go to the higher J. Then
  the ±1 neighbors of the pick and of the best certified point are screened
  (and certified while their bound reaches the tie band), until neither
  changes: the screen and certify rankings differ (fewer rays), so the
  screen optimum's neighborhood is not the certified one's.
Not proven: global optimality over the lattice (the searches are local);
the result says where the pick sits on a variable's bound (`atBound`:
widen it and rerun) and whether stage 2 ended at a screen-level local
optimum (`local`). The certify time includes stage 3's neighbor screens.
"""

from __future__ import annotations

import asyncio
import math
import time

from .boundary import home_floor, track
from .funnelrun import run_funnel
from .pairs import pair_of
from .search import once
from .spec import lattice

INF = math.inf


class Funnel:
    def __init__(self, ev, spec: dict, log=lambda _x: None):
        self.ev, self.spec, self.log = ev, spec, log
        (self.b_name, b_var), = spec["design"]["boundary"].items()
        self.b_vals = lattice(b_var)
        self.K = len(self.b_vals)
        self.free = [{"name": n, "vals": lattice(v)} for n, v in spec["design"]["free"].items()]
        s = spec["search"]
        self.top, self.margin, self.calibrate, self.tie = s["top"], s["margin"], s["calibrate"], spec["decision"]["tie"]
        self.found = {"proxy": {}, "screen": {}, "certify": {}}  # id -> {x, k}
        self.memo, self.scored, self.pairs, self.misses, self.home_only = {}, {}, {}, {}, {}
        self.base: dict = {}

    @staticmethod
    def id(x) -> str:
        return ",".join(str(v) for v in x)

    def named(self, x) -> dict:
        return {f["name"]: f["vals"][x[j]] for j, f in enumerate(self.free)}

    def at(self, x, k) -> dict:
        return {**self.spec["design"]["fixed"], **self.named(x), self.b_name: self.b_vals[k]}

    def nearest(self, x, L):
        best = None
        for p in self.found[L].values():
            if p["k"] is None:
                continue
            d = sum(abs(v - x[j]) for j, v in enumerate(p["x"]))
            if best is None or d < best[0]:
                best = (d, p["k"])
        return None if best is None else best[1]

    def predict(self, x, L):
        if L == "certify":
            return (self.found["screen"].get(self.id(x)) or {}).get("k")
        if L == "screen":
            k = (self.found["proxy"].get(self.id(x)) or {}).get("k")
            return k if k is not None else self.nearest(x, "screen")
        return self.nearest(x, "proxy")

    def note(self, c, L):
        """Every mesh-screen ray stop of a complete coverage: a deciding pair
        (calibration) or a proxy miss (a home violation: homeOnly)."""
        if L != "screen" or not c.get("complete"):
            return
        home = bool((c.get("home") or {}).get("violation"))
        known = self.ev.levels["proxy"].get("pairs")
        for r in c["rays"]:
            p = pair_of(r.get("stop"))
            if not p:
                continue
            k = _join(p)
            if known is None:  # not calibrated yet ([] is: as the JS's !known)
                self.pairs[k] = p
            elif not any(_join(q) == k for q in known):
                (self.home_only if home else self.misses)[k] = p

    def boundary(self, x, L, guess=None):
        async def make():
            t0 = time.perf_counter()

            async def home_valid(k):
                h = await self.ev.home(self.at(x, k))
                return not h.get("infeasible") and not h["home"].get("violation")

            async def valid(k):
                c = await self.ev.coverage(self.at(x, k), L, stop_on_fault=True)
                return not c.get("infeasible") and c["valid"]
            k, probes = await track(self.K, guess if guess is not None else self.predict(x, L),
                                    lambda: home_floor(self.K, home_valid), valid,
                                    lambda v, inv: self.log({"ev": "nonmonotone", "level": L, **self.named(x), "valid": v, "invalid": inv}))
            self.found[L][self.id(x)] = {"x": x, "k": k}
            self.log({"ev": "boundary", "level": L, **self.named(x), self.b_name: None if k is None else self.b_vals[k],
                      "probes": probes, "ms": round(1e3 * (time.perf_counter() - t0))})
            return k
        return once(self.memo, f"{L}|{self.id(x)}", make)

    def point(self, x, L, guess=None):
        async def make():
            k = await self.boundary(x, L, guess)
            if k is None:
                return None
            # at the screen level also the design just below: what makes this the boundary
            res, below = await asyncio.gather(self.ev.score(self.at(x, k), L),
                                              self.ev.coverage(self.at(x, k - 1), L) if L == "screen" and k > 0 else _none())
            self.note(res, L)
            if below:
                self.note(below, L)
            p = {"x": x, "k": k, "design": self.at(x, k), "res": res}
            self.log({"ev": "scored", "level": L, **self.named(x), self.b_name: self.b_vals[k], "Q": self.rate(p, L)["Q"]})
            return p
        return once(self.scored, f"{L}|{self.id(x)}", make)

    def rate(self, p, L):
        return self.ev.rate(p["res"], self.base[L])

    async def Q(self, x, L) -> float:
        p = await self.point(x, L)
        return self.rate(p, L)["Q"] if p else -INF

    def polls(self, x, h):
        out = []
        for j, f in enumerate(self.free):
            for s in (1, -1):
                y = list(x)
                y[j] = min(len(f["vals"]) - 1, max(0, x[j] + s * h[j]))
                out.append(y)
        return [y for y in out if self.id(y) != self.id(x)]

    async def level_points(self, L) -> list:
        """The scored points of level L (with a boundary design), in the order scored."""
        ps = await asyncio.gather(*(self.scored[k] for k in list(self.scored) if k.startswith(f"{L}|")))
        return [p for p in ps if p]

    async def run(self, baseline: dict) -> dict:
        return await run_funnel(self, baseline)


async def _none():
    return None


def _join(p) -> str:
    """Array.join('|'): null and undefined as empty."""
    return "|".join("" if v is None else str(v) for v in p)
