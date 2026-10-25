"""host/rallier.py's small parts: the plate's path history trimmed, the two planners' equal attributes shared."""

from __future__ import annotations

import numpy as np


def trim(paths, cut: float) -> None:
    """The paths' segments ending before `cut` (s) dropped, in place (the strike holding the same Path objects sees it):
    a path keeps every segment since it was made (catching/oracle.py path_until) and a rally never starts it over, so
    the plan call's pickle on the tick thread grew with every hit (model, 12 rallies: tick p99 2.7–3.3 ms by 250–300
    hits, against 0.33 ms at 10). The Seg objects are shared and never changed (catching/traj.py)."""
    for p in paths or ():
        keep = [g for g in p.segs if g.t1 >= cut]
        p.segs = keep or p.segs[-1:]


def share(a, b) -> None:
    """a's attributes equal to b's made b's own objects: never changed in place (a new W, spin, law is a new object), so
    one pickle of both (catching/offtick.py sends the planners with every plan call) writes them once (−110 µs a call)."""
    for k, v in a.__dict__.items():
        w = b.__dict__.get(k)
        if w is None or w is v or type(w) is not type(v):
            continue
        if k in ("sheets", "rates"):  # (the motion space's tables for one z_b: the same, without a value equality)
            setattr(a, k, w)
            continue
        same = np.array_equal(v, w) and v.dtype == w.dtype if isinstance(v, np.ndarray) else _eq(v, w)
        if same:
            setattr(a, k, w)


def _eq(v, w) -> bool:
    try:
        return bool(v == w)
    except (ValueError, TypeError):  # (a container of arrays: left as it is)
        return False
