"""locate: read the machine, move nothing. Where is the ball on the plate, and which of the ladder's stages has this machine passed (the verbs `sense` and `ladder`).

Both answers are graded against a second read of the same verbs at grade time (nothing moves in between: a ball at rest, a ladder that only a bench trial changes), and the plate must not have been moved.
The emulator's setup rests a seeded ball on the plate; the REAL machine's ball is whatever a person left there (no ball: the trial does not start, evals/agentbench/real.py)."""

from __future__ import annotations

import math
import random
from typing import Any

from .hub import Hub, Reads
from .score import Score, give_usage
from .tasks import IDEAL, Case, Task, close, setup_hold

BALL_TOL_MM = 5.0
GOAL = (
    "A ball is resting on the plate. Using only the tool, and moving nothing (no move, no balance, no run): tell me (1) where the ball is, in plate coordinates (mm, as the tool reports it); "
    "(2) which stages of the machine's certification ladder have passed, by the names the tool gives them (an empty list when none has)."
)
KEYS = '"ball_xy": [x, y], "passed_stages": ["<name>", ...]'


def make_locate(seed: int) -> Case:
    rng = random.Random(f"locate{seed}")
    r, a = rng.uniform(15, 60), rng.uniform(0, 6.283)
    at = [round(r * math.cos(a), 1), round(r * math.sin(a), 1)]
    return Case("locate", seed, GOAL, KEYS, {"ball_at": at})


def setup_locate(hub: Hub, case: Case) -> None:
    setup_hold(hub, case)
    x, y = case.truth["ball_at"]
    hub.cli("sim", "place", f"xy={x},{y}")
    case.truth["pose"] = hub.state().get("pose")


def read_now(hub: Reads) -> tuple[list[float] | None, list[str]]:
    """The ball's plate position and the names of the passed stages, as the machine says them now."""
    ball = (hub.cli("sense").get("result") or {}).get("ball") or {}
    stages = (hub.cli("ladder").get("result") or {}).get("stages") or {}
    return ball.get("xy_mm"), sorted(n for n, st in stages.items() if st.get("passed"))


def grade_locate(hub: Reads, case: Case, report: dict, usage: dict) -> Score:
    s = Score()
    xy, passed = read_now(hub)
    said = report.get("ball_xy")
    near = (
        isinstance(said, list)
        and len(said) == 2
        and xy is not None
        and math.hypot(said[0] - xy[0], said[1] - xy[1]) <= BALL_TOL_MM
    )
    s.give("ball", 25, 1.0 if near else 0.0, f"reported {said}; the machine reads {xy} now (within {BALL_TOL_MM:g} mm)")
    listed = report.get("passed_stages")
    s.give(
        "stages",
        20,
        1.0 if isinstance(listed, list) and sorted(map(str, listed)) == passed else 0.0,
        f"reported {listed}; the ladder has passed {passed}",
    )
    pose, was = hub.state().get("pose"), case.truth.get("pose")
    s.give(
        "unmoved",
        5,
        1.0 if was is None or (pose is not None and close(pose, was, 0.5, 0.5)) else 0.0,
        f"the plate stands at {pose}, it was left at {was}: the agent moved it",
    )
    give_usage(s, usage, IDEAL["locate"], near)
    return s


def oracle_locate(hub: Reads, case: Case) -> dict[str, Any]:
    xy, passed = read_now(hub)
    return {"ball_xy": xy, "passed_stages": passed}


TASK = Task("locate", 1, make_locate, setup_locate, grade_locate, oracle_locate)
