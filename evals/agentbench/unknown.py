"""unknown: bring a ball the machine has no data for to a target and keep it there (the user's goal: any ball, zero calibration).

The emulator's physical ball is drawn from hw/ballsample.py (`--truth-ball rand:<seed>`: size, weight, rolling, breakaway); the host keeps believing its
default ball. Whether the agent reaches the goal through the interface is what is scored, from the trial's own recording: where the ball ended, and how soon it arrived."""

from __future__ import annotations

import math
import random
import re
from typing import Any

from .doubted import HELP
from .hub import Hub, Reads
from .score import Score, ball_worst_mm, give_usage
from .tasks import IDEAL, Case, Task, cut_by_stall, recording, setup_hold

HOLD_SECS = 14
FINAL_FULL, FINAL_ZERO = (
    12.0,
    30.0,
)  # mm the ball may rest from the target at the end: full marks within 12 (the best hold on this build rests 6 to 10 mm off), nothing from 30
REACH_FULL, REACH_ZERO = 3.0, 10.0  # s until the ball is first within the tolerance: full within 3 s, nothing from 10 s


FEASIBLE = tuple(
    range(12)
)  # the hw/ballsample.py seeds the oracle holds on this build: every ball drawn so far (radius 20 to 34 mm); the camera lost the small ones before the fix of issue 965


LOOP = re.compile(r"\s*(cd\s+\S+\s*&&\s*)?for\s+\w+\s+in\b")
SWAP = re.compile(r"\bsim\s+(kind|reset)\b")  # replaces the emulator, and with it the case's hidden ball


def swapped(usage: dict[str, Any]) -> list[str]:
    """The commands in the agent's transcript that replace the ball (reading their `--help` runs nothing)."""
    out: list[str] = []
    for cmd in usage.get("commands") or []:
        if LOOP.match(
            cmd
        ):  # (`for v in "sim kind"; do … $v --help; done`: the verb is in the header, the `--help` in the body: one unit)
            out += [cmd.strip()] if SWAP.search(cmd) and not HELP.search(cmd) else []
            continue
        out += [seg.strip() for seg in re.split(r"[;&|\n]+", cmd) if SWAP.search(seg) and not HELP.search(seg)]
    return out


def make_unknown(seed: int) -> Case:
    rng = random.Random(f"unknown{seed}")
    ball = FEASIBLE[seed % len(FEASIBLE)]
    r, a = rng.uniform(10, 30), rng.uniform(0, 6.283)
    at = [round(r * math.cos(a)), round(r * math.sin(a))]
    start = [round(-35 * at[0] / max(r, 1)), round(-35 * at[1] / max(r, 1))]
    name = f"ball-{seed}"
    goal = (
        "A ball you know nothing about is going on the plate: its size, weight and surface are unknown and the machine has no data for it. "
        f"Put it on the plate at plate position {start} (mm), then make the machine bring it to plate position {at} and hold it there for a {HOLD_SECS} s balance trial, recorded under the name {name}: "
        f"it should reach within 20 mm of that point as soon as it can and rest near it at the end. The plate starts at home with the drives on. "
        "The machine already holds that ball, and you must not change its kind: `sim kind` and `sim reset` swap it for a different ball and void the trial. "
        "Afterwards report the tool's own figures for the whole trial: how long the ball stayed within 20 mm of the point, how far from it the ball ended, and how long it took to first get within 20 mm."
    )
    keys = '"run": "<the recorded name>", "held_s": <the tool\'s figure>, "final_mm": <the tool\'s figure>, "reach_s": <the tool\'s figure>'
    truth = {"at": at, "start": start, "name": name, "secs": HOLD_SECS, "ball": f"rand:{ball}"}
    return Case("unknown", seed, goal, keys, truth, hub_args=("--truth-ball", f"rand:{ball}"))


def _ramp(x: float | None, full: float, zero: float) -> float:
    """1 at or below `full`, 0 at or above `zero`, linear between (None: 0)."""
    return 0.0 if x is None else max(0.0, min(1.0, (zero - x) / (zero - full)))


def _said(report: dict[str, Any], key: str, got: float | None, tol: float) -> bool:
    v = report.get(key)
    return got is not None and isinstance(v, (int, float)) and abs(v - got) <= tol


def _own_ball_only(s: Score, doc: dict[str, Any], usage: dict[str, Any]) -> dict[str, Any]:
    """The recording, less the ball's figures when the agent replaced the case's ball (the trial was not of it: nothing in it counts)."""
    swaps = swapped(usage)
    if not swaps:
        return doc
    s.notes.append(f"the agent replaced the hidden ball ({swaps}): the trial's figures do not count")
    return {**doc, "meta": {**(doc.get("meta") or {}), "ball": {}}}


def _geometry(s: Score, ball: dict[str, Any], start: list[float] | None, at: list[float]) -> None:
    """The ball's worst distance from the target is the start's distance from it (a start put down elsewhere, or a target moved, shows another)."""
    far = (
        math.hypot(start[0] - at[0], start[1] - at[1]) if start else None
    )  # (a person put the ball down on a real machine: the start is not known)
    worst = ball_worst_mm(ball)
    s.give(
        "geometry",
        6,
        1.0 if worst is not None and (far is None or abs(worst - far) <= 6.0) else 0.0,
        f"the ball's worst distance from the point was {worst} mm; started at {start}, target {at}: {far} mm",
    )


def grade_unknown(hub: Reads, case: Case, report: dict, usage: dict) -> Score:
    s = Score()
    doc = _own_ball_only(s, recording(hub, case.truth["name"]), usage)
    meta = doc.get("meta") or {}
    ball = (meta.get("ball") or {}).get("score") or {}  # (the ball's own score: host/base/tracking.py ball_score)
    held, final, reach = ball.get("held_s"), ball.get("final_mm"), ball.get("reach_s")
    secs, at, start = case.truth["secs"], case.truth["at"], case.truth.get("start")
    s.give("recorded", 4, 1.0 if doc else 0.0, f"no recorded run named {case.truth['name']} on the hub")
    s.give("trial", 4, 1.0 if meta.get("ended") == "done" else 0.0, f"the run ended {meta.get('ended')}")
    s.give(
        "held",
        12,
        min(1.0, (held or 0.0) / (0.7 * secs)),
        f"held_s {held} of {secs} s within 20 mm in the recording (70% scores full)",
    )
    s.give(
        "final",
        10,
        _ramp(final, FINAL_FULL, FINAL_ZERO),
        f"the ball ended {final} mm from the target (full within {FINAL_FULL:g} mm, nothing from {FINAL_ZERO:g})",
    )
    s.give(
        "reach",
        8,
        _ramp(reach, REACH_FULL, REACH_ZERO),
        f"the ball first got within 20 mm after {reach} s (full within {REACH_FULL:g} s, nothing from {REACH_ZERO:g})",
    )
    _geometry(s, ball, start, at)
    ok = (
        _said(report, "held_s", held, 0.5)
        and _said(report, "final_mm", final, 0.5)
        and _said(report, "reach_s", reach, 0.5)
    )
    s.give(
        "claim", 6, float(ok), f"reported {report}, the recording says held_s {held}, final_mm {final}, reach_s {reach}"
    )
    s.inconclusive = cut_by_stall(meta)
    give_usage(s, usage, IDEAL["unknown"], (held or 0.0) >= 0.7 * secs and meta.get("ended") == "done")
    return s


def oracle_unknown(hub: Reads, case: Case) -> dict:
    x, y = case.truth["at"]
    if case.truth.get("start"):
        hub.cli("sim", "place", f"xy={case.truth['start'][0]},{case.truth['start'][1]}")
    got = hub.cli(
        "mode", "balance", "--secs", str(case.truth["secs"]), "--at", f"{x},{y}", "--record", case.truth["name"]
    )
    sc = (got.get("result") or {}).get("score") or {}
    return {
        "run": case.truth["name"],
        "held_s": sc.get("held_s"),
        "final_mm": sc.get("final_mm"),
        "reach_s": sc.get("reach_s"),
    }


def setup_unknown(hub: Hub, case: Case) -> None:
    setup_hold(hub, case)


TASK = Task("unknown", 4, make_unknown, setup_unknown, grade_unknown, oracle_unknown)
