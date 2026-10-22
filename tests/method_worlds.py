"""The synthetic worlds and scenarios of the JS twin (tests/method_worlds.mjs, deleted in ce37fe91; its answers are frozen in tests/fixtures/js/method_worlds.json), through the Python
port (design/method/): `run_all()` -> {scenario: {out, events}} without wall
times, as the JS prints them (tests/test_method_parity.py compares)."""

from __future__ import annotations

import asyncio
import json
import math
from typing import Any

from design.method.decide import decide
from design.method.funnel import Funnel
from design.method.jsonout import stringify
from design.method.search import Search
from design.method.spec import normalize

BUILT = {"r": 117.5, "beta": 8.9, "e": 5}
SPEC1 = {"name": "synthetic",
         "design": {"fixed": {"e": 5}, "free": {"r": {"lo": 90, "hi": 160, "step": 2.5}}, "boundary": {"beta": {"lo": 4, "hi": 29, "step": 0.1}}},
         "fidelity": {"screen": {"dirs": 20, "seed": 11, "refine": 3}, "certify": {"dirs": 200, "seed": 11, "refine": 6}}}
SPEC2 = {"name": "synthetic-funnel",
         "design": {"free": {"r": {"lo": 90, "hi": 160, "step": 2.5}, "e": {"lo": 0, "hi": 20, "step": 2.5}},
                    "boundary": {"beta": {"lo": 4, "hi": 29, "step": 0.1}}},
         "fidelity": {"proxy": {"dirs": 0, "seed": 11, "refine": 2}, "screen": {"dirs": 20, "seed": 11, "refine": 3},
                      "certify": {"dirs": 200, "seed": 11, "refine": 6}},
         "search": {"strategy": "funnel"}}
YOKES = {"type": "clearance", "kind": "leg-leg", "a": "legs/leg_0/rod_yoke/clamp_a", "b": "legs/leg_1/rod_yoke/clamp_a"}
FORK = {"type": "collision", "kind": "leg-plate", "a": "platform/moving_plate", "b": "legs/leg_2/fork/half_a"}
MOUNTS = {"type": "collision", "kind": "mount-mount", "a": "legs/leg_0/mount/body", "b": "legs/leg_1/mount/body"}


def js_round(x):
    return math.floor(x + 0.5)


def ceil_thr(r):
    return math.ceil((math.asin(36.4 / (2 * r)) * 180 / math.pi - 4) / 0.1 - 1e-9)


def k_of(beta):
    return js_round((beta - 4) / 0.1)


def rate(x, b):
    j = min(x["stiff"]["stiffT"] / b["stiff"]["stiffT"], x["stiff"]["stiffR"] / b["stiff"]["stiffR"])
    return {"J": j, "Q": j * (x["sMin"] / b["sMin"]) ** 2}


class WithRays:
    """The JS twin (tests/fake_rays.mjs, deleted in ce37fe91) withRays: four directions, the screen running the first two."""

    def __init__(self, res, fault, levels=None, n=4):
        self.res, self.fault, self.n = res, fault, n
        self.dirs = [[(1 if i < 6 else -1) if k == i % 6 else 0 for k in range(6)] for i in range(n)]
        self.count = 0
        lv = levels or {}
        self.levels = {**lv, "screen": {**lv.get("screen", {}), "dirs": self.dirs[:2], "method": "root"},
                       "certify": {**lv.get("certify", {}), "dirs": self.dirs, "method": "root"}}
        self.workers = 2

    def ray(self, d, L, i):
        M = "screen" if i < 2 else L
        x = self.res(d, M)
        return {"dir": self.dirs[i], "s": x["sMin"] * (1 + 0.1 * (i if i < 2 else i - 2)),
                "stop": {"type": "clearance", "cls": "design"} if not x["valid"] and i == self.fault(d, M) else None,
                "stab": [], "refined": i >= 2}

    def ray_count(self):
        return {"run": {"certify": self.count}, "reused": {}}

    async def rays(self, d, L, idx):
        self.count += len(idx)
        out: list[dict | None] = [None] * len(self.levels[L]["dirs"])
        for i in idx:
            out[i] = self.ray(d, L, i)
        return out

    async def peek(self, d, L):
        if L == "screen":
            return [self.ray(d, L, i) for i in range(2)]
        return [self.ray(d, L, i) if i < 2 else None for i in range(self.n)]

    async def ik(self, *_a):
        return [{"s": math.inf, "stop": None} for _ in self.dirs]

    async def stiff_each(self, d, poses):
        x = self.res(d, "certify")
        return [{"stiffT": x["stiff"]["stiffT"] * h, "stiffR": x["stiff"]["stiffR"] * h}
                for h in (1.5 if all(v == 0 for v in p) else 1 for p in poses)]

    async def worst(self, *_a):
        return {}

    def rate(self, x, b):
        return rate(x, b)

    async def coverage(self, d, L, stop_on_fault=False):
        c = self.res(d, L)
        return {**c, "rays": [self.ray(d, L, i) for i in range(self.n)]} if L == "certify" else c


class World1(WithRays):
    def __init__(self, none=False):
        self.none = none
        super().__init__(self.res1, lambda d, L: 3 if L == "certify" and d["r"] == 117.5 and k_of(d["beta"]) == self.thr(117.5, "screen") else 0)

    def thr(self, r, L):
        return (1e9 if self.none and r < 140 else 0) + ceil_thr(r) + (1 if L == "certify" and r == 117.5 else 0)

    def res1(self, d, L):
        Q = 1 - ((d["r"] - (150 if self.none else 115)) / 20) ** 2
        J = d["r"] / 120
        s = math.sqrt(max(Q, 1e-6) / J) * (1.001 if L == "screen" else 1)
        return {"design": d, "valid": k_of(d["beta"]) >= self.thr(d["r"], L), "complete": True, "sMin": s, "sMean": s,
                "plateRadius": 140, "stiff": {"stiffT": J, "stiffR": J + 1}}

    async def home(self, d):
        return {"home": {"violation": {"cls": "design"} if k_of(d["beta"]) < self.thr(d["r"], "screen") - 15 else None}}

    async def score(self, d, L):
        if d.get("baseline"):
            return {"sMin": 1, "stiff": {"stiffT": 1, "stiffR": 2}, "design": d}
        return self.res1(d, L)


class World2(WithRays):
    SCALE = {"proxy": 0.99, "screen": 1.001, "certify": 1}

    def __init__(self, low=YOKES, fac=lambda _r: 1, flush=lambda _r: None):
        self.low, self.fac, self.flush = low, fac, flush
        proxy = {}
        super().__init__(self.res2, lambda d, L: 3 if L == "certify" and d["r"] == 117.5 and k_of(d["beta"]) == self.thr(117.5, "screen") else 0,
                         levels={"proxy": proxy, "screen": {}, "certify": {}})

    def set_pairs(self, L, p):
        self.levels[L]["pairs"] = p

    @staticmethod
    def thr(r, L):
        return ceil_thr(r) + (1 if L == "certify" and r == 117.5 else 0)

    def at_home(self, d):
        f = self.flush(d["r"]) if k_of(d["beta"]) < self.thr(d["r"], "screen") else None
        return {**f, "cls": "design"} if f else None

    @staticmethod
    def Q(d):
        return 1 - ((d["r"] - 115) / 20) ** 2 - ((d["e"] - 10) / 10) ** 2

    @staticmethod
    def J(d):
        return (d["r"] / 120) * (1 + (10 - d["e"]) / 100)

    def res2(self, d, L):
        h = self.at_home(d)
        if h:
            return {"design": d, "valid": False, "complete": True, "sMin": 0, "plateRadius": 140, "home": {"violation": h},
                    "stiff": {"stiffT": self.J(d), "stiffR": 3}, "rays": [{"s": 0, "stop": h}]}
        valid = k_of(d["beta"]) >= self.thr(d["r"], "screen" if L == "proxy" else L)
        s = math.sqrt(max(self.Q(d), 1e-6) / self.J(d)) * self.SCALE[L] * (self.fac(d["r"]) if L == "certify" else 1)
        return {"design": d, "valid": valid, "complete": True, "sMin": s, "plateRadius": 140,
                "stiff": {"stiffT": self.J(d), "stiffR": 3},
                "rays": [{"s": s, "stop": None if valid else {**(self.low if d["r"] <= 112.5 else YOKES), "cls": "design"}},
                         {"s": s, "stop": {"type": "joint", "cls": "range", "joint": "R1"}}]}

    async def home(self, d):
        v = self.at_home(d)
        if v is None and k_of(d["beta"]) < self.thr(d["r"], "screen") - 15:
            v = {"cls": "design"}
        return {"home": {"violation": v}}

    async def score(self, d, L):
        return self.res2(d, L)


def _strip(x) -> Any:
    if isinstance(x, dict):
        return {k: _strip(v) for k, v in x.items() if k not in ("ms", "t")}
    if isinstance(x, list):
        return [_strip(v) for v in x]
    return x


B2 = {"r": 120, "beta": 9, "e": 5}


def _decide(ev, spec, log):
    return decide(ev, Search(ev, spec, log), spec, {**BUILT, "baseline": True}, log)


SCENARIOS = {
    "decideGrid": lambda log: _decide(World1(), normalize({**SPEC1, "search": {"strategy": "grid"}}, BUILT), log),
    "decideGolden": lambda log: _decide(World1(), normalize(SPEC1, BUILT), log),
    "decideNone": lambda log: _decide(World1(none=True), normalize(SPEC1, BUILT), log),
    "funnel": lambda log: Funnel(World2(), normalize(SPEC2, BUILT), log).run(B2),
    "funnelFork": lambda log: Funnel(World2(low=FORK), normalize({**SPEC2, "search": {"strategy": "funnel", "calibrate": "start"}}, BUILT), log).run(B2),
    "funnelFlush": lambda log: Funnel(World2(low=FORK, flush=lambda r: FORK if r == 120 else MOUNTS if r == 115 else None),
                                      normalize({**SPEC2, "search": {"strategy": "funnel", "calibrate": "start"}}, BUILT), log).run(B2),
    "funnelFac": lambda log: Funnel(World2(fac=lambda r: 1 - 0.05 * (125 - r) / 2.5 if r < 125 else 1), normalize(SPEC2, BUILT), log).run(B2),
}


# the worlds' data (the frozen JS answers are keyed on it, tests/jsfixture.py); their
# functions and World classes are not: changing those loses the JS reference
WORLDS = {"built": BUILT, "spec1": SPEC1, "spec2": SPEC2, "b2": B2, "yokes": YOKES, "fork": FORK, "mounts": MOUNTS}


def run(make) -> dict:
    async def go():
        asyncio.get_running_loop().set_task_factory(asyncio.eager_task_factory)  # JS: an async function runs to its first await
        events = []
        out = await make(events.append)
        return {"out": out, "events": events}
    return _strip(json.loads(stringify(asyncio.run(go()))))


def run_all() -> dict:
    return {name: run(make) for name, make in SCENARIOS.items()}


if __name__ == "__main__":
    print(stringify(run_all()))
