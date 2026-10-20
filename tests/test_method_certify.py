"""design/method/certify.py on synthetic evaluators (no meshes), ported from
tests/certify.test.mjs: the bound never falls below the certify Q and
tightens to it; a point whose certify boundary is one β step above the
screen's is not dropped on the lower design's bound; a stalled β_k+1 is left
for β_k; k's moves and their checks; the caps."""

import asyncio
import math
import sys
from pathlib import Path
from types import EllipsisType

import pytest

from design.method.certify import Certifier
from design.method.decide import decide
from design.method.search import Search
from design.method.spec import normalize
from space.jsjson import fixed

sys.path.insert(0, str(Path(__file__).resolve().parent))
from method_worlds import WithRays, js_round  # noqa: E402

SPEC = {"name": "synthetic-certify",
        "design": {"fixed": {"e": 5}, "free": {"r": {"lo": 110, "hi": 130, "step": 5}}, "boundary": {"beta": {"lo": 4, "hi": 29, "step": 0.1}}},
        "fidelity": {"screen": {"dirs": 0, "seed": 11, "refine": 3}, "certify": {"dirs": 0, "seed": 11, "refine": 6}},
        "search": {"strategy": "grid"}}
BUILT = {"r": 120, "beta": 9, "e": 5}
INF = math.inf


def arun(coro_fn):
    async def go():
        asyncio.get_running_loop().set_task_factory(asyncio.eager_task_factory)
        return await coro_fn()
    return asyncio.run(go())


def test_the_bound_stays_above_the_certify_q_and_reaches_it_once_every_ray_ran():
    S, K = [0.9, 0.8, 0.95, 0.6, 1.2, 0.85], [1.3, 1.1, 1.2, 1.25, 0.9, 1.4]
    SB, KB = [0.7, 0.75, 0.8, 1.3, 1.2, 0.72], [1, 1.05, 1.1, 1.5, 1.6, 1.02]
    dirs = [[1 if k == i else 0 for k in range(6)] for i in range(6)]

    def ray(i, s=S):
        return {"dir": dirs[i], "s": s[i], "stop": None, "stab": [], "refined": True}

    def at(p, k):
        i = next((n for n, v in enumerate(p) if v != 0), -1)
        return 2 if i < 0 else k[i]

    class Ev:
        levels, workers = {"screen": {"dirs": []}, "certify": {"dirs": dirs, "method": "root"}}, 1

        async def home(self, _d):
            return {"home": {"violation": None}}

        async def ik(self, *_a):
            return [{"s": s + 0.3} for s in S]

        async def peek(self, *_a):
            return [None] * 6

        async def rays(self, _d, _L, idx):
            return [ray(i) if i in idx else None for i in range(6)]

        async def stiff_each(self, d, poses):
            k = KB if d.get("baseline") else K
            return [{"stiffT": at(p, k), "stiffR": 2 * at(p, k)} for p in poses]

        async def coverage(self, *_a, **_k):
            return {"rays": [ray(i, SB) for i in range(6)]}
    exact = min(K) * min(S) ** 2

    async def go():
        C = Certifier(Ev(), normalize(SPEC, BUILT), {"design": {**BUILT, "baseline": True}, "sMin": 1, "stiff": {"stiffT": 1, "stiffR": 2}})
        await C.init()

        async def cert(_k):
            return {"Q": exact, "J": min(K), "k": 0}
        p = await C.add("x", lambda _k: {"r": 120}, 0, 1, cert)
        await C.run()
        return p
    p = arun(go)
    assert p.result is not None
    assert p.result["Q"] == exact and len(p.history) == 4  # two rays per step (one worker, one open point)
    assert all(b >= exact for b in p.history) and all(b < a for a, b in zip(p.history, p.history[1:]))
    assert p.history[-1] == exact and p.history[0] > exact * 1.5


def test_a_point_is_not_dropped_while_the_next_beta_could_carry_a_higher_q():
    def k(beta):
        return js_round((beta - 4) / 0.1)

    def thr_s(_r):
        return k(9)

    def thr(r, L):
        return thr_s(r) + (1 if L == "certify" and r == 120 else 0)
    q = {110: 0.8, 115: 1, 120: 0.975, 125: 0.9, 130: 0.7}

    def Q(d):
        return q[d["r"]] + (0.15 * (d["beta"] - 9) if d["r"] == 120 else 0)

    def res(d, L):
        if d.get("baseline"):
            return {"design": d, "valid": True, "complete": True, "sMin": 1, "stiff": {"stiffT": 1, "stiffR": 2}}
        J = d["r"] / 120
        return {"design": d, "valid": k(d["beta"]) >= thr(d["r"], L), "complete": True, "sMin": math.sqrt(Q(d) / J),
                "stiff": {"stiffT": J, "stiffR": 2 * J + 1}}

    class Ev(WithRays):
        async def home(self, d):
            return {"home": {"violation": {"cls": "design"} if k(d["beta"]) < thr_s(d["r"]) - 15 else None}}

        async def score(self, d, L):
            return res(d, L)
    ev = Ev(res, lambda d, L: 3 if L == "certify" and d["r"] == 120 and k(d["beta"]) == thr_s(120) else 0)
    spec, events = normalize(SPEC, BUILT), []
    out = arun(lambda: decide(ev, Search(ev, spec, events.append), spec, {**BUILT, "baseline": True}, events.append))
    assert [[e["r"], e["from"], e["to"]] for e in events if e["ev"] == "certify-shift"] == [[120, k(9), k(9.1)]]
    assert all(e["beta"] == float(fixed(4 + 0.1 * e["k"], 6)) for e in events if e["ev"] == "certify-step")
    assert out["pick"]["design"]["r"] == 120 and out["pick"]["design"]["beta"] == 9.1
    row = next(r for r in out["certify"] if r["r"] == 120)
    assert row["shifts"] == [{"from": k(9), "to": k(9.1)}] and row["rise"] == 1
    assert out["boundViolations"] == [] and len(out["certify"]) < 5


class CWorld:
    """Certifier worlds on lattice points: D[id][k] = {home, s, fault, cached,
    screen, ik} (certify.test.mjs cworld). Unit stiffness and a unit baseline: B = s̄²."""

    def __init__(self, D, n=24, workers=2):
        self.D, self.events, self.calls = D, [], []
        self.dirs = [[((1 if i % 12 < 6 else -1) * (1 + i // 12)) if k == i % 6 else 0 for k in range(6)] for i in range(n)]
        self.levels = {"screen": {"dirs": self.dirs[:2], "method": "root"}, "certify": {"dirs": self.dirs, "method": "root"}}
        self.workers = workers
        self.C = Certifier(self, normalize(SPEC, BUILT), {"design": {"baseline": True}, "sMin": 1, "stiff": {"stiffT": 1, "stiffR": 1}},
                           self.events.append)

    def of(self, d):
        return self.D[d["id"]][d["k"]]

    def ray(self, d, i):
        s = self.of(d)["s"]
        return {"dir": self.dirs[i], "s": s[i] if isinstance(s, list) else s, "stab": [], "refined": True,
                "stop": {"type": "clearance", "cls": "design"} if self.of(d).get("fault") == i else None}

    async def home(self, d):
        return {"home": {"violation": {"cls": "design"} if not d.get("baseline") and self.of(d).get("home") == "home" else None}}

    async def ik(self, d, _L):
        ik = self.of(d).get("ik")
        return [{"s": ik[i] if ik else INF} for i in range(len(self.dirs))]

    async def peek(self, d, L):
        if L == "screen":
            sc = self.of(d).get("screen") or []
            return [{"dir": self.dirs[i], "stop": {"type": "collision", "cls": "range"}, "stab": [], "refined": True, **sc[i]}
                    if i < len(sc) and sc[i] else None for i in range(2)]
        return [self.ray(d, i) if i in (self.of(d).get("cached") or []) else None for i in range(len(self.dirs))]

    async def rays(self, d, _L, idx):
        return [self.ray(d, i) if i in idx else None for i in range(len(self.dirs))]

    async def stiff_each(self, _d, poses):
        return [{"stiffT": 1, "stiffR": 1} for _ in poses]

    async def coverage(self, *_a, **_k):
        return {"rays": [{"dir": d, "s": 1 + 0.01 * i, "stop": None} for i, d in enumerate(self.dirs)]}

    async def add(self, id_, k0, kC: int | None | EllipsisType = ...):
        kC = k0 if kC is ... else kC

        async def certify(k):
            self.calls.append([id_, k])
            if kC is None:
                return None
            s = self.D[id_][kC]["s"]
            return {"Q": min(s if isinstance(s, list) else [s]) ** 2, "J": 1, "k": kC}
        return await self.C.add(id_, lambda k: {"id": id_, "k": k}, k0, len(self.D[id_]), certify)


def test_a_stalled_next_beta_leaves_the_point_to_beta_k():
    w = CWorld({"a": [{"home": "home", "s": 1}, {"s": 1}, {"s": 1.2}],
                "b": [{"home": "home", "s": 1}, {"s": [0.9] + [1] * 23}, {"s": 0.995}]})

    async def go():
        await w.add("a", 1)
        await w.C.run()
        b = await w.add("b", 1)
        await w.C.run()
        return b
    b = arun(go)
    assert b.result is not None
    assert b.result["Q"] == 0.81 and b.k == 1
    on = [e["on"] for e in w.events if e["ev"] == "certify-step" and e["id"] == "b"]
    assert on[:3] == [1, 2, 2] and all(k == 1 for k in on[3:])
    assert [[e["id"], e["k"]] for e in w.events if e["ev"] == "certify-stall"] == [["b", 2]]
    assert b.rays == 24 + 8


def test_k_moves_and_their_checks():
    w = CWorld({
        "a": [{"home": "home", "s": 1}, {"s": 1}, {"s": 1.2}],
        "c": [{"home": "home", "s": 1}, {"s": [0.9] + [1] * 23}, {"s": 1, "fault": 0}, {"s": 1}],
        "d": [{"home": "home", "s": 1}, {"s": 1}, {"home": "home", "s": 1}],
        "e": [{"s": 1}, {"s": 1, "fault": 5, "cached": [5]}, {"s": 1}],
        "g": [{"s": 1}, {"s": 1}],
        "h": [{"home": "home", "s": 1}, {"s": 1, "fault": 2, "cached": [2]}],
        "m": [{"home": "home", "s": 1}, {"s": 1, "fault": 5, "cached": [5]}, {"home": "home", "s": 1}, {"s": 1}],
        "x": [{"home": "home", "s": 1}, {"s": [0.9] + [1] * 23}, {"s": 1, "fault": 0}, {"s": 0.5}],
        "n": [{"home": "home", "s": 1}, {"s": 1}, {"s": 1}],
        "z": [{"home": "home", "s": 1}, {"s": 1, "fault": 5, "cached": [5]}, {"s": 1, "fault": 5, "cached": [5]}],
        "dn": [{"home": "home", "s": 1}, {"s": 1}, {"home": "home", "s": 1}]})
    C, ev = w.C, w.events

    async def go():
        await w.add("a", 1)
        await C.run()
        pts = {i: await w.add(i, 1, kc) for i, kc in [("c", 3), ("d", ...), ("e", 2), ("g", ...), ("h", ...), ("m", 3), ("x", 3), ("n", None)]}
        await w.add("z", 1)
        pts["dn"] = await w.add("dn", 1, None)
        early = {"g": C.bound_of("g"), "e": C.bound_of("e"), "d": C.bound_of("d")}
        await C.run()
        return pts, early
    p, early = arun(go)
    assert p["m"].shifts == [{"from": 1, "to": 2}, {"from": 2, "to": 3}]
    assert early["g"] == INF and early["d"] == INF and math.isfinite(early["e"])
    assert p["h"].Q == -INF and C.summary(p["h"])["none"]
    assert any(e["ev"] == "certified" and e["id"] == "h" and e["Q"] is None for e in ev)
    assert p["e"].proof == "shift" and p["e"].k == 2
    assert [[e["id"], e["k"], bool(e.get("tracked"))] for e in ev if e["ev"] == "nonmonotone"] == [["d", 2, True], ["m", 2, False], ["dn", 2, True]]
    assert p["d"].shifts == [] and p["d"].rays == 0 and next(c for c in w.calls if c[0] == "d") == ["d", 1]
    assert p["g"].rays == 0 and next(c for c in w.calls if c[0] == "g") == ["g", 1]
    assert not any(c[0] == "h" for c in w.calls) and p["c"].shifts == [{"from": 1, "to": 3}]
    assert p["n"].result is None and C.summary(p["n"])["none"]
    assert not p["x"].result and C.bound_of("x") < 0.98
    v = C.violations()
    assert [[x["id"], x["k"], x["rise"], x["certified"], x["proof"]] for x in v] == [
        ["c", 3, 2, True, "home"], ["m", 3, 2, True, "home"], ["x", 3, 2, False, "home"], ["z", 3, 2, False, "home"]]
    vx, vz = next(x for x in v if x["id"] == "x"), next(x for x in v if x["id"] == "z")
    assert vx["Q"] is None and not vx["none"] and math.isfinite(vx["ub"]) and vz["none"] and vz["ub"] == -INF
    sdn = C.summary(p["dn"])
    assert sdn["none"] and sdn["ub"] == INF and sdn["ub0"] == INF
    assert all("k" not in e for e in ev if e["ev"] == "certified" and e["Q"] is None)


def test_caps_the_screen_rays_hi_its_s_when_empty_and_the_ik_stop_plus_tol():
    def at(s, i):
        return [s if n == i else 1 for n in range(24)]
    w = CWorld({
        "hi": [{"home": "home", "s": 1}, {"s": at(0.505, 0), "screen": [{"s": 0.5, "hi": 0.51}]}, {"s": 1}],
        "empty": [{"home": "home", "s": 1}, {"s": at(0.45, 1), "screen": [None, {"s": 0.45, "hi": 0.44}]}, {"s": 1}],
        "ik": [{"home": "home", "s": 1}, {"s": at(0.55, 2), "ik": at(0.55, 2)}, {"s": 1}],
        "nohi": [{"home": "home", "s": 1}, {"s": 1, "screen": [{"s": 0.5}]}, {"s": 1}],
        "unref": [{"home": "home", "s": 1}, {"s": 1, "screen": [{"s": 0.5, "refined": False}]}, {"s": 1}]})

    async def go():
        out = {}
        for id_ in ("hi", "empty", "ik"):
            await w.add(id_, 1)
            out[id_] = next(e for e in w.events if e["ev"] == "certify-add" and e["id"] == id_)["B"]
        for id_, msg in (("nohi", "without hi"), ("unref", "not reused")):
            with pytest.raises(RuntimeError, match=msg):
                await w.add(id_, 1)
        return out
    B = arun(go)
    for id_, cap, q in (("hi", 0.51, 0.505), ("empty", 0.45, 0.45), ("ik", 0.55 + 1e-6, 0.55)):
        assert B[id_] == cap ** 2 and B[id_] >= q ** 2, id_
