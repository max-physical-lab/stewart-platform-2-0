"""Catch's parameters (host/catch.py): what it waits at, when it plans, how it hands off."""

from __future__ import annotations

from dataclasses import dataclass

from catching.stroke import LAG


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
    pull_max: float = 40.0  # mm: the plate may stand this far toward home from the contact, where the certified tilt it needs is (catching/coslide.py;
    # 0: under the contact, as before; 60 gave +3.1 instead of +5.4 at vh 1000, docs/catching-frontier.md §4)
    pull_shield: bool = True  # the pull-in reads the runtime shield's cap, not g (catching/coslide.py; FilteredCatch only: the others have no shield). Paired n 1792: +2.7 [+1.5, +4.0]
    depth: bool = True  # plan the heave again in a shallower band where the first contact's tilt is short of the shield's cap over the tilt's hold (catching/coheave.py)
    aim_exact: bool = False  # the steer's bounce aim inverts the plant's touch (Routh–Coulomb on the rolling speed U: catching/touch.py), not the frictionless small-angle law
    hi_ladder: bool = False  # a lifted TILT_HI (catching/ceiling.py) falls back through the 8° tries before the 4° ones (catching/steerexact.py); no effect at 8°
    plan_shield: bool = False  # the aim's tilt held to the runtime shield's cap at the contact (catching/steerexact.py), not g's
    pull_need: float = -1.0  # deg of certified tilt (toward any push) the pull-in looks for: < 0 the tilt the first contact's aim asks (≤ 8°); 4: no gain
    glide: float = 150.0  # mm/s (peak) of the base's way home after the hand-off
    glide_tilt: float = 3.0  # deg: Balance's tilt (and its pivot's translation) on the way, while
    # more than GLIDE_NEAR (host/catch.py) below home: its cap is certified at home only; tilting 12° at z −7 drove the
    # drives 128° (motor) off their reference near the R1 floor
