"""The way out by the cranks: from a rest the pose-space ways out cannot leave (host/safety/escape.py), the six
cranks turned together on a straight line in crank space to the target's angles, the platform following.

Why (2026-12-01, the REAL machine): released at z 135 mm it came to rest at [-15.2, 4.1, 65.6, 8.4°, 29.0°, -43.7°],
the rod lines near singular (σ_min 0.306 < 0.330). Every pose-space way home was refused: down the deficits reached
the space, but the space with the 1.5 mm error ball is cut there (L2 × L3 rod yokes need 3–4 mm with the error at
s 0.25–0.36 of the crank line, 1.6 mm at nominal), so no straight or axis-group route crossed it. The crank line
home kept every nominal clearance (none under the margin past s 0.1) and its forward kinematics converged at every
sample: the user's point, "the legs just go back to pose 0 slowly".

The line is certified as any way out is (host/safety/wayout.py `Exit`: nominal geometry, no deficit grows, nothing
new touches): what is driven is the pose polyline through the line's points every CHUNK samples, and that polyline
is what is sampled (WAY_STEP apart) and fed to the rule, not the curve. It is a way out, not a move in the space:
it ends at the first point from which the caller's in-space route to the target is certified, or at the target.
"""

from __future__ import annotations

from collections.abc import Callable
from typing import cast

import numpy as np
from numpy.typing import ArrayLike, NDArray

from kin.crank import CrankIK
from space.runtime import Space
from space.space import FAST

from .wayout import WAY_STEP, Exit

CHUNK = 4  # samples between two points driven through (a pose line between them, sampled again)
TRY = 8  # samples between two tries of the in-space route from where the line is
MAX_SAMPLES = 3000  # 450 mm / deg of travel at most


def by_cranks(mover: Space, ik: CrankIK, start: ArrayLike, target: ArrayLike, margin: float,
              cancelled: Callable[[], bool], progress: Callable[[str, float], None],
              route_from: Callable[[NDArray[np.float64]], list[NDArray[np.float64]]]) -> list[NDArray[np.float64]]:
    """Waypoints [start, …, target]: along the crank line (start's angles to target's, each on the pose-0
    branch) while the rule holds, then the in-space route `route_from(c)` (its waypoints after c, ending at
    the target) from the first point c it certifies. ValueError: refused (why)."""
    a, b = np.asarray(start, float), np.asarray(target, float)
    # kin/crank.py is untyped (outside the strict set): its two calls typed here
    solve = cast(Callable[[NDArray[np.float64]], NDArray[np.float64]], ik.solve)  # pyright: ignore[reportUnknownMemberType]
    forward = cast(Callable[..., NDArray[np.float64]], ik.forward)  # pyright: ignore[reportUnknownMemberType]
    qa, qb = solve(a), solve(b)
    rule, step = Exit(margin), np.array([WAY_STEP[0]] * 3 + [WAY_STEP[1]] * 3)
    m = mover
    m.reset()
    n = 0

    def feed(y: NDArray[np.float64]) -> None:
        nonlocal n
        if cancelled():
            raise ValueError(f"the way out by the cranks was cancelled after {n} samples")
        if n >= MAX_SAMPLES:
            raise ValueError(f"the way out by the cranks is longer than {MAX_SAMPLES} samples")
        rep = m.report(y)
        if "reach" in rep:
            raise ValueError(f"the way out by the cranks leaves the legs' reach (leg {rep['reach']}) after {n} samples")
        if why := rule.feed(rep):
            raise ValueError(f"the way out by the cranks: {why} after {n} samples")
        n += 1

    feed(a)
    points, x, s, ds = [a.copy()], a.copy(), 0.0, 1.0 / 64
    while s < 1.0:
        nxt, s2 = None, s
        while nxt is None:  # the next point: CHUNK samples of pose travel at most
            s2 = min(1.0, s + ds)
            try:
                y = forward(qa + s2 * (qb - qa), guess=x, chord=False)
            except ValueError:
                raise ValueError(f"no pose fits the cranks at {100 * s2:.0f} % of the way by the cranks") from None
            if np.abs((y - x) / step).max() > CHUNK and ds > 1e-6:
                ds /= 2
                continue
            nxt = y
        span = np.abs((nxt - x) / step).max()  # in samples
        k = max(1, int(np.ceil(span)))
        for i in range(1, k + 1):  # the pose line driven between the two points
            feed(x + (nxt - x) * i / k)
        x, s = nxt, s2
        points.append(x.copy())
        progress("by the cranks", s)
        if span < CHUNK / 2:
            ds *= 1.5
        if s < 1.0 and len(points) % (TRY // CHUNK or 1) == 0 and rule.clear:
            m.reset()
            if m.check(x, FAST) is None:
                try:
                    rest = route_from(x)
                except ValueError:
                    rest = None
                m.reset()
                if rest is not None:
                    return points + rest
    points[-1] = b
    return points
