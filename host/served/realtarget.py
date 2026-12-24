"""`target`: where a running Balance rests the ball (control/balancer.py Balancer.set_target), on the real machine and the emulator alike.

The reach keeps the ball off the rail on its way: the law's approach (control/balancer.py) overshoots the target by up to
APPROACH_MM and the ball stays EDGE_MARGIN_MM inside the plate, so a target at most plate radius − EDGE_MARGIN_MM − APPROACH_MM from
the centre (105 mm on the 140 mm plate)."""

from __future__ import annotations

import math

from core.units import MM
from host.base.policyhooks import Policed, Targets
from host.session.modes import Balance


EDGE_MARGIN_MM = 20.0  # mm the ball stays inside the plate over an approach (under one ball radius; chosen)
# mm: the approach's overshoot past a new target (measured at the 105 mm reach, seed 1, from the centre and from across the plate in
# four directions: golf worst 13.5 mm (the estimate out to 118.7 of the 120 the margin leaves), ping-pong 10.5; tests/test_balance_target.py holds it)
APPROACH_MM = 15.0


def plate_radius_mm(plant) -> float:
    """The plate's half-width (mm) from the plant's geometry: the estimate must stay this far from the centre (S2's 20 mm margin)."""
    return float(plant.m.geom("plate").size[0]) / MM


def reach_mm(plant) -> float:
    """The largest distance (mm) from the plate's centre a target may lie."""
    return plate_radius_mm(plant) - EDGE_MARGIN_MM - APPROACH_MM


def check_reach(plant, x: float, y: float, what: str) -> None:
    """ValueError unless (x, y) mm (plate) lies within the reach: the one check of `target` and of a trial's `at`."""
    reach, r = reach_mm(plant), math.hypot(x, y)
    if r > reach:
        raise ValueError(
            f"{what}: ({x:g}, {y:g}) is {r:.1f} mm out; the reach is {reach:.1f} mm "
            f"(plate {plate_radius_mm(plant):g} − edge margin {EDGE_MARGIN_MM:g} − approach overshoot {APPROACH_MM:g})"
        )


def target(live, page, msg: dict) -> None:
    """{type: target, x, y} (mm, plate): the running Balance's target, from its next tick; ValueError (refused, nothing changed) when no
    Balance runs, the one that runs is ending or plays a ball test, or the point is out of reach."""
    s = live.session
    x, y = float(msg.get("x", math.nan)), float(msg.get("y", math.nan))
    if not (math.isfinite(x) and math.isfinite(y)):
        raise ValueError(f"target: ({msg.get('x')}, {msg.get('y')}) is not a point")
    plant, _ = s.ready()
    check_reach(plant, x, y, "target")
    with s.runner.lock:
        mode = s.host.mode
        if s.mode != "balance" or not isinstance(mode, Policed) or not isinstance(mode.policy, Targets):
            raise ValueError("target: Balance is not running")
        if isinstance(mode, Balance) and mode.ending:
            raise ValueError("target: Balance is ending: it brings the ball to the centre and leaves it there")
        if isinstance(mode, Balance) and mode.play is not None:
            raise ValueError(f"target: test {mode.play.program.test} is running: it says itself where the ball goes")
        mode.policy.set_target((x, y))
    s.log.add("target", x=x, y=y)  # (in the trial's tape: bench/ballrun.py reads the returns from these)
