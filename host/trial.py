"""One trial of the stability battery (host/battery.py): the live session
(host/live.py, driven without its thread, as the tests drive it) in a mode,
a disturbance from the world (host/disturb.py) at T_D, the machine sampled
every SAMPLE s until its response is done (host/response.py).

Modes, each set up the same way for every trial of a seed:
- balance: Balance (home, then the ball placed at the center, settled);
- stream: Stream holding home (one target streamed, at rest by T_D);
- move: Move, a min-jerk move from home to MOVE_TO at MOVE_SPEED started
  MOVE_LEAD s before T_D: the disturbance lands mid-move.
The deviation is the pose less an undisturbed run's of the same mode and seed
(`reference`, at the same sample times: the session is deterministic), so
a move's own tracking lag, the balancer's own motion are not counted. A
weight is lifted again WEIGHT_HOLD s after it is set down (its sag: `sag`).
"""

from __future__ import annotations

import json

import numpy as np

from balance.plant import ASSETS
from balance.scenarios import SETTLE_MM

from . import modereg
from .live import Live
from .response import Response

TRIAL_MODES = ("balance", "stream", "move")  # the modes a trial drives (a subset of host/modereg.py MODES)
assert set(TRIAL_MODES) <= set(modereg.MODES)
T_D = 3.0  # s: when the disturbance comes
SAMPLE = 1e-3  # s
MOVE_TO, MOVE_SPEED, MOVE_LEAD = (20.0, 0.0, 0.0, 0.0, 0.0, 0.0), 0.3, 0.25
WEIGHT_HOLD = 3.0  # s
_RIG = None


def _rig() -> dict:
    global _RIG
    _RIG = _RIG or json.loads((ASSETS / "rig.json").read_text())
    return _RIG


def session(mode: str, seed: int, ball: str = "golf", level: tuple[float, float] = (0.0, 0.0)) -> Live:
    """A session in `mode`, set up and run to T_D (its machine level-tilted first, when `level` is not zero)."""
    s = Live(_rig(), lambda m: None, ball=ball, powered=True, seed=seed)
    if any(level):
        s.runner.machine.level(*level)
    if mode == "balance":
        s._apply({"type": "mode", "mode": "balance"})
        _run(s, 1.2)
        s._apply({"type": "sim", "action": "place"})
    elif mode == "stream":
        s._apply({"type": "mode", "mode": "stream"})
        s._apply({"type": "stream", "target": s.plant.home.tolist()})
    elif mode == "move":
        s._apply({"type": "mode", "mode": "move"})
        s._apply({"type": "move", "target": s.plant.home.tolist(), "speed": 1})
        _run(s, T_D - MOVE_LEAD - s.plant.t)
        s._apply({"type": "move", "target": (s.plant.home + MOVE_TO).tolist(), "speed": MOVE_SPEED})
    else:
        raise ValueError(f"mode {mode!r}: one of {TRIAL_MODES}")
    _run(s, T_D - s.plant.t)
    return s


def _run(s: Live, seconds: float) -> None:
    s.runner.advance(s.plant.t + seconds)
    s._power()


def reference(mode: str, seed: int, horizon: float, ball: str = "golf") -> np.ndarray:
    """The undisturbed run's pose (n × 6) at the trial's sample times from T_D, for `horizon` s."""
    s = session(mode, seed, ball)
    t0, out = s.plant.t, []
    for i in range(int(round(horizon / SAMPLE)) + 1):
        _run(s, t0 + i * SAMPLE - s.plant.t)
        out.append(s.plant.pose())
    s.stop()
    return np.array(out)


def trial(mode: str, dist: dict, seed: int, ref: np.ndarray, trace: bool = False, ball_name: str = "golf") -> dict:
    """The response to `dist` (a disturb command's fields) in `mode`: its metrics, and the
    sampled deviation and applied force/torque when `trace`."""
    s = session(mode, seed, ball_name)
    p, t0 = s.plant, s.plant.t
    ball = (tuple(s.spec.target), SETTLE_MM) if mode == "balance" else None
    from . import disturb  # after the session: its Disturber, its Space
    d = disturb.of(s)
    ev = d.start({"type": "sim", "action": "disturb", **dist}, s.rng, ball)
    r: Response = ev["response"]
    check = (lambda q: disturb.nominal(d.space, q)) if d.space is not None else None
    lift = t0 + WEIGHT_HOLD if ev["kind"] == "weight" else None
    if lift is not None:
        r.t1 = lift  # it ends when lifted: settled from there
    rows, sag, t_last = [], None, p.t
    p.ext.read()
    for i in range(1, len(ref)):
        _run(s, t0 + i * SAMPLE - p.t)
        if lift is not None and p.t >= lift:
            sag = (p.pose() - ref[i]).tolist()
            d.stop(ev["id"])
            lift = None
        pose, m = p.pose(), p.ext.read()
        dev = pose - ref[i]
        st = s.runner.machine.status()
        bxy = p.ball_state()["pos"][:2] if p.placed else None
        r.sample(p.t, dev, float(s.runner.machine.take_load().max()), st.fault, bxy, pose, check)
        if trace:  # the load: its mean since the last sample (its own interval: a step either way of SAMPLE)
            span, t_last = p.t - t_last, p.t
            rows.append([p.t - t0, *dev, *(m["impulse"] / span), *(m["angular"] / span)])
        if r.done and lift is None:
            break
    s.stop()
    out = {"mode": mode, "seed": seed, "dist": {k: v for k, v in ev.items() if k not in ("response", "slot")},
           "metrics": r.metrics(), "sag": sag}
    if trace:
        out["trace"] = np.array(rows)
    return out
