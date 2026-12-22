"""The admission judgement of a motion request: one set of rules, applied by the served machine and by the in-process runs alike.

- script(mover, script, home, rate, params): the script's whole trajectory, sampled at the host's tick, asked of the motion space (the FAST
  wall). The first sample outside it refuses the script (`bad`). Otherwise the script's speed and crank acceleration give k, the slow-down
  it needs (host/rules/scriptmath.py speed): the caller runs `stretched(script, k)`, the same path in k times the time. Pure in its inputs.
- move(rig, plan, rate, what): a planned path's crank acceleration at the tick, held to a plan's room (host/safety/accel.py): ValueError
  where it is over, refused, not smoothed.

Served: a routine's compile (host/served/certjobs.py `routine_compile`, through the certify worker's Walks: the one walk of a routine, its verdict stamped into the compiled routine,
host/routines/compiled.py), a Run whose stamp was made under other conditions (`script_check`, the same walk) and host/session/homeplan.py `home_plan` (a Go's and Balance's way).
In-process: host/session/simulate.py (a script and its way home) and host/session/simtrial.py (the base move).

Not judged here, by design: the readiness gate and the ladder (host/session/modegate.py, ladder.py) read the real machine's state and its
evidence; a simulated run has neither. The lease and the tick are session plumbing (host/served/realsession.py), not a request's rule.
"""

from __future__ import annotations

import math
from collections.abc import Callable
from typing import TYPE_CHECKING, TypedDict

import numpy as np
from numpy.typing import ArrayLike, NDArray

from host.base.refused import Refused
from .accel import Plan, check_poses, ticks
from host.rules.scriptmath import offsets, speed
from host.rules.scriptmath import stretched

if TYPE_CHECKING:
    from space.runtime import Space
    from host.rules.scriptmath import Script

QUANT = np.array(
    [0.05, 0.05, 0.05, 0.02, 0.02, 0.02]
)  # mm, deg: poses closer than this are one question to the motion space


class Judged(TypedDict):
    """A script's judgement: `bad` (s, pose) of the first sample outside the motion space, or None; `k` the slow-down (1: as asked);
    `peak`, `cap` (deg/s) and `accel` (deg/s²) the script's fastest crank, the cap it is held to, and its largest crank acceleration."""

    bad: tuple[float, list[float]] | None
    peak: float
    cap: float
    k: float
    accel: float


def speed_ceiling(params: dict[str, object]) -> float | None:
    """The script's speed ceiling (deg/s) from the page's params: a finite number >= 0 (0: the host's ceiling), or absent (None). Anything else is a ValueError (an assert would vanish under -O)."""
    v = params.get("vmax")
    if v is None:
        return None
    if (
        isinstance(v, bool) or not isinstance(v, int | float) or not 0 <= v < math.inf
    ):  # a negative cap would certify with no limit
        raise ValueError(f"vmax must be a finite number >= 0 (deg/s; 0: the host's ceiling) or absent, got {v!r}")
    return float(v)


def trajectory(script: Script, home: ArrayLike, rate: float) -> tuple[list[float], list[NDArray[np.float64]]]:
    """(times, poses) of `script` about `home` at the host's tick, the poses closer together than QUANT left out: what the motion space is asked."""
    seen: set[tuple[int, ...]] = set()
    times: list[float] = []
    poses: list[NDArray[np.float64]] = []
    ts = np.arange(int(script.duration * rate) + 1) / rate
    all_poses = np.asarray(home, float) + offsets(script, ts)
    for i, (pose, row) in enumerate(zip(all_poses, np.round(all_poses / QUANT).astype(int), strict=True)):
        if (key := tuple(row)) not in seen:
            seen.add(key)
            times.append(float(ts[i]))
            poses.append(pose)
    return times, poses


CHECK_STAGE = "checking the trajectory in the motion space"  # the stage a script's check reports (the frames say it)


def script(
    mover: Space,
    scr: Script,
    home: ArrayLike,
    rate: float,
    params: dict[str, object],
    cancelled: Callable[[], bool] = lambda: False,
    progress: Callable[[str, float], None] | None = None,
) -> Judged:
    """Judge `scr` about `home` (see the module doc); `params` is the page's (its `vmax`, read by speed_ceiling after the walk, so a
    script that leaves the space is refused as such whatever its vmax). `cancelled()` stops the walk between samples (`bad` = where it stopped).
    The samples are asked of the FAST wall by `mover.first_stop`: blocks on threads for a long walk (space/walkcover.py), where a sample passes
    if its own e-check passes or a larger certified error ball covers it. So the first sample refused is never earlier than the one `check` pose
    by pose refuses, and equals it wherever that refusal is not covered by such a ball (the two accepted consequences: a sample whose own
    e-check fails from loose bounds may pass inside a covering ball, and the 2e and 4e balls are audited, not proven; tests/test_walkbatch.py)."""
    from space.space import (
        FAST,
    )  # the FAST wall: the worker's and the in-process runs' (its collider compiles on import of the space)  # lazy: defers coal/numba/scipy

    times, poses = trajectory(scr, home, rate)
    mover.reset()

    def say(fraction: float) -> None:
        if progress is not None:
            progress(CHECK_STAGE, fraction)

    hit = mover.first_stop(np.array(poses), FAST, None, cancelled, say)
    if hit is not None:
        return {"bad": (times[hit], poses[hit].tolist()), "peak": 0.0, "cap": 0.0, "k": 1.0, "accel": 0.0}
    got = speed(scr, home, rate, speed_ceiling(params))
    return {"bad": None, "peak": got["peak"], "cap": got["cap"], "k": got["k"], "accel": got["accel"]}


def in_process(mover: Space, scr: Script, home: ArrayLike, rate: float) -> tuple[Script, float]:
    """(the script an in-process run plays, its k), judged as the served machine judges it (vmax: the host's ceiling): Refused where the
    served machine refuses it, else the same path stretched by the k the served machine would take (host/rules/scriptmath.py stretched)."""

    judged = script(mover, scr, home, rate, {})
    if (r := refusal(scr.label, {}, judged)) is not None:
        raise r
    return stretched(scr, judged["k"]), judged["k"]


def refusal(name: str, params: object, judged: Judged) -> Refused | None:
    """The refusal of a judged script, in the words the page shows (None: it runs as judged)."""
    if (bad := judged["bad"]) is None:
        return None
    return Refused(
        f"{name} {params}: leaves the motion space at {bad[0]:.2f} s (pose {np.round(bad[1], 2).tolist()}): not run"
    )


def move(rig: dict[str, object], plan: Plan, rate: float, what: str = "the way there") -> None:
    """ValueError unless the plan's crank (through the IK of `rig`, at the tick) is within a plan's room (accel.check_poses)."""
    check_poses(rig, ticks(plan, rate), rate, what)
