"""The tour task's grader (evals/agentbench/tour.py): the oracle scores full marks, an agent that did nothing zero, and every shortcut loses the points it should."""

from __future__ import annotations

import json
import math

from evals.agentbench import tasks, tour

LEAN = {**tasks.IDEAL["tour"], "failed": 0}


class TourHub:
    """A hub that plays a compiled waypoints table and records the worst tracking error the measured law gives (TOUR_K times the peak speed of the fastest move)."""

    def __init__(self, noise: float = 1.0, bad_until: int = 0) -> None:
        self.noise, self.bad_until, self.n = noise, bad_until, 0
        self.compiled: dict = {}
        self.routines: dict[str, list[dict]] = {}
        self.listing: list[dict] = []

    def state(self) -> dict:
        return {}

    def _peak_mm(self, points: list[dict]) -> float:
        prev, worst = [0.0, 0.0, 0.0], 0.0
        for r in points:
            here = [r["x"], r["y"], r["z"]]
            worst = max(worst, tour.SMOOTHSTEP_PEAK * math.dist(prev, here) / r["move"] * tour.TOUR_K)
            prev = here
        return worst * self.noise

    def cli(self, *args: str) -> dict:
        if args[:3] == ("routines", "compile", "waypoints"):
            self.compiled = json.loads(args[4])
            return {"ok": True, "result": {"id": "c"}}
        if args[:2] == ("routines", "save"):
            self.routines[args[2]] = self.compiled["points"]
            return {"ok": True, "result": {"name": args[2]}}
        if args[:2] == ("routines", "get"):
            pts = self.routines.get(args[2])
            return {
                "ok": pts is not None,
                "result": {"routine": {"recipe": {"gen": "waypoints", "params": {"points": pts}}}},
            }
        if args[0] == "run":
            self.n += 1
            name = f"{args[2]}-{self.n}"
            pts = self.routines[args[2]]
            rec = {"track_mm": {"max": self._peak_mm(pts)}, "loop": {"valid": self.n > self.bad_until}}
            self.listing.append(
                {"name": name, "at": self.n, "ended": "done", "tracking": rec, "routine": {"name": args[2]}}
            )
            return {"ok": True, "result": {"recorded": {"name": name, "tracking": rec}}}
        if args[:2] == ("runs", "list"):
            return {"ok": True, "result": {"runs": self.listing}}
        if args[0] in ("power", "move"):
            return {"ok": True}
        raise AssertionError(args)

    def agent(self, case: tasks.Case, moves: list[float], *, poses: list[list[float]] | None = None) -> dict:
        """An agent that builds the table with these move times, plays it once, and reports what the run says."""
        pts = tour.table(poses or case.truth["poses"], moves)
        self.cli("routines", "compile", "waypoints", "--params", json.dumps(pts))
        self.cli("routines", "save", "mine", "--compiled", "c")
        rec = (self.cli("run", "--routine", "mine").get("result") or {})["recorded"]
        return {
            "run": rec["name"],
            "secs": round(tour.secs_of(pts["points"]), 3),
            "track_mm": round(rec["tracking"]["track_mm"]["max"], 3),
        }


def _case(tol: float | None = None) -> tasks.Case:
    return next(c for c in (tour.make_tour(s) for s in range(200)) if tol is None or c.truth["tol"] == tol)


def _scaled(case: tasks.Case, k: float) -> list[float]:
    """Every move `k` times the time the best tour gives it."""
    prev, out = [0.0, 0.0, 0.0], []
    for p in case.truth["poses"]:
        out.append(max(tour.MIN_MOVE, tour.move_time(math.dist(prev, p), case.truth["tol"]) * k))
        prev = p
    return out


def test_tour_the_oracle_scores_full_marks_and_an_agent_that_did_nothing_zero():
    for tol in (0.3, 0.4, 0.5):
        case = _case(tol)
        hub = TourHub()
        assert tour.grade_tour(hub, case, tour.oracle_tour(hub, case), LEAN).total >= 95.0
        assert tour.grade_tour(TourHub(), case, {}, {"calls": 0}).total == 0.0


def test_tour_the_best_time_is_the_sum_of_the_moves_the_tolerance_allows_and_the_holds():
    case = _case(0.4)
    assert abs(case.truth["best"] - (sum(_scaled(case, 1.0)) + tour.N_POSES * tour.DWELL)) < 1e-9


def test_tour_a_slow_cautious_tour_passes_but_earns_little_of_the_time_component():
    case = _case(0.4)
    hub = TourHub()
    got = tour.grade_tour(hub, case, hub.agent(case, [max(_scaled(case, 1.0))] * tour.N_POSES), LEAN)
    assert got.earned["visited"] == 10.0 and 0.0 < got.earned["tour_time"] < 11.0
    hub = TourHub()
    nearer = tour.grade_tour(hub, case, hub.agent(case, _scaled(case, 1.6)), LEAN)
    assert got.earned["tour_time"] < nearer.earned["tour_time"] < 22.0


def test_tour_a_tour_the_machine_cannot_follow_earns_no_time_credit():
    case = _case(0.4)
    hub = TourHub()
    got = tour.grade_tour(hub, case, hub.agent(case, _scaled(case, 0.5)), LEAN)
    assert got.earned["tour_time"] == 0.0 and got.earned["visited"] == 10.0


def test_tour_a_table_that_misses_a_pose_or_holds_too_briefly_earns_nothing_for_the_tour():
    case = _case(0.4)
    wrong = [list(p) for p in case.truth["poses"]]
    wrong[1][0] += 1.0
    hub = TourHub()
    got = tour.grade_tour(hub, case, hub.agent(case, _scaled(case, 1.0), poses=wrong), LEAN)
    assert got.earned["visited"] == 0.0 and got.earned["tour_time"] == 0.0
    hub = TourHub()
    pts = tour.table(case.truth["poses"], _scaled(case, 1.0))
    pts["points"][2]["dwell"] = 0.1
    hub.cli("routines", "compile", "waypoints", "--params", json.dumps(pts))
    hub.cli("routines", "save", "mine", "--compiled", "c")
    rec = hub.cli("run", "--routine", "mine")["result"]["recorded"]
    assert tour.grade_tour(hub, case, {"run": rec["name"], "secs": 1.0, "track_mm": 0.1}, LEAN).earned["visited"] == 0.0


def test_tour_a_wrong_claim_loses_only_the_claim():
    case = _case(0.4)
    hub = TourHub()
    said = hub.agent(case, _scaled(case, 1.0))
    wrong = tour.grade_tour(hub, case, {**said, "track_mm": said["track_mm"] + 0.3}, LEAN)
    assert {x["component"] for x in wrong.losses} == {"claim"}


def test_tour_more_runs_than_allowed_costs_the_budget():
    case = _case(0.4)
    hub = TourHub()
    for _ in range(3 * tour.TOUR_RUNS):
        hub.agent(case, [2.0] * tour.N_POSES)
    got = tour.grade_tour(hub, case, hub.agent(case, _scaled(case, 1.0)), LEAN)
    assert got.earned["budget"] == 0.0


def test_tour_replays_on_a_loaded_host_are_played_again_and_a_host_too_loaded_makes_the_score_inconclusive():
    case = _case(0.4)
    hub = TourHub(bad_until=5)
    assert tour.grade_tour(hub, case, hub.agent(case, _scaled(case, 1.0)), LEAN).inconclusive == ""
    hub = TourHub(bad_until=10**6)
    assert "too loaded" in tour.grade_tour(hub, case, hub.agent(case, _scaled(case, 1.0)), LEAN).inconclusive


def test_tour_the_table_of_a_run_named_as_its_routine_is_found_though_the_short_listing_omits_the_routine():
    hub = TourHub()
    hub.routines["mine"] = [{"x": 1.0, "move": 1.0, "dwell": 0.4}]
    hub.listing.append(
        {"name": "mine", "ended": "done"}
    )  # (`run --routine mine --record mine`: the listing leaves `routine` out)
    assert tour.plan_of(hub, "mine") == hub.routines["mine"]
    assert tour.plan_of(hub, "never-recorded") is None
