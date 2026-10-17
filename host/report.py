"""What the live session (host/live.py) tells the pages: hello on every
connect, a frame ~60 times a second. `host` is what the real host can
report; `sim` (and hello.sim) only a simulation has, and the real machine
leaves out.

hello {rate, rpmMax, torqueShare, ratio, scripts, mode,
  balance: {target, settle, tiltMax},
  sim: {balls, kind, plateTop, k, drop: {r_mm, height_mm, v_max_mm_s},
        landed_mm, dwell}}
frame host: encoder crank angles (rad) and its rates from them, their pose
  by FK, its setpoint and crank targets, the target and whose it is, a
  move's or script's progress, its estimate of the ball (plate frame mm,
  mm/s) and in Balance `cam` {t exposure, px | null}: the camera's last
  frame that reached it (null before the first).
frame sim: the plate's true pose (what the page draws), the ball (world mm,
  quaternion wxyz), the drives' peak load since the last frame (the real
  drives have no such read), how fast it runs (rt: simulated s per wall s).
"""

from __future__ import annotations

from balance.ball import BALLS
from balance.montecarlo import DROP
from balance.scenarios import DWELL, LANDED_MM, SETTLE_MM

from .modes import Balance
from .plan import RPM_MAX, TORQUE_SHARE
from .scripts import SCRIPTS, ScriptRun

# the drops the Monte Carlo verified (balance/montecarlo.py): the pitcher's bounds
ENVELOPE = {"r_mm": DROP["r"], "height_mm": list(DROP["height"]), "v_max_mm_s": DROP["v"]}


def hello(live) -> dict:
    return {"type": "hello", "rate": live.rate, "rpmMax": RPM_MAX, "torqueShare": TORQUE_SHARE,
            "ratio": live.motion.planner.drive["ratio"], "scripts": {n: s.label for n, s in SCRIPTS.items()},
            "mode": live.mode,
            "balance": {"target": list(live.spec.target), "settle": SETTLE_MM, "tiltMax": live.spec.tilt_max},
            "sim": {"balls": list(BALLS), "kind": live.ball, "plateTop": live.plant.plate_top, "k": live.k,
                    "drop": ENVELOPE, "landed_mm": LANDED_MM, "dwell": DWELL}}


def frame(live) -> dict:
    p, h, motion = live.plant, live.host, live.motion
    mode = h.mode
    ball = est = script = None
    if p.placed:
        j = p.m.joint("ball").qposadr[0]
        ball = {"pos": (p.d.qpos[j:j + 3] * 1e3).tolist(), "quat": p.d.qpos[j + 3:j + 7].tolist()}
    if isinstance(mode, Balance) and (e := mode.est.state())["ok"]:
        est = {"pos": e["pos"].tolist(), "vel": e["vel"].tolist()}
    if isinstance(mode, ScriptRun):
        script = {"name": mode.name, "elapsed": mode.elapsed(h.t), "T": mode.script.duration}
    enc = h.enc
    out = {"t": h.t, "mode": live.mode, "pose": h.measured().tolist(),
           "setpoint": h.setpoint.tolist(), "qTarget": h.q.tolist(),
           "q": None if enc is None else enc.q.tolist(), "qd": None if enc is None else enc.qd.tolist(),
           "unreachable": h.unreachable, "blocked": h.blocked,
           "move": motion.progress() if mode is motion else None,
           "target": (motion.target() if mode is motion else h.setpoint).tolist(),
           "targetBy": live.target_by if mode is motion else None,
           "script": script, "est": est}
    if isinstance(mode, Balance):
        f = mode.seen
        out["cam"] = None if f is None else {"t": f.t, "px": None if f.px is None else f.px.tolist()}
    return {"type": "frame", "host": out,
            "sim": {"t": p.t, "world": p.pose().tolist(), "ball": ball, "kind": live.ball,
                    "radius": p.ball.radius * 1e3, "load": live.runner.machine.take_load().tolist(),
                    "k": live.k, "rt": live.rt, "behind": live.rt < 0.95 * live.k}}
