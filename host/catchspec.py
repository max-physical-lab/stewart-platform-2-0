"""Catch's parameters (host/catch.py): what it waits at, when it plans, how it hands off."""

from __future__ import annotations

from dataclasses import dataclass

from catching.stroke import LAG

HAND_HOP = 10.0  # mm: a hop lower than this is Balance's: too short (~90 ms) to plan in time
# (n_min frames 25 ms + latency ≤ 40 + plan_delay 10 + commit 20); a ping-pong ball left hopping 1–8 mm
# for 0.5 s with nothing in control rolled off at 170 mm/s (gates)


@dataclass(frozen=True)
class CatchSpec:
    z_wait: float | None = None  # pose z (mm) the plate waits at (None: catching/machine.py wait_z)
    rise: float = 0.5  # s from the pose it starts at to the wait pose
    n_min: int = 3  # frames of a flight before it is planned
    sigma_vz: float = 80.0  # mm/s
    commit: float = 0.02  # s: no replan once the next planned contact is closer (meet's shortest segment)
    n_refine: int = 2  # frames of a flight before it refines a dock predicted for it (a touch's)
    plan_delay: float = 0.01  # s from a frame's arrival to its plan in force
    seat_s: float = 0.05  # s on a plate at rest before the hand-off
    lag: float = LAG  # s: setpoint ahead of the plan (catching/stroke.py)
    glide: float = 150.0  # mm/s (peak) of the base's way home after the hand-off
    glide_tilt: float = 3.0  # deg: Balance's tilt (and its pivot's translation) on the way, while
    # more than GLIDE_NEAR (host/catch.py) below home: its cap is certified at home only; tilting 12° at z −7 drove the
    # drives 128° (motor) off their reference near the R1 floor
