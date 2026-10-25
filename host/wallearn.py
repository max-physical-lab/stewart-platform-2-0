"""What one wall bounce tells the rally's host (host/rallier.py): the wall's restitution and where its face really is.

`ew_frames` frames after a bounce the filter's state (frames since the bounce made it the ball's) is flown back to the
crossing time tw (drag, no spin: returning/nbfly.py track). Against the velocity the filter had before it (v_pre, from
the frames before):
- e_w = −(n·v_back) / (n·v_pre);
- the face: along the normal there is no gravity, so the incoming ball is n·x_in(t) = c + vn_pre·(t − tw) (c: the
  plane the filter crossed, its believed face + r) and the outgoing one n·x_back(tw) + vn_back·(t − tw); they meet at
  the true face, δ = vn_pre·(n·x_back(tw) − c)/(vn_pre − vn_back) mm along the normal (+: toward the room). A wall
  taped 10 mm off put the next contact 57 mm rms off and failed 5 rallies of 8 within 30 hits (rally/sweep.sh wd10):
  the tape's ±5 mm is not enough, the host measures it.
Each observation is fused with the host's belief (Gaussian, `fuse`).
"""

from __future__ import annotations

import numpy as np

from returning.nbfly import coeffs, track

E_RANGE = (0.4, 1.0)  # an e_w outside: the bounce misread (not taken)
D_MAX = 60.0  # mm: a face offset larger in one bounce: misread


def observe(f, ball) -> tuple[float | None, float | None]:
    """(e_w, the face's offset mm along the wall's normal) from the filter `f` (host/wallflight.py WallFlight) after a
    bounce (f.wall_at); None where misread."""
    tw, v_pre = f.wall_at
    n = max(1, int(np.ceil((f.t - tw) / 1e-3)))
    cd, cl = coeffs(ball)
    back = track(f.x[:3] * 1e-3, f.x[3:] * 1e-3, np.zeros(3), cd, cl, -(f.t - tw) / n, n)[-1] * 1e3
    nw = f.nw
    vn_pre, vn_back = float(nw @ v_pre), float(nw @ back[3:])
    e = -vn_back / vn_pre if vn_pre < 0 else None
    e = e if e is not None and E_RANGE[0] < e < E_RANGE[1] else None
    if vn_pre >= 0 or vn_back <= 0:
        return e, None
    d = vn_pre * (float(nw @ back[:3]) - (f.d + f.r)) / (vn_pre - vn_back)
    return e, d if abs(d) < D_MAX else None


def fuse(belief: tuple[float, float], obs: float, var_obs: float) -> tuple[float, float]:
    m, var = belief
    return (m / var + obs / var_obs) / (1 / var + 1 / var_obs), 1 / (1 / var + 1 / var_obs)
