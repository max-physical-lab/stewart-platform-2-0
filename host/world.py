"""The simulated world's hand (host/live.py `sim` actions): what a person
does on the real machine's side — the ball put down, dropped, flicked,
pushed, taken away — and a script's push on the platform. None of it is the
host's: on the real machine these happen, the host only sees their effect.
"""

from __future__ import annotations

import math

import numpy as np

from balance.scenarios import DROP, DROP_V

BALL_ACTIONS = ("place", "drop", "flick", "push", "remove")
PLAIN = (40.0, 30.0, 120.0)  # an unaimed drop: within mm of the center, mm high, mm/s rolling inward (within DROP)
FLICK = 400.0  # mm/s sideways
LOST_MM = 100.0  # a ball this far below the plate top has fallen off
PUSH, PUSH_S = 0.6, 0.5  # m/s² of rolling (600 mm/s²) for 0.5 s, horizontal, fixed in the world


def aimed(msg: dict) -> tuple | None:
    """A drop's aim (xy plate mm, height mm, v mm/s sideways) from a command,
    within the drops the Monte Carlo verified (DROP); None: not aimed."""
    keys = ("xy", "height", "v")
    if not any(k in msg for k in keys):
        return None
    shapes = {"xy": 2, "height": None, "v": 2}

    def num(x):
        return isinstance(x, (int, float)) and not isinstance(x, bool) and math.isfinite(x)
    for k, n in shapes.items():
        x = msg.get(k)
        if not (num(x) if n is None else isinstance(x, list) and len(x) == n and all(map(num, x))):
            raise ValueError("an aimed drop: xy [x, y] mm, height mm, v [vx, vy] mm/s, all three as numbers")
    xy, h, v = np.array(msg["xy"], float), float(msg["height"]), np.array(msg["v"], float)
    lo, hi = DROP["height"]
    if math.hypot(*xy) > DROP["r"] or not lo <= h <= hi or math.hypot(*v) > DROP_V:
        raise ValueError(f"drop: outside the verified drops (within {DROP['r']:g} mm, {lo:g}–{hi:g} mm high, "
                         f"≤ {DROP_V:.0f} mm/s)")
    return xy, h, [*v, 0.0]


def ball(plant, runner, rng: np.random.Generator, act: str, msg: dict | None = None) -> None:
    """One ball action, in a random direction where it has one; a drop where
    `msg` aims it (`aimed`)."""
    a = rng.uniform(0, 2 * np.pi)
    u = np.array([np.cos(a), np.sin(a)])
    aim = aimed(msg or {}) if act == "drop" else None
    if act == "place":
        plant.place_ball((0, 0))
    elif act == "drop" and aim:
        plant.place_ball(*aim)
    elif act == "drop":
        r, h, v = PLAIN
        plant.place_ball(u * rng.uniform(0, r), h, [*(-u * v), 0])
    elif act in ("flick", "push") and not plant.placed:
        raise ValueError(f"{act}: no ball on the plate (place or drop one first)")
    elif act == "flick":
        plant.kick(FLICK * u)
    elif act == "push":
        f = plant.ball.mass * (1 + plant.ball.k) * PUSH * np.array([*u, 0])
        plant.push[:] = f
        # ends this push only: a newer one keeps its own 0.5 s
        runner.at(plant.t + PUSH_S, lambda p: p.push.__setitem__(slice(None), 0.0) if (p.push == f).all() else None)
    elif act == "remove":
        plant.park_ball()
    else:
        raise ValueError(f"ball action {act!r}: one of {BALL_ACTIONS}")


def script_push(runner, run, running) -> None:
    """A script's push (host/scripts.py: wrench, t0, t1 s into the script)
    on the plant, while running() still says this run is the host's mode."""
    w, t0, t1 = run.script.push
    start = run.t0 + run.home.T
    for t, f in ((start + t0, np.asarray(w, float)), (start + t1, 0.0)):
        runner.at(t, lambda p, f=f: p.wrench.__setitem__(slice(None), f) if running() else None)


def fell(plant) -> bool:
    """A ball off the plate is taken out of the world (parked): True then."""
    if plant.placed and plant.ball_state()["pos"][2] < -LOST_MM:
        plant.park_ball()
        return True
    return False
