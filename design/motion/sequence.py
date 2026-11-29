"""B1 on the 14-waypoint tilt sequence (common.tilt_waypoints), under the relaxed model and the three caps of relaxed.py:
  stops:   each segment at rest (min-jerk per segment by bisection; TOPP-RA per segment);
  blended: one TOPP-RA pass over the whole sequence, a cubic pose path through the waypoints (no stops; no min-jerk counterpart,
           so its gain is against min-jerk with stops)."""

from __future__ import annotations

import json
import sys
from pathlib import Path

import numpy as np
from scipy.interpolate import CubicSpline

sys.path.insert(0, str(Path(__file__).resolve().parent))
import common  # noqa: E402
import relaxed  # noqa: E402

OUT = Path(__file__).resolve().parent / "out"


def blended_time(M, pts: np.ndarray, cap: float, n: int = 600) -> float:
    import toppra as ta  # noqa: PLC0415
    d = np.r_[0.0, np.cumsum(np.linalg.norm(np.diff(pts[:, :3], axis=0), axis=1) + np.abs(np.diff(pts[:, 3:], axis=0)).sum(1) * 0.1)]
    keep = np.r_[True, np.diff(d) > 1e-9]
    cs = CubicSpline(d[keep], pts[keep], axis=0)
    L = d[keep][-1]
    s = np.linspace(0.0, 1.0, n)
    poses = cs(s * L)
    q = np.array([M.dyn.crank_q(p) for p in poses])
    if any(v is None for v in q):
        return float("inf")
    path = ta.SplineInterpolator(s, q)
    a_c, b_c, gs = relaxed.path_terms(M, poses, path, s)
    return relaxed.solve_scaled(M, path, s, a_c, b_c, gs, cap)[0]


def main() -> None:
    M = common.load_model()
    pts = np.array([p for _, p in common.tilt_waypoints()])
    seg = [(a, b) for a, b in zip(pts[:-1], pts[1:]) if np.abs(b - a).max() > 1e-9]
    out = {"segments": len(seg), "caps": relaxed.caps(M), "regimes": {}}
    for cname, cap in relaxed.caps(M).items():
        mj = sum(relaxed.minjerk_time(M, a, b, cap) for a, b in seg)
        tp = sum(relaxed.topp_time(M, a, b, cap) for a, b in seg)
        bl = blended_time(M, pts, cap)
        out["regimes"][cname] = {"minjerk_stops_s": mj, "topp_stops_s": tp, "topp_blended_s": bl,
                                 "gain_stops": 1 - tp / mj if np.isfinite(tp) else None,
                                 "gain_blended_vs_minjerk_stops": 1 - bl / mj if np.isfinite(bl) else None}
        print(cname, {k: (round(v, 3) if isinstance(v, float) else v) for k, v in out["regimes"][cname].items()}, flush=True)
    OUT.mkdir(exist_ok=True)
    (OUT / "sequence_bound.json").write_text(json.dumps(out, indent=1, default=float))


if __name__ == "__main__":
    main()
