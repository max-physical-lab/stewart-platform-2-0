"""A same-machine digest of a short simulated session, for a change that claims to leave the sim as it was.

    sh tools/run.sh -m 1 1 uv run python -m vision.simhash [--camera sim]     # in each checkout; same line = same behavior

A live session (host/live.py, seeded, powered) puts a ball on the plate under Balance and runs 2 s of simulated time in the
session loop's chunks; the digest covers every camera frame the host received (t, ready, px, d_px, bit for bit), the
cranks and the ball at the end. `--camera` sets `camera` on a subclass of Live (a base checkout without the option ignores it).
"""

from __future__ import annotations

import argparse
import hashlib
import json

import numpy as np

from balance.plant import ASSETS
from host import clock
from host.live import Live


def digest(camera: str | None = None, seconds: float = 2.0) -> tuple[str, int]:
    rig = json.loads((ASSETS / "rig.json").read_text())
    session = Live if camera is None else type("Live", (Live,), {"camera": camera})  # (a base checkout without the option: an attribute nothing reads)
    live = session(rig, lambda m: None, powered=True, seed=0)
    h, frames = hashlib.sha256(), []
    host, real = live.host, live.host.frame

    def tap(f):
        frames.append(f)
        h.update(np.array([f.t, f.ready, np.nan if f.d_px is None else f.d_px], float).tobytes())
        h.update(b"-" if f.px is None else np.asarray(f.px, float).tobytes())
        real(f)

    host.frame = tap  # type: ignore[method-assign]
    live._apply({"type": "mode", "mode": "balance"})
    live._apply({"type": "sim", "action": "place"})
    end, step = live.plant.t + seconds, clock.TICK * live.k
    while live.plant.t < end - 1e-9:
        live._commands()
        live.runner.advance(min(live.plant.t + step, end))
        live._power()
    h.update(np.ascontiguousarray(live.plant.cranks()[0]).tobytes())
    h.update(np.ascontiguousarray(live.plant.ball_state()["pos"]).tobytes())
    live.stop()
    return h.hexdigest()[:16], len(frames)


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--camera", default=None)
    a = ap.parse_args()
    d, n = digest(a.camera)
    print(f"simhash {d} ({n} frames)")


if __name__ == "__main__":
    main()
