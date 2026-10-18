"""Search over a study's lattices with as few design evaluations as possible
(design/method/search.mjs, ported).

Boundary tracking (boundary.py): per point x of the free variable, the
boundary variable b is set to its smallest valid lattice value b*(x); the
prediction is linear in x from the thresholds found at neighboring x.
Invalid probes end at their first plate-caused stop (evaluator stop_on_fault).

Free variable (one): Fibonacci/golden-section search for the highest
screen-level Q of the boundary designs b*(x), on the lattice (Q along the
boundary is taken as unimodal), or every lattice point (grid).

Memoized results are tasks (run.py installs the eager task factory, so a
task runs up to its first wait when made, as a JS async function does).
"""

from __future__ import annotations

import asyncio
import math
import time

from .boundary import home_floor, track
from .spec import lattice

NEG = -math.inf


def once(memo: dict, key, make):
    """memo[key], a task of make() made on first use: every caller shares it."""
    if key not in memo:
        memo[key] = asyncio.ensure_future(make())
    return memo[key]


class Search:
    def __init__(self, ev, spec: dict, log=lambda _x: None):
        self.ev, self.spec, self.log = ev, spec, log
        (self.b_name, b_var), = spec["design"]["boundary"].items()
        self.b_vals = lattice(b_var)
        self.K = len(self.b_vals)
        self.f_name, f_var = next(iter(spec["design"]["free"].items()))
        self.f_vals = lattice(f_var)
        self.found = {"screen": {}, "certify": {}}  # i -> b* index (None: none valid)
        self.memo, self.scored = {}, {}

    def at(self, i: int, k: int) -> dict:
        return {**self.spec["design"]["fixed"], self.f_name: self.f_vals[i], self.b_name: self.b_vals[k]}

    def predict(self, i: int, L: str):
        """Predicted b* index at free index i from thresholds found at level L."""
        known = sorted([(j, k) for j, k in self.found[L].items() if k is not None])
        if L == "certify" and self.found["screen"].get(i) is not None:
            return self.found["screen"][i]
        if not known:
            return None
        left, right = [p for p in known if p[0] < i], [p for p in known if p[0] > i]
        two = ([left[-1], right[0]] if left and right else left[-2:] if len(left) >= 2
               else right[:2] if len(right) >= 2 else [known[0], known[0]])
        (i0, k0), (i1, k1) = two
        return _round(k0 if i0 == i1 else k0 + (k1 - k0) * (i - i0) / (i1 - i0))

    def boundary(self, i: int, L: str, guess=None):
        """Smallest valid b index at free index i, level L (None: none up to b's hi)."""
        async def make():
            t0 = time.perf_counter()

            async def home_valid(k):
                h = await self.ev.home(self.at(i, k))
                return not h.get("infeasible") and not h["home"].get("violation")

            async def valid(k):
                c = await self.ev.coverage(self.at(i, k), L, stop_on_fault=True)
                return not c.get("infeasible") and c["valid"]

            k, probes = await track(
                self.K, guess if guess is not None else self.predict(i, L), lambda: home_floor(self.K, home_valid), valid,
                lambda v, inv: self.log({"ev": "nonmonotone", "level": L, self.f_name: self.f_vals[i], "valid": v, "invalid": inv}))
            self.found[L][i] = k
            self.log({"ev": "boundary", "level": L, self.f_name: self.f_vals[i], self.b_name: None if k is None else self.b_vals[k],
                      "probes": probes, "ms": round(1e3 * (time.perf_counter() - t0))})
            return k
        return once(self.memo, f"{L}|{i}", make)

    def point(self, i: int, L: str, guess=None):
        """Boundary design at free index i, scored at level L (None: no valid b)."""
        async def make():
            k = await self.boundary(i, L, guess)
            if k is None:
                return None
            res = await self.ev.score(self.at(i, k), L)
            return {"i": i, "k": k, "design": self.at(i, k), "res": res}
        return once(self.scored, f"{L}|{i}", make)

    async def maximize(self, rate):
        """Highest-Q free index at the screen level: golden section on the lattice
        (or every point, in order). A point with no valid boundary design has Q =
        -inf; the valid points are taken to form an interval, so a golden step
        with both probes -inf first finds a valid point (coarse to fine)."""
        async def f(i):
            p = await self.point(i, "screen")
            return rate(p) if p else NEG
        if self.spec["search"]["strategy"] == "grid":
            for i in range(len(self.f_vals)):
                await f(i)
            return

        async def feasible(a, b, tried):
            done, h = set(tried), max(1, (b - a) >> 2)
            while True:
                xs = [x for x in range(a, b + 1, h) if x not in done]
                done.update(xs)
                v = await asyncio.gather(*(f(x) for x in xs))
                hit = next((x for x, q in zip(xs, v) if q > NEG), None)
                if hit is not None:
                    return hit
                if h == 1:
                    return None
                h >>= 1
        a, b = 0, len(self.f_vals) - 1
        G = (math.sqrt(5) - 1) / 2
        while b - a > 3:
            c, d = b - _round(G * (b - a)), a + _round(G * (b - a))
            if c >= d:
                c = a + (b - a) // 2
                d = c + 1
            fc, fd = await asyncio.gather(f(c), f(d))
            if fc == NEG and fd == NEG:
                x = await feasible(a, b, [c, d])
                if x is None:
                    return  # no valid design at all
                if x < c:
                    b = c - 1
                elif x < d:
                    a, b = c + 1, d - 1
                else:
                    a = d + 1
            elif fc >= fd:
                b = d - 1
            else:
                a = c + 1
        await asyncio.gather(*(f(a + n) for n in range(b - a + 1)))


def _round(x: float) -> int:
    """Math.round: half up (Python's round is half to even)."""
    return math.floor(x + 0.5)
