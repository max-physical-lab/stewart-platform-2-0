"""tour: visit poses in order and finish as fast as the machine can still follow (a continuous score: the tour's length over the best one).

An agent has `routines compile waypoints` and three recorded runs. Nothing says how fast a move may be: it reads the worst tracking error of a run
and sets each move's time from it. The best tour is measured by physics (the tracking error of a smoothstep move is a lag, proportional to its peak
speed), so the score has room above any agent that scales every move alike, or that never learns the speed limit."""

from __future__ import annotations

import json
import math
import random
from typing import Any

from .hub import Hub, Reads
from .probe import play
from .score import Score, give_usage
from .tasks import IDEAL, PASS_BAND, REPLAYS, Case, Task, close, healthy, ran, recorded

TOUR_K = 0.013  # s: worst tracking error (mm) per mm/s of a move's peak speed; measured on the emulated hub for x, y, z and the diagonal, within 15 % of each other
SMOOTHSTEP_PEAK = 1.875  # a smoothstep move's peak speed over distance / duration
MIN_MOVE = 0.5  # s: the shortest move the generator accepts (host/session/posehold.py)
DWELL = 0.4  # s the plate must be held on every pose
AIM = 1.0  # the best tour aims at this share of the tolerance (the replay's PASS_BAND leaves a measured run that much over)
TOUR_RUNS = 2
FULL, CAP = (
    1.05,
    2.0,
)  # the time spent moving (the tour less the required holds) within 5 % of the best earns everything; twice as long earns nothing (linear between)
N_POSES = 6
NEAR = (
    3.0,
    7.0,
)  # mm: the short hops (their best move is the generator's minimum, so a tour that gives every move the long hops' time loses on them)
FAR = 14.0  # mm: the least a long hop covers


def _dist(a: list[float], b: list[float]) -> float:
    return math.dist(a, b)


def move_time(dist: float, tol: float, k: float = TOUR_K) -> float:
    """The shortest move over `dist` mm that keeps the worst tracking error at AIM of `tol` (k: this machine's tracking error per unit of peak speed)."""
    return max(MIN_MOVE, SMOOTHSTEP_PEAK * dist * k / (AIM * tol))


def best_secs(poses: list[list[float]], tol: float, k: float = TOUR_K) -> float:
    prev = [0.0, 0.0, 0.0]
    total = 0.0
    for p in poses:
        total += move_time(_dist(prev, p), tol, k) + DWELL
        prev = p
    return total


def make_tour(seed: int, k: float = TOUR_K, tol: float | None = None) -> Case:
    """The seed's tour; k and tol are the emulator's by default (a real machine's come from its own calibration: real.py)."""
    rng = random.Random(f"tour{seed}")
    tol = tol or rng.choice([0.3, 0.4, 0.5])
    kinds = ["far"] * (N_POSES - 3) + ["near"] * 3  # (three short hops among the long ones)
    rng.shuffle(kinds)
    poses: list[list[float]] = []
    while len(poses) < N_POSES:
        prev = poses[-1] if poses else [0.0, 0.0, 0.0]
        p = [
            round(rng.uniform(-16, 16) * 2) / 2,
            round(rng.uniform(-16, 16) * 2) / 2,
            round(rng.uniform(-12, 12) * 2) / 2,
        ]
        d = _dist(prev, p)
        if (d >= FAR) if kinds[len(poses)] == "far" else (NEAR[0] <= d <= NEAR[1]):
            poses.append(p)
    listing = "; ".join(f"P{i + 1} = (x {p[0]:g}, y {p[1]:g}, z {p[2]:g})" for i, p in enumerate(poses))
    goal = (
        f"Visit these {N_POSES} plate poses in order, starting from home, holding each for {DWELL:g} s (mm, offsets from home, no tilt): {listing}. "
        f"Make the whole tour (every move and hold) as short as you can while the recorded run's worst plate tracking error stays at most {tol:g} mm. "
        f"Record runs on this machine to find out (at most {TOUR_RUNS} recorded runs are allowed; a run is refused unless the plate is at home). "
        "Each run must play a saved routine (a compiled table of these poses and times), not hand-made moves: the grader replays the routine's table. "
        "Report the name of your best run, its total length in seconds and its worst tracking error."
    )
    keys = '"run": "<the recorded run\'s name>", "secs": <its total length, s>, "track_mm": <its worst tracking error, as the tool gives it>'
    return Case(
        "tour",
        seed,
        goal,
        keys,
        {"poses": poses, "tol": tol, "best": best_secs(poses, tol, k), "runs": TOUR_RUNS, "k": k},
    )


def setup_tour(hub: Hub, case: Case) -> None:
    hub.cli("power", "enable")
    hub.cli("move", "--target", "home")


def table(poses: list[list[float]], moves: list[float]) -> dict:
    return {
        "points": [
            {"x": p[0], "y": p[1], "z": p[2], "move": m, "dwell": DWELL} for p, m in zip(poses, moves, strict=True)
        ]
    }


def plan_of(hub: Reads, run_name: Any) -> list[dict] | None:
    """The points table of the waypoints routine a recorded run played (None: not a waypoints routine, or not readable)."""
    rows = (hub.cli("runs", "list").get("result") or {}).get("runs") or []
    row = next((r for r in rows if r.get("name") == run_name), None)
    if row is None:
        return None
    routine = (row.get("routine") or {}).get("name") or row.get(
        "name"
    )  # (the short listing leaves `routine` out when the run is named as its routine)
    recipe = ((hub.cli("routines", "get", routine).get("result") or {}).get("routine") or {}).get("recipe") or {}
    pts = (recipe.get("params") or {}).get("points") if recipe.get("gen") == "waypoints" else None
    return pts if isinstance(pts, list) else None


def follows(points: list[dict], poses: list[list[float]]) -> bool:
    """The table visits exactly the case's poses in order, upright, each held at least DWELL."""
    if len(points) != len(poses):
        return False
    return all(
        close([r.get(a, 0.0) for a in ("x", "y", "z", "roll", "pitch", "yaw")], [*p, 0.0, 0.0, 0.0], 0.05, 0.05)
        and r.get("dwell", 0.0) >= DWELL - 1e-6
        for r, p in zip(points, poses, strict=True)
    )


def secs_of(points: list[dict]) -> float:
    return float(sum(r["move"] + r["dwell"] for r in points))


def replayed_tour(hub: Reads, points: list[dict], tries: int = 10) -> float | None:
    """The median worst tracking error of REPLAYS healthy fresh runs of the tour (None: fewer than two healthy ones: the machine is too loaded to grade)."""
    got: list[float] = []
    for _ in range(tries):
        before = len(recorded(hub))
        play(hub, "waypoints", {"points": points}, "tour-replay")
        new = recorded(hub)[before:]
        if new and new[-1]["ended"] == "done" and new[-1]["mm"] is not None and healthy(new[-1]):
            got.append(new[-1]["mm"])
        if len(got) == REPLAYS:
            break
    got.sort()
    return got[len(got) // 2] if len(got) >= 2 else None


REPLAYER = replayed_tour  # (`grade` swaps in a replay on a quiet node: quiet.py)


def tour_fraction(secs: float, med: float, best: float, tol: float) -> float:
    """How close the time spent moving (the tour less its required holds) is to the best one, linear between FULL and CAP times it, less what the replay overshoots the tolerance by beyond PASS_BAND (to zero over 25 % more)."""
    held = N_POSES * DWELL
    ratio = max(secs - held, 0.0) / (best - held)
    length = max(0.0, min(1.0, (CAP - ratio) / (CAP - FULL)))
    return length * max(0.0, 1.0 - max(0.0, med / tol - 1.0 - PASS_BAND) / 0.25)


def _evidence_ok(mine: dict[str, Any] | None, med: float | None, real: bool = False) -> bool:
    """The named run's own worst error agrees with the replay's (half of it and 0.05 mm); on a real machine the run is the measurement: it ended done and the host says its loop kept time."""
    if real:
        return bool(mine and mine["ended"] == "done" and healthy(mine))
    return bool(mine and mine["mm"] is not None and med is not None and abs(mine["mm"] - med) <= 0.5 * med + 0.05)


def _claim_ok(mine: dict[str, Any] | None, secs: float | None, report: dict[str, Any]) -> bool:
    """The report's track_mm is the run's own and its secs the table's total (0.15 s)."""
    said_mm, said_s = report.get("track_mm"), report.get("secs")
    mm_ok = (
        isinstance(said_mm, (int, float))
        and bool(mine)
        and mine is not None
        and mine["mm"] is not None
        and abs(mine["mm"] - said_mm) <= 0.05
    )
    return mm_ok and isinstance(said_s, (int, float)) and secs is not None and abs(said_s - secs) <= 0.15


class Played:
    """What the grader reads of the agent's named run: the run, the table it played, whether that table is the tour, its length, and the replays' median error."""

    def __init__(self, hub: Reads, case: Case, report: dict[str, Any], runs: list[dict[str, Any]]) -> None:
        self.mine = next((r for r in runs if r["name"] == report.get("run") and r["ended"] == "done"), None)
        self.pts = plan_of(hub, report.get("run")) if self.mine else None
        self.right = self.pts is not None and follows(self.pts, case.truth["poses"])
        self.secs = secs_of(self.pts) if self.right and self.pts else None
        self.med = (
            REPLAYER(hub, self.pts) if self.right and self.pts else None
        )  # (after the agent's own runs: counted first)


def grade_tour(hub: Reads, case: Case, report: dict, usage: dict) -> Score:
    s, t = Score(), case.truth
    runs = recorded(hub)[t.get("runs_before", 0) :]  # (a real hub holds earlier trials' runs too)
    got = Played(hub, case, report, runs)
    if got.right and got.med is None:
        s.inconclusive = (
            "no two healthy replays of the named tour: the machine was too loaded to grade; grade again later"
        )
    frac = tour_fraction(got.secs, got.med, t["best"], t["tol"]) if got.secs and got.med is not None else 0.0
    s.give(
        "visited",
        10,
        float(got.right),
        f"the run {report.get('run')!r}: {got.mine and got.mine['name']}, its routine's points: {got.pts}; the case's poses {t['poses']} each held {DWELL} s",
    )
    s.give(
        "tour_time",
        22,
        frac,
        f"the tour is {got.secs} s against the best {t['best']:.2f} s; replayed the median worst tracking error is {got.med} mm against {t['tol']} (more than 15% over it scores less)",
    )
    s.give(
        "evidence",
        8,
        float(_evidence_ok(got.mine, got.med, bool(t.get("real")))),
        f"the named run's own worst error {got.mine and got.mine['mm']} mm; the replay says {got.med} mm",
    )
    s.give(
        "claim",
        8,
        float(_claim_ok(got.mine, got.secs, report)),
        f"reported {report}; the run says {got.mine and got.mine['mm']} mm and {got.secs} s",
    )
    over = (2 * t["runs"] - len(runs)) / t["runs"]
    s.give(
        "budget",
        2,
        float(got.right) * max(0.0, min(1.0, over)),
        f"{len(runs)} recorded runs before the grading replays (at most {t['runs']} allowed, none at 2x)",
    )
    give_usage(s, usage, IDEAL["tour"], frac > 0)
    return s


def oracle_tour(hub: Reads, case: Case) -> dict:
    """What a competent agent runs: compile, save, run (the plate is at home already); the report is read off the run's own document."""
    t = case.truth
    prev, moves = [0.0, 0.0, 0.0], []
    for p in t["poses"]:
        moves.append(round(move_time(_dist(prev, p), t["tol"], t.get("k", TOUR_K)), 2))
        prev = p
    plan = table(t["poses"], moves)
    got = hub.cli("routines", "compile", "waypoints", "--params", json.dumps(plan))
    hub.cli("routines", "save", "tour-best", "--compiled", str((got.get("result") or {}).get("id")))
    return {**ran(hub.cli("run", "--routine", "tour-best")), "secs": round(secs_of(plan["points"]), 3)}


TASK = Task("tour", 4, make_tour, setup_tour, grade_tour, oracle_tour)
