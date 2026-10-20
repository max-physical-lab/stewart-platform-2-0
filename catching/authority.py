"""Translation authority over a rolling ball, measured on the plant.

A ball rolling on the plate gets −a_p/(1+k) (plate frame) from a plate
acceleration a_p, but the contact's horizontal force has no moment about
the contact, so its world angular momentum there, m·r·v + I·ω, does not
change: after a rest-to-rest stroke L the plate-frame speed is what it was,
and the ball has moved −L/(1+k) on the plate. Only the tilt (gravity's
moment) and impacts take momentum out (catching/tilt.py module doc).

Each run: the ball placed at x −60 mm moving +150 mm/s (no spin) slides into
rolling (v → v/(1+k)) for 0.35 s, then the plate strokes L in x (quintic,
0.2 s) at home height; L = 0 is the control. Velocity and position from
balance/plant.py ball_state (plate frame).

    uv run python -m catching.authority [-o design/out/catching]
"""

from __future__ import annotations

import argparse
import json
from pathlib import Path as FPath

import numpy as np

from .machine import home_z
from .stroke import LAG, go_to, rig
from .traj import Path

T = 0.2  # s: the stroke


class Lateral:
    """Host mode: a planned x path at home's height, `lag` s ahead."""

    def __init__(self, path: Path, lag: float = LAG):
        self.path, self.lag = path, lag

    def pose(self, t: float, host) -> np.ndarray:
        return np.array([self.path.at(t + self.lag), 0, home_z(), 0, 0, 0])


def run(ball: str, L: float) -> dict:
    p, host, rn = rig(ball)
    go_to(p, host, rn, home_z())
    p.place_ball((-60.0, 0.0), 0.0, (150.0, 0.0, 0.0))
    t0 = p.t + 0.35
    host.mode = Lateral(Path(0.0, p.t).cruise(t0).to(t0 + T, (L, 0, 0)).cruise(t0 + T + 0.3))
    rows = []
    while p.t < t0 + T + 0.15:
        rn.step()
        s = p.ball_state()
        rows.append([p.t, s["vel"][0], s["pos"][0]])
    r = np.array(rows)
    before = r[(r[:, 0] > t0 - 0.05) & (r[:, 0] < t0)].mean(0)
    after = r[(r[:, 0] > t0 + T + 0.05) & (r[:, 0] < t0 + T + 0.1)].mean(0)
    before, after = before.tolist(), after.tolist()
    assert p.ball is not None
    return {"ball": ball, "L": L, "k": p.ball.k, "v_before": before[1], "v_after": after[1],
            "x_before": before[2], "x_after": after[2]}


def main() -> None:
    ap = argparse.ArgumentParser(description=(__doc__ or "").splitlines()[0])
    ap.add_argument("-o", "--out", default="design/out/catching")
    out = FPath(ap.parse_args().out)
    out.mkdir(parents=True, exist_ok=True)
    rows = [run(b, L) for b in ("golf", "pingpong") for L in (0.0, 30.0, -30.0)]
    for r in rows:  # against its control (L = 0): rolling resistance and drift cancel
        c = next(q for q in rows if q["ball"] == r["ball"] and q["L"] == 0)
        r["dv_pct"] = 100 * (r["v_after"] - c["v_after"]) / c["v_after"]
        r["dx"], r["dx_predicted"] = r["x_after"] - c["x_after"], -r["L"] / (1 + r["k"])
    (out / "authority.json").write_text(json.dumps(rows, indent=1))
    for r in rows:
        print({k: round(v, 2) if isinstance(v, float) else v for k, v in r.items()})


if __name__ == "__main__":
    main()
