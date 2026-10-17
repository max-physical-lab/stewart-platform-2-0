"""The simulated world's hand (host/live.py `sim` actions): what a person
does on the real machine's side — the ball put down, dropped, flicked,
pushed, taken away — and a script's push on the platform. None of it is the
host's: on the real machine these happen, the host only sees their effect.
"""

from __future__ import annotations

import numpy as np

BALL_ACTIONS = ("place", "drop", "flick", "push", "remove")
DROP_R, DROP_H, DROP_V = 40.0, 30.0, 150.0  # mm, mm, mm/s: where and how a drop lands, rolling inward
FLICK = 400.0  # mm/s sideways
PUSH, PUSH_S = 0.6, 0.5  # m/s² of rolling (600 mm/s²) for 0.5 s, horizontal, fixed in the world


def ball(plant, runner, rng: np.random.Generator, act: str) -> None:
    """One ball action, in a random direction where it has one."""
    a = rng.uniform(0, 2 * np.pi)
    u = np.array([np.cos(a), np.sin(a)])
    if act == "place":
        plant.place_ball((0, 0))
    elif act == "drop":
        plant.place_ball(u * rng.uniform(0, DROP_R), DROP_H, [*(-u * DROP_V), 0])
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
