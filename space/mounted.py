"""A mount–mount pair (space/collide.py check): the mounts are bolted to the
plate, so two of different legs never move relative to each other; such a
pair is decided once at its relative placement and its result carried along."""

from __future__ import annotations

import numpy as np


def carried(C, n, R, t, state, tf, margin):
    """A mount–mount pair: decided once at its relative placement, carried along."""
    i, k = C.pairs[n][:2]
    rel = (R[i].T @ R[k], R[i].T @ (t[k] - t[i]))
    hit = C._rigid.get((n, margin))
    if hit is None or not (np.abs(hit[1][0] - rel[0]).max() <= 1e-9  # allclose(atol 1e-9), 10× cheaper
                           and np.abs(hit[1][1] - rel[1]).max() <= 1e-9):
        hit = (C.pair(n, R, t, state, tf, margin), rel, (R[i], t[i]))
        C._rigid[(n, margin)] = hit
    res, _, (R0, t0) = hit
    if res is None:
        return None
    move = lambda x: (np.asarray(x).reshape(-1, 3) - t0) @ R0 @ R[i].T + t[i]  # noqa: E731 (then -> now)
    out = dict(res)
    if "count" in res:
        out["segs"] = move(res["segs"]).reshape(-1, 6)
        out["center"] = move(res["center"])[0]
    else:
        out["pa"], out["pb"] = move(res["pa"])[0], move(res["pb"])[0]
    return out
