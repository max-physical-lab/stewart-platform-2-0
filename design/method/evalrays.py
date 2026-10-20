"""The evaluator's rays (design/method/evaluator.mjs, ported: coverage, rays,
peek, ik, worst). A root ray another level of the same samples (method,
verify, all parts) already has unrefined is that ray at every refine: it is
reused, not run again. Rays run in order of how often their direction found
a plate-caused stop before, so invalid probes end early."""

from __future__ import annotations

import asyncio
import math
import time
from typing import TYPE_CHECKING, Any, Callable

from .cache import MISSING
from .certbound import r9

if TYPE_CHECKING:
    from .cache import Cache
    from .pool import Pool

DESIGN = {"design"}


def _fault(ray) -> bool:
    return (ray.get("stop") or {}).get("cls") in DESIGN


class EvalRays:
    if TYPE_CHECKING:  # what Evaluator (evaluator.py), which this is mixed into, sets and defines
        pool: Pool
        cache: Cache
        levels: dict[str, dict]
        count: dict[str, dict]
        faults: dict
        group: int
        half: Any
        clear: Any
        log: Callable[[dict], None]

        def seen(self, d) -> int: ...
        def ray_key(self, dk, L, d) -> list: ...
        async def run(self, task: dict, group=None) -> Any: ...
        async def home(self, design) -> dict: ...

    def known(self, dk, L, i):
        """Level L's ray i of design dk if known: cached at L, or an unrefined
        root ray of another level with the same samples (then stored under L too)."""
        lv = self.levels[L]
        d = lv["dirs"][i]
        own = self.cache.get(self.ray_key(dk, L, d))
        if own or lv["method"] != "root" or lv.get("pairs") is not None:  # a proxy level ([] too) shares none
            return own
        for M, mv in self.levels.items():
            if M == L or mv["method"] != "root" or mv.get("pairs") is not None or mv.get("verify") != lv.get("verify"):
                continue
            r = self.cache.get(self.ray_key(dk, M, d))
            if r and r.get("refined") is False:
                self.cache.set(self.ray_key(dk, L, d), r)
                self.count["reused"][L] = self.count["reused"].get(L, 0) + 1
                return r
        return None

    async def run_rays(self, design, L, idx, into, stop_on_fault) -> bool:
        """Run rays idx of level L (into[i] filled in place); stop_on_fault
        cancels the rest at the first plate-caused stop -> whether one was found."""
        from .spec import design_key  # noqa: PLC0415
        dk, lv = design_key(design), self.levels[L]
        g = f"{dk}|{L}|{self.group}"
        self.group += 1
        size = min(8, max(1, math.ceil(len(idx) / (2 * self.pool.size))))
        found = False

        async def part(p):
            nonlocal found
            res = await self.run({"kind": "rays", "design": design, "dirs": [lv["dirs"][i] for i in p], "refine": lv["refine"],
                                  "half": self.half, "clear": self.clear, "method": lv["method"], "verify": lv.get("verify"),
                                  "pairs": lv.get("pairs")}, g)
            if not res:
                return  # cancelled
            self.count["run"][L] = self.count["run"].get(L, 0) + len(res["rays"])
            for j, ray in enumerate(res["rays"]):
                into[p[j]] = ray
                self.cache.set(self.ray_key(dk, L, ray["dir"]), ray)
                if _fault(ray):
                    k = r9(ray["dir"])
                    self.faults[k] = self.faults.get(k, 0) + 1
                    found = True
                    if stop_on_fault:
                        self.pool.cancel(g)
        await asyncio.gather(*(part(idx[i:i + size]) for i in range(0, len(idx), size)))
        return found

    def _at_home(self, h, d):
        return {"dir": d, "s": 0, "stop": h["home"]["violation"], "stab": [], "refined": False}

    async def peek(self, design, L):
        """Level L's known rays (None where not known), nothing run."""
        from .spec import design_key  # noqa: PLC0415
        dk = design_key(design)
        return [self.known(dk, L, i) for i in range(len(self.levels[L]["dirs"]))]

    async def rays(self, design, L, idx):
        """Level L's rays idx (None elsewhere); None if infeasible."""
        from .spec import design_key  # noqa: PLC0415
        h, dk, lv = await self.home(design), design_key(design), self.levels[L]
        if h.get("infeasible"):
            return None
        out: list[dict | None] = [None] * len(lv["dirs"])
        todo = []
        for i in idx:
            c = self._at_home(h, lv["dirs"][i]) if h["home"].get("violation") else self.known(dk, L, i)
            if c:
                out[i] = c
            else:
                todo.append(i)
        if todo:
            await self.run_rays(design, L, todo, out, False)
        return out

    async def coverage(self, design, L, stop_on_fault=False):
        from .evaluator import summarize  # noqa: PLC0415
        from .spec import design_key  # noqa: PLC0415
        t0, dk, lv = time.perf_counter(), design_key(design), self.levels[L]
        h = await self.home(design)
        if h.get("infeasible"):
            return {"design": design, "infeasible": h["infeasible"]}
        n = len(lv["dirs"])
        rays: list[dict | None] = [None] * n
        found, todo = False, []
        for i in sorted(range(n), key=lambda i: (-self.seen(lv["dirs"][i]), i)):
            c = self._at_home(h, lv["dirs"][i]) if h["home"].get("violation") else self.known(dk, L, i)
            if c:
                rays[i] = c
                found = found or _fault(c)
            else:
                todo.append(i)
        cached = n - len(todo)  # known: cached or reused
        if found and stop_on_fault:
            todo = []
        if todo:
            found = (await self.run_rays(design, L, todo, rays, stop_on_fault)) or found
        done = [r for r in rays if r]
        complete = len(done) == n
        out = {"design": design, "level": L, "complete": complete, "plateRadius": h["plateRadius"], "home": h["home"],
               **summarize(h["home"], done), "rays": rays if complete else done, "refine": lv["refine"]}
        if not complete:
            out["valid"] = False
        self.log({"ev": "coverage", "level": L, "design": design, "valid": out["valid"], "sMin": out["sMin"],
                  "faults": out["faults"], "complete": complete, "cached": cached, "rays": len(done) - cached,
                  "ms": round(1e3 * (time.perf_counter() - t0))})
        return out

    async def ik(self, design, L):
        from .evaluator import r9v  # noqa: PLC0415
        from .spec import design_key  # noqa: PLC0415
        dk, dirs = design_key(design), self.levels[L]["dirs"]

        def key(d):
            return ["ik", dk, r9v(d), self.half]
        todo = [d for d in dirs if self.cache.get(key(d), MISSING) is MISSING]
        size = max(1, math.ceil(len(todo) / (2 * self.pool.size)))

        async def chunk(p):
            res = await self.run({"kind": "ik", "design": design, "dirs": p, "half": self.half})
            for j, d in enumerate(p):
                self.cache.set(key(d), {"s": 0, "stop": None} if res.get("infeasible")
                               else {"s": res["rays"][j]["s"], "stop": res["rays"][j]["stop"]})
        await asyncio.gather(*(chunk(todo[c:c + size]) for c in range(0, len(todo), size)))
        return [self.cache.get(key(d)) for d in dirs]

    async def worst(self, design, L, seeds=3):
        cov, lv = await self.coverage(design, L), self.levels[L]
        worst_rays = sorted(cov["rays"], key=lambda r: r["s"])[:seeds]
        mesh = any((r.get("stop") or {}).get("type") in ("collision", "clearance") for r in worst_rays)
        res = await self.run({"kind": "worst", "design": design, "seeds": [r["dir"] for r in worst_rays], "half": self.half,
                              "clear": self.clear, "refine": lv["refine"], "verify": lv.get("verify") or 0.25, "mesh": mesh})
        return {**res["worst"], "searched": "mesh" if mesh else "ik", "sMin": cov["sMin"]}
