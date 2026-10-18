"""Boundary tracking (design/method/boundary.mjs, ported): the smallest valid
index of a validity predicate on the lattice 0..K-1 of the boundary
variable, taken as monotone (invalid below, valid above). A bracket (largest
known invalid lo, smallest known valid hi) shrinks to hi - lo = 1. The first
probes are a predicted pair (g, g-1); without a prediction the bracket
starts at the home floor (one collision check per probe: home-invalid is
invalid). Then galloping (doubling steps) away from the known side while the
other is open, then bisection.
  track(K, guess, floor, valid, nonmonotone) -> (k (None: none valid), probes)
  home_floor(K, home_valid) -> largest home-invalid index below the home
      threshold (bisection; -1 if index 0 is home-valid)
The predicates are coroutines; a pair of probes runs concurrently.
"""

from __future__ import annotations

import asyncio


async def home_floor(K: int, home_valid) -> int:
    lo, hi = -1, K
    while hi - lo > 1:
        mid = (lo + hi) >> 1
        if await home_valid(mid):
            hi = mid
        else:
            lo = mid
    return lo


async def track(K: int, guess, floor, valid, nonmonotone=lambda _v, _i: None) -> tuple[int | None, int]:
    lo, hi = -1, K
    up = down = 1
    probes = 0
    if guess is None:
        lo = await floor()
    while hi - lo > 1:
        if guess is not None and lo < guess < hi:
            ks = [guess, guess - 1] if guess - 1 > lo else [guess]
        elif hi == K:
            ks = [min(lo + up, K - 1)]
            up *= 2
        elif lo == -1:
            ks = [max(hi - down, 0)]
            down *= 2
        else:
            ks = [(lo + hi) >> 1]
        guess = None
        ok = await asyncio.gather(*(valid(k) for k in ks))
        probes += len(ks)
        for k, good in zip(ks, ok):
            if good:
                hi = min(hi, k)
            else:
                lo = max(lo, k)
        if lo >= hi:
            nonmonotone(hi, lo)
            lo = hi - 1  # the smallest valid probe stands; a lower valid one may exist
    return (None if hi == K else hi), probes
