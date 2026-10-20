"""Design evaluations at a fidelity level, through the pool and the cache (the
rays' half is evalrays.py).
  coverage(design, L, stop_on_fault)  every ray of level L from home (walk
      or root method; on the deciding pairs only after set_pairs(L, pairs)).
      stop_on_fault: return as soon as one ray ends at a plate-caused stop
      (the design is invalid; the remaining queued rays are dropped). Rays
      run in order of how often they found such a stop before, so invalid
      probes end early. A root ray another level of the same samples
      (method, verify, all parts) already has unrefined (rays.py
      `refined`) is that ray at every refine: it is reused, not run again.
  ray_count()        rays run and reused so far, per level
  rays(design, L, idx)  level L's rays idx only (cached, reused or run;
      None if infeasible); peek(design, L): the cached or reusable ones
      only (nothing run, home not checked: the rest are None)
  score(design, L)   coverage + stiffness over the reach poses
  stiff_each(design, poses)  stiffness at each pose (design/fullmodel.py
      stiffness_each; None if infeasible)
  rate(x, base)      J = min(Kt, Kr) and Q = J·(s_min/s_min,base)² against
      the baseline at the same level (design/select.py's definitions)
  full(design, L)    full model over the reach poses (reporting)
  ik(design, L)      each of level L's rays' IK-only stop {s, stop}: for root
      rays an upper bound of that ray's s within rays.py TOL (ik_root; ms per ray)
  workers            the pool's size
  worst(design, L)   adaptive least-reach direction seeded by L's worst rays
      (sphere.py), walked with the meshes: how far below the fixed rays'
      s_min the continuous minimum lies
A stretched design (design/ops.py shape_of) first gets its re-swept joint
limits (once per leg shape, a pool task per leg, cached); its tasks carry
that table. Every task gets the design its key names (key_design): the
results cached under a key are of one geometry, whichever design asked first.
"""

from __future__ import annotations

import asyncio
import copy
import hashlib
import math
import time

from space.jsjson import fixed, stringify

from .cache import MISSING
from .certbound import r9
from .evalrays import EvalRays
from .poses import reach_poses
from .spec import PARAMS, design_key, key_value

DESIGN = {"design"}


def r9v(v) -> list:
    return [float(fixed(x, 9)) for x in v]


def digest(x) -> str:
    return hashlib.sha1(stringify(x).encode()).hexdigest()


def summarize(home, rays) -> dict:
    """A ray set's summary (rays may be partial: valid is then false)."""
    stab = [home] + [x for r in rays for x in r["stab"]]
    faults = sum(1 for r in rays if (r.get("stop") or {}).get("cls") in DESIGN)
    return {"valid": not home.get("violation") and faults == 0, "faults": faults,
            "sMin": min((r["s"] for r in rays), default=math.inf),
            "sMean": sum(r["s"] for r in rays) / len(rays) if rays else math.nan,
            "sigmaMinWorst": min(x["sigmaMin"] for x in stab), "kappaWorst": max(x["kappa"] for x in stab)}


def key_design(d: dict, built: dict | None) -> dict:
    """The design its key names: a parameter whose key is the built twin's
    takes the built value, any other its 6 decimals."""
    out = {}
    for k, v in d.items():
        if k not in PARAMS:
            out[k] = v
            continue
        if not math.isfinite(v):
            raise ValueError(f"design {k}: {v}")
        x = key_value(v)
        out[k] = built[k] if built and k in built and key_value(built[k]) == x else float(x)
    return out


class Evaluator(EvalRays):
    def __init__(self, pool, cache, spec: dict, built: dict | None, legs: int, log=lambda _x: None, directions=None):
        if directions is None:
            from design.coverage import directions  # noqa: PLC0415 — the meshes' side loads on use
        self.pool, self.cache, self.spec, self.built, self.legs, self.log = pool, cache, spec, built, legs, log
        self.half, self.clear = spec["task"]["half"], spec["task"]["clear"]
        self.levels = {L: {**f, "dirs": directions(f["dirs"], f["seed"])} for L, f in spec["fidelity"].items()}
        self.workers = pool.size
        self.faults: dict = {}  # direction -> plate-caused stops seen (any level): ray order
        self.group = 0
        self.sweeps: dict = {}  # leg shape -> task of its joint-limit table
        self.count = {"run": {}, "reused": {}}  # rays run and reused per level

    def seen(self, d) -> int:
        return self.faults.get(r9(d), 0)

    def ray_key(self, dk, L, d) -> list:
        lv = self.levels[L]
        return ["ray", dk, r9v(d), lv["refine"], self.half, self.clear, lv["method"], lv.get("verify"),
                digest(lv["pairs"]) if lv.get("pairs") is not None else None]  # [] too (as the JS)

    def set_pairs(self, L, pairs):
        """A level's rays checked on the deciding part pairs only (funnel proxy)."""
        uniq = {"|".join(map(str, p)): p for p in pairs}
        self.levels[L]["pairs"] = [uniq[k] for k in sorted(uniq)]

    def ray_count(self) -> dict:
        return copy.deepcopy(self.count)

    def limits(self, design):
        from design.ops import shape_of  # noqa: PLC0415
        design = key_design(design, self.built)
        sh = self.built and shape_of(design, self.built)
        if not sh or not self.built:
            return None
        key = ["limits", sh["key"], design.get("e", self.built["e"])]
        sk = stringify(key)
        if sk not in self.sweeps:
            async def make():
                t = self.cache.get(key)
                if not t:
                    t0 = time.perf_counter()
                    rows = await asyncio.gather(*(self.pool.run({"kind": "limits", "design": design, "leg": leg})
                                                  for leg in range(self.legs)))
                    t = [x["row"] for x in rows]
                    self.cache.set(key, t)
                    self.log({"ev": "limits", "shape": sh["key"], "joints": rows[0]["joints"],
                              "ms": round(1e3 * (time.perf_counter() - t0))})
                return t
            task = asyncio.ensure_future(make())
            task.add_done_callback(lambda f, k=sk: self.sweeps.pop(k, None) if f.exception() else None)
            self.sweeps[sk] = task
        return self.sweeps[sk]

    async def run(self, task: dict, group=None):
        t = {**task, "design": key_design(task["design"], self.built)}
        lim = self.limits(t["design"])
        table = await lim if lim is not None else None
        return await self.pool.run({**t, "limits": table} if table else t, group)

    async def home(self, design):
        key = ["home", design_key(design), self.clear]
        h = self.cache.get(key)
        if not h:
            h = await self.run({"kind": "home", "design": design, "clear": self.clear})
            h = {"infeasible": h["infeasible"]} if h.get("infeasible") else {"home": h["home"], "plateRadius": h["plateRadius"]}
            self.cache.set(key, h)
        return h

    async def posed(self, kind, design, poses):
        """Pose-set results (stiffness, full model), keyed by a hash of the poses."""
        key = [kind, design_key(design), digest(poses)]
        v = self.cache.get(key, MISSING)
        if v is MISSING:
            v = (await self.run({"kind": kind, "design": design, "poses": poses}))[kind]
            self.cache.set(key, v)
        return v

    async def score(self, design, L, stop_on_fault=False):
        cov = await self.coverage(design, L, stop_on_fault)
        if cov.get("infeasible") or not cov["complete"]:
            return cov
        t0 = time.perf_counter()
        stiff = await self.posed("stiffness", design, reach_poses(cov["rays"], self.half))
        self.log({"ev": "stiffness", "level": L, "design": design, "ms": round(1e3 * (time.perf_counter() - t0))})
        return {**cov, "stiff": stiff}

    @staticmethod
    def rate(x, base):
        J = min(x["stiff"]["stiffT"] / base["stiff"]["stiffT"], x["stiff"]["stiffR"] / base["stiff"]["stiffR"])
        return {"J": J, "Q": J * (x["sMin"] / base["sMin"]) ** 2}

    async def full(self, design, L):
        cov = await self.coverage(design, L)
        return None if cov.get("infeasible") else await self.posed("full", design, reach_poses(cov["rays"], self.half))

    async def stiff_each(self, design, poses):
        key = ["stiffEach", design_key(design), digest(poses)]
        v = self.cache.get(key, MISSING)
        if v is MISSING:
            v = (await self.run({"kind": "stiffness", "design": design, "poses": poses, "each": True})).get("stiffness")
            self.cache.set(key, v)
        return v
