"""A same-machine digest of a short simulated session, for a change that claims to leave the sim as it was.

    sh tools/run.sh -m 1 1 uv run python -m vision.simhash [--mode balance|catch|return|rally] [--camera sim]
    # in each checkout; same line = same behavior

A live session (host/live.py, seeded, powered) runs a mode in the session loop's chunks; the digest covers every camera
frame the host received (t, ready, px, d_px, bit for bit), the cranks and the ball at the end. `--camera` sets `camera`
on a subclass of Live (a base checkout without the option ignores it). Per mode (BALLS), all through the page's own verbs:
- balance: a ball placed on the plate under Balance, 2 s (the digest of before --mode, unchanged);
- catch: home first (WARM s), then host/perfmodes.py's drop (30, −20) mm, 30 mm up, 50 mm/s; 3 s;
- return: home first, then perfmodes' throw from 1.85 m (0.8 s flight, aimed at the plate's center); 4 s;
- rally: the tennis ball (the rally's), home first, then a plain drop (the seeded draw); 4 s.
The mode is entered synchronously: Live here has the inline certifier (background=False), so `mode` certifies the way home
in the call and live.mode is the mode when it returns (asserted); no wall-clock wait anywhere.
"""

from __future__ import annotations

import argparse
import hashlib
import json

import numpy as np

from balance.plant import ASSETS
from host import clock
from host.live import Live


WARM = 1.5  # simulated s in the mode before the ball (its way home), as host/perfmodes.py WARM
# mode -> (the ball kind to switch to, or None; the ball's action; simulated s after it)
BALLS = {
    "balance": (None, {"action": "place"}, 2.0),
    "catch": (None, {"action": "drop", "xy": [30, -20], "height": 30, "v": [50, 0]}, 3.0),
    "return": (None, {"action": "throw", "aim": [0, 0], "height": 300, "azimuth": 0, "distance": 1850, "time": 0.8}, 4.0),
    "rally": ("tennis", {"action": "drop"}, 4.0),
}


def digest(camera: str | None = None, seconds: float | None = None, mode: str = "balance") -> tuple[str, int]:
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
    kind, act, after = BALLS[mode]
    if kind is not None:
        live._apply({"type": "sim", "action": "kind", "kind": kind})
        host = live.host  # a new machine (host/commands.py rebuild): its frames tapped too
        real, host.frame = host.frame, tap  # type: ignore[method-assign]
    live._apply({"type": "mode", "mode": mode})
    assert live.mode == mode, f"{mode}: not entered in the call (live.mode {live.mode})"
    if mode != "balance":  # balance: the ball at once, as before --mode (its digest unchanged)
        _run(live, WARM)
    live._apply({"type": "sim", **act})
    _run(live, after if seconds is None else seconds)
    h.update(np.ascontiguousarray(live.plant.cranks()[0]).tobytes())
    h.update(np.ascontiguousarray(live.plant.ball_state()["pos"]).tobytes())
    live.stop()
    return h.hexdigest()[:16], len(frames)


def _run(live, seconds: float) -> None:
    """`seconds` of simulated time in the session loop's chunks (host/clock.py at the session's k)."""
    end, step = live.plant.t + seconds, clock.TICK * live.k
    while live.plant.t < end - 1e-9:
        live._commands()
        live.runner.advance(min(live.plant.t + step, end))
        live._power()


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--camera", default=None)
    ap.add_argument("--mode", default="balance", choices=list(BALLS))
    a = ap.parse_args()
    d, n = digest(a.camera, mode=a.mode)
    print(f"simhash {d} ({n} frames)" if a.mode == "balance" else f"simhash {a.mode} {d} ({n} frames)")


if __name__ == "__main__":
    main()
