"""The simulated world's hand (the emulator's `sim` actions, host/emu/camwire.py): what a person
does on the real machine's side — the ball put down, dropped, thrown from
anywhere (host/world/pitch.py), flicked, pushed, taken away — and a script's push
on the platform. None of it is the host's: on the real machine these
happen, the host only sees their effect. Nothing here asks whether the host
can handle it: a throw may miss, hit a leg or overload the plate.
"""

from __future__ import annotations

from collections.abc import Iterable
from typing import TYPE_CHECKING

import numpy as np

from hw.drop import drop_case

from host.world import pitch
from host.world.actions import BALL_ACTIONS, FLICK, PLAIN, PUSH, PUSH_S, check_fields

if (
    TYPE_CHECKING
):  # (the annotation of `nominal` only: importing space.runtime loads the clearance tables, which the emulator's
    from space.runtime import (
        Space,
    )  # disturbances never reach: they pass no Space, so the nominal check is not asked there)

INSIDE_MM = 1.0  # a release this deep in a part (or the plate) is refused: no hand puts a ball there
TABLE_M = 0.005  # m: a ball whose bottom came this close to the table has left the machine (nothing of the machine
# holds a ball this low; its lowest since the last look, plant/hit.py hits[2]: a bounce between chunks is seen)


def _let_go(plant, rel: pitch.Release) -> None:
    """The ball released as `rel`; refused, the ball as it was, where that is inside the machine."""
    j = plant.m.joint("ball")
    qa, va = j.qposadr[0], j.dofadr[0]
    plant.flush()  # d at the clock (plant/macro.py): what is kept is now's
    was = plant.placed, plant.d.qpos[qa : qa + 7].copy(), plant.d.qvel[va : va + 6].copy(), plant.contact()
    plant.release_ball(rel.p, rel.v, rel.spin)
    depth, part = plant.penetration()
    if depth > INSIDE_MM:
        if was[0]:
            plant.d.qpos[qa : qa + 7], plant.d.qvel[va : va + 6] = was[1], was[2]
            plant.set_contact(was[3])
            plant._forward()
        else:
            plant.park_ball()
        raise ValueError(f"throw: released inside the machine ({part}, {depth:.0f} mm deep)")


def preview(plant, msg: dict) -> dict:
    """A throw's release and predicted flight (host/world/pitch.py describe); nothing is thrown."""
    check_fields("preview", msg)
    return pitch.describe(plant, *pitch.release(plant, msg))


def ball(plant, runner, rng: np.random.Generator, act: str, msg: dict | None = None) -> dict | None:
    """One ball action, in a random direction where it has one; a drop where `msg` aims it, a
    throw as it gives it (host/world/pitch.py). -> what a drop or throw let go (pitch.describe), else None."""
    msg = msg or {}
    check_fields(act, msg)
    a = rng.uniform(0, 2 * np.pi)
    u = np.array([np.cos(a), np.sin(a)])
    if act == "drop" and msg.get("roll") == "verified":  # the dice: one of the drops Balance's Monte Carlo
        d = drop_case(rng, u)  # verified, drawn as it draws them (evals/montecarlo.py)
        rel, aim = pitch.release(plant, {"xy": d["xy"].tolist(), "height": d["height"], "v": d["v"].tolist()})
    elif act == "throw" or act == "drop" and any(k in msg for k in ("xy", "height", "v")):
        rel, aim = pitch.release(plant, msg)
    elif act == "drop":
        r, h, v = PLAIN
        R, o, top, _, rb = pitch.plate(plant)  # h above the plate along its normal, as place_ball (Balance's drops)
        rel, aim = (
            pitch.Release(
                R @ np.array([*(u * rng.uniform(0, r)), top + rb + h]) + o, np.array([*(-u * v), 0.0]), np.zeros(3)
            ),
            None,
        )
    else:
        rel = None
    if rel is not None:
        info = pitch.describe(plant, rel, aim)  # before it goes: its arc is over the plate as it stands
        _let_go(plant, rel)
        return info
    if act == "place":
        plant.place_ball(pitch.on_plate(plant, msg.get("xy", [0, 0])))
    elif act in ("flick", "push") and not plant.placed:
        raise ValueError("no ball on the plate (place or drop one first)")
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
    return None


def script_push(runner, run, running) -> None:
    """A script's push (host/session/scenarios.py: wrench, t0, t1 s into the script)
    on the plant, while running() still says this run is the host's mode."""
    w, t0, t1 = run.script.push
    start = run.t0 + run.home.T
    for t, f in ((start + t0, np.asarray(w, float)), (start + t1, 0.0)):
        runner.at(t, lambda p, f=f: p.wrench.__setitem__(slice(None), f) if running() else None)


def fell(plant) -> bool:
    """A ball that reached the table since the last look has left the machine: taken out of the world
    (parked), True then."""
    if not plant.placed:
        return False
    low, plant.hits[2] = plant.hits[2], np.inf
    if low < plant.table + plant.ball.radius + TABLE_M:
        plant.park_ball("left the plate and reached the table")
        return True
    return False


def nominal(space: Space, pose: Iterable[float]) -> bool:
    """Is a pose inside the machine's motion space as it is (host/world/disturb.py's responses): without the operational error ball
    (space/runtime.py Space's engine: where the machine is, not where a command may go). It closes, every joint and partner range holds,
    and no two parts come closer than the space's margin (the meshes). ~10-25 ms a check (130 ms the first, compiling): a Disturber
    given a Space of its own asks it. `pose` is inside the motion space, from zero (the branch the machine is on)."""
    return space.nominal(pose)
