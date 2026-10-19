"""The certificate (decide.py, funnel.py stage 3): which screened points to
certify, and how many certify rays each needs before it can be dropped. The
bound B(D) of one design, its proof and the ray order are certbound.py's.

Point x. Its certify Q is its certify boundary design's, β_C(x). With k the
lowest β index not shown invalid at the certify level (first the screen
boundary), x is bounded by
  B*(x) = max(B(β_k), B(β_k+1))   while β_k is not shown valid,
        = Q_C(β_k)                once all its rays ran with no plate-caused stop;
β_k-1 is shown invalid at the certify level first (the home check, or a
certify ray in a direction where the screen stopped plate-caused there). A
plate-caused stop at β_k (or β_k+1: validity is monotone in β, the boundary
premise) moves k up. Premise (2): β_C(x) <= β_k+1. Q_C(β_k+1) can exceed
Q_C(β_k) (plate-e5 r117.5: 0.980 at 8.9, 0.971 at 8.8), so B(β_k) alone is
no bound of x. Checked (violations(), decide.py's boundViolations): rise =
k − the screen boundary (in steps) must be <= 1 on every point, certified
or not — else dropping it at its screen boundary would have broken (2) —
and no B* a certified point had (`history`) may be below its certified Q.
A dead β_k+1 (home invalid or infeasible) above a β_k not shown invalid
breaks the monotone premise: logged nonmonotone, and the point is certified
by boundary tracking (B* = ∞), as one with no proof for β_k-1.

Schedule: the open points (B* >= (1 - tie)·best certified Q) by B*, the two
highest each step, 2·workers certify rays between them: of β_k while
B(β_k) reaches the band (towards its validity), else of β_k+1 — until a
step on β_k+1 leaves its bound where it was (it is likely at its certify Q,
in the band); then of β_k, which ends the point either way (a stop moves k;
valid, its Q is below the band).
"""

from __future__ import annotations

import asyncio

from .certbound import INF, Bounds, Point, is_fault, r9


class Certifier(Bounds):
    async def add(self, id_, at, k0: int, K: int, certify) -> Point:
        """Point: at(k) its design at β index k, k0 its screen boundary index, K
        the lattice size, certify(k) -> its certify-level result (boundary
        tracking from k; once β_k ran fully, its rays are cached)."""
        p = Point(id_, at, K, certify, k0)
        self.points[id_] = p
        p.proof = await self.prove(p, k0 - 1)
        await self.place(p, k0)
        await self.settle(p)
        if not p.proof and p.shifts:
            p.proof = "shift"  # a stop at the screen boundary: β_k-1 is invalid
        p.history.append(self.bstar(p))
        self.log({"ev": "certify-add", "id": id_, "k": p.k, "proof": p.proof, "bound": self.bstar(p),
                  "B": self.bound(p.cur), "Bnext": self.bound(p.nxt)})
        if not p.cur:
            self.log({"ev": "certified", "id": id_, "Q": None, "rays": 0})  # no valid β (no k: it would read as a β)
        return p

    async def prove(self, p: Point, k: int):
        """β_k-1 invalid at the certify level: its home check, or a screen
        plate-caused direction rerun at the certify level."""
        if k < 0:
            return "floor"
        d = p.at(k)
        h = await self.ev.home(d)
        if h.get("infeasible") or h["home"].get("violation"):
            return "home"
        for ray in [r for r in await self.ev.peek(d, "screen") if is_fault(r)]:
            i = self.c_index.get(r9(ray["dir"]))
            if i is not None and is_fault((await self.ev.rays(d, "certify", [i]))[i]):
                return "ray"
        return None

    async def place(self, p: Point, k: int):
        p.k = k
        p.cur, p.nxt = await asyncio.gather(self.design(p.at(k)) if k < p.K else _none(),
                                            self.design(p.at(k + 1)) if k + 1 < p.K else _none())

    def bstar(self, p: Point) -> float:
        if p.Q is not None:
            return p.Q
        if not p.proof or (p.nxt and p.nxt.dead):
            return INF  # β_k-1 not shown invalid, or nonmonotone: certify it
        return max(self.bound(p.cur), self.bound(p.nxt))

    def valid(self, st) -> bool:
        return bool(st) and st.done == self.n and not st.fault

    async def settle(self, p: Point):
        """A plate-caused stop at β_k moves k up by one; at β_k+1 by two. A dead
        β_k+1 is no stop: nonmonotone. Past the lattice: no valid β."""
        while True:
            if p.cur and p.cur.dead:
                self.log({"ev": "nonmonotone", "level": "certify", "id": p.id, "k": p.k, "dead": p.cur.dead})
            if p.cur and not p.cur.fault and p.nxt and p.nxt.dead:
                self.log({"ev": "nonmonotone", "level": "certify", "id": p.id, "k": p.k + 1, "dead": p.nxt.dead,
                          "tracked": True})  # B* = ∞
                break
            if not p.cur or not (p.cur.fault or (p.nxt and p.nxt.fault)):
                break
            to = p.k + (2 if p.nxt and p.nxt.fault and not p.cur.fault else 1)
            p.shifts.append({"from": p.k, "to": to})
            self.log({"ev": "certify-shift", "id": p.id, "from": p.k, "to": to})
            if to == p.k + 1:
                p.cur, p.k = p.nxt, to
                p.nxt = await self.design(p.at(to + 1)) if to + 1 < p.K else None
            else:
                await self.place(p, to)
        if not p.cur:
            p.Q = -INF

    async def step_point(self, id_, thr: float, size: int) -> str:
        """One step of point id against the band threshold thr, `size` rays ->
        'certified' | 'none' (no valid β left) | 'step'."""
        p = self.points[id_]
        if self.bstar(p) == INF or self.valid(p.cur):  # certify (tracking resolves an unproven β_k-1)
            p.result = await p.certify(p.k)
            p.Q = p.result["Q"] if p.result else -INF
            if p.result and p.result.get("k") is not None:
                p.k = p.result["k"]
            return "certified" if p.result else "none"
        # β_k while it reaches the band (or β_k+1 is gone, fully run or stalled), else β_k+1
        st = p.cur if (self.bound(p.cur) >= thr or not p.nxt or p.nxt.done == self.n or p.stalled) else p.nxt
        k, was = p.k, self.bound(p.nxt)  # before settle moves k
        on = k + (0 if st is p.cur else 1)
        p.rays += await self.advance(st, size)
        await self.settle(p)
        if p.k != k:
            p.stalled = False
        elif st is p.nxt and not (self.bound(p.nxt) < was):
            p.stalled = True
            self.log({"ev": "certify-stall", "id": id_, "k": k + 1, "B": self.bound(p.nxt)})
        p.history.append(self.bstar(p))
        self.log({"ev": "certify-step", "id": id_, "k": p.k, "rays": p.rays, "on": on, "B": self.bound(p.cur),
                  "Bnext": self.bound(p.nxt)})
        return "step" if p.cur else "none"

    async def run(self):
        """Certify best-first until no open point remains (a point added later
        reopens the loop through run())."""
        while True:
            thr = (1 - self.tie) * self._best
            open_ = sorted([p for p in self.points.values() if p.Q is None and self.bstar(p) >= thr and self.bstar(p) > -INF],
                           key=lambda p: -self.bstar(p))
            if not open_:
                return
            now = open_[:2]
            size = -(-2 * self.step // len(now))

            async def one(p):
                r = await self.step_point(p.id, thr, size)  # noqa: B023 (gathered within this iteration)
                if r == "certified":
                    self._best = max(self._best, p.Q)
                    self.log({"ev": "certified", "id": p.id, "k": p.k, "Q": p.Q, "J": p.result["J"],
                              "ub": min(p.history), "rays": p.rays})
                elif r == "none":
                    self.log({"ev": "certified", "id": p.id, "Q": None, "rays": p.rays})
            await asyncio.gather(*(one(p) for p in now))

    def summary(self, p: Point) -> dict:
        """rise: k - k0, the certify boundary's for a certified point, else the current k's."""
        return {"id": p.id, "k": p.k, "rise": p.k - p.k0, "bound": self.bstar(p), "ub": min(p.history),
                "ub0": p.history[0], "proof": p.proof, "shifts": p.shifts, "rays": p.rays,
                "certified": bool(p.result), "none": p.Q == -INF}

    def violations(self) -> list:
        """Premise (2) broken: a point whose k rose more than one step, or a
        certified Q above a bound the point had."""
        return [{"id": p.id, "k": p.k, "Q": p.result["Q"] if p.result else None, "ub": min(p.history),
                 "rise": p.k - p.k0, "proof": p.proof, "certified": bool(p.result), "none": p.Q == -INF}
                for p in self.points.values() if p.k - p.k0 > 1 or (p.result and p.result["Q"] > min(p.history))]

    def bound_of(self, id_) -> float:
        return self.bstar(self.points[id_])

    def best(self) -> float:
        return self._best


async def _none():
    return None
