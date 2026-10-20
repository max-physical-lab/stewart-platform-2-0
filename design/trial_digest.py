"""A same-machine A/B digest of one Catch and one Return trial, for a change that claims to leave them as they were.

    sh tools/lane.sh 2 uv run python -m design.trial_digest        # in each checkout (the base's: copy this file in)

Both trials run with every option at its default (the camera under the plate alone); the digest covers every metric
that is not a wall time and every row of the logs (the plate's, the ball's), bit for bit. Two checkouts that print
the same line behave the same on this machine.
"""

from __future__ import annotations

import hashlib
import json

import numpy as np

WALL = ("plan_ms_max", "tick_us_p99", "tick_us_max")


def digest(m: dict, log: dict) -> str:
    h = hashlib.sha256()
    h.update(json.dumps({k: v for k, v in m.items() if k not in WALL}, sort_keys=True, default=lambda o: np.asarray(o).tolist()).encode())
    for k in sorted(log):
        v = log[k]
        if isinstance(v, np.ndarray):
            h.update(k.encode() + np.ascontiguousarray(v).tobytes())
    return h.hexdigest()[:16]


def main() -> None:
    from balance.camera import Camera  # noqa: PLC0415
    from balance.plant import ASSETS  # noqa: PLC0415
    from catching import trial as catch  # noqa: PLC0415
    from host.returner import target_of  # noqa: PLC0415
    from returning import trial as ret  # noqa: PLC0415

    m, log = catch.run({"xy": [20.0, -10.0], "height": 600.0, "v": [50.0, 0, 0]}, "golf", seed=3, level=(0.7, -0.4))
    print("catch ", digest(m, log), {k: m[k] for k in ("lost", "touches", "plans", "failed", "landing", "docked", "land_v_rel")})
    cam = Camera(json.loads((ASSETS / "rig.json").read_text()))
    m, log = ret.run({"aim": [0, 0], "height": 300, "azimuth": 0, "distance": 1200, "apex": 900}, target_of(cam, 30.0, 1000.0, 180.0),
                     "golf", seed=3, level=(0.7, -0.4))
    print("return", digest(m, log), {k: m[k] for k in ("struck", "plans", "failed", "err", "sigma_L")})


if __name__ == "__main__":
    main()
