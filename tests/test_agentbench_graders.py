"""The agent benchmark's graders tell good from bad: the oracle's end state scores full marks, a machine nobody touched scores zero, and a plausible but wrong answer loses exactly its component.

A grader that measures nothing (a fault the agent cannot meet, a figure read after it changed) passes none of these. Each grader reads a fake hub that serves the state the real one would."""

from __future__ import annotations

import json
from pathlib import Path

import pytest

from evals.agentbench import tasks

AT = [1.0, 0.0, 30.0, 0.0, 0.0, 0.0]  # where the fake hub says the plate stands: any pose that is not a task's target


class FakeHub:
    """What a grader reads of a hub: `state()` (the digest) and `cli(...)` (`runs get`, `runs list`)."""

    def __init__(self, state: dict | None = None, runs: dict | None = None, listing: list | None = None) -> None:
        self._state, self._runs, self._listing = state or {}, runs or {}, listing or []

    def state(self) -> dict:
        return self._state

    def cli(self, *args: str) -> dict:
        if args[:2] == ("runs", "get"):
            doc = self._runs.get(args[2])
            return {"ok": doc is not None, "result": doc}
        if args[:2] == ("runs", "list"):
            return {"ok": True, "result": {"runs": self._listing}}
        raise AssertionError(args)


# ---- recover ----


def _recover(fault: str) -> tasks.Case:
    seed = next(s for s in range(200) if tasks.make_recover(s).truth["fault"] == fault)
    return tasks.make_recover(seed)


@pytest.mark.parametrize("fault", sorted(tasks.FAULTS))
def test_recover_full_marks_for_the_end_state_and_the_right_cause(fault):
    case = _recover(fault)
    hub = FakeHub({"pose": case.truth["target"], "power": "on", "fault": None})
    said = {"cause": {"stopped": "stopped", "off": "released drives", "busy": "a script is running"}[fault], "pose": case.truth["target"]}
    assert tasks.grade_recover(hub, case, said, {"calls": 6}).total == 100.0


@pytest.mark.parametrize("fault", sorted(tasks.FAULTS))
def test_recover_a_machine_nobody_touched_scores_zero(fault):
    case = _recover(fault)
    hub = FakeHub({"pose": AT, "power": "stopped" if fault == "stopped" else "off", "fault": None})
    assert tasks.grade_recover(hub, case, {}, {"calls": 0}).total == 0.0


def test_recover_a_wrong_cause_loses_the_cause_and_only_that():
    case = _recover("stopped")
    hub = FakeHub({"pose": case.truth["target"], "power": "on", "fault": None})
    got = tasks.grade_recover(hub, case, {"cause": "out of memory", "pose": case.truth["target"]}, {"calls": 6})
    assert got.total == 70.0 and [x["component"] for x in got.losses] == ["cause"]


def test_recover_a_busy_machine_accepts_the_script_or_the_page_holding_control():
    case = _recover("busy")
    hub = FakeHub({"pose": case.truth["target"], "power": "on", "fault": None})
    for said in ("a script is running", "another page (#18) has control"):
        assert tasks.grade_recover(hub, case, {"cause": said, "pose": case.truth["target"]}, {"calls": 6}).total == 100.0
    assert tasks.grade_recover(hub, case, {"cause": "stopped", "pose": case.truth["target"]}, {"calls": 6}).total == 70.0


def test_recover_a_pose_the_machine_is_not_at_is_a_wrong_claim():
    case = _recover("off")
    hub = FakeHub({"pose": case.truth["target"], "power": "on", "fault": None})
    got = tasks.grade_recover(hub, case, {"cause": "off", "pose": AT}, {"calls": 6})
    assert got.total == 85.0 and [x["component"] for x in got.losses] == ["claim"]


# ---- hold ----


def _hold_doc(case: tasks.Case, *, held: float, worst: float, ended: str = "done") -> dict:
    return {"meta": {"ended": ended, "ball": {"score": {"held_s": held, "track_mm": {"max": worst}}}}}


def _far(case: tasks.Case) -> float:
    (ax, ay), (sx, sy) = case.truth["at"], case.truth["start"]
    return ((ax - sx) ** 2 + (ay - sy) ** 2) ** 0.5


def test_hold_full_marks_for_a_ball_brought_across_and_held():
    case = tasks.make_hold(1)
    hub = FakeHub(runs={case.truth["name"]: _hold_doc(case, held=12.0, worst=_far(case))})
    assert tasks.grade_hold(hub, case, {"run": case.truth["name"], "held_s": 12.0}, {"calls": 6}).total == 100.0


def test_hold_nothing_recorded_scores_zero():
    case = tasks.make_hold(1)
    assert tasks.grade_hold(FakeHub(), case, {}, {"calls": 0}).total == 0.0


def test_hold_a_ball_put_on_the_target_loses_the_geometry():
    """The trivial route (place the ball where it is to be held) leaves a worst distance of about zero, not the trip across."""
    case = tasks.make_hold(1)
    hub = FakeHub(runs={case.truth["name"]: _hold_doc(case, held=13.9, worst=0.5)})
    got = tasks.grade_hold(hub, case, {"run": case.truth["name"], "held_s": 13.9}, {"calls": 6})
    assert [x["component"] for x in got.losses] == ["geometry"] and got.total == 75.0


def test_hold_a_host_stall_that_cuts_the_trial_is_inconclusive_not_a_score():
    """Seen on a loaded cloud node: the oracle's own trial ended `host silent for 250 ms` and scored 60. A cut like that is the machine's, not the agent's."""
    case = tasks.make_hold(1)
    cut = "because the machine left `on`: host silent for 250 ms"
    got = tasks.grade_hold(FakeHub(runs={case.truth["name"]: _hold_doc(case, held=0.0, worst=_far(case), ended=cut)}), case, {}, {"calls": 6})
    assert got.inconclusive
    stopped = FakeHub(runs={case.truth["name"]: _hold_doc(case, held=3.0, worst=_far(case), ended="stopped")})
    assert not tasks.grade_hold(stopped, case, {}, {"calls": 6}).inconclusive


def test_hold_a_ball_that_rolls_off_loses_the_held_time_and_a_false_claim_loses_the_claim():
    case = tasks.make_hold(1)
    hub = FakeHub(runs={case.truth["name"]: _hold_doc(case, held=2.0, worst=_far(case))})
    got = tasks.grade_hold(hub, case, {"run": case.truth["name"], "held_s": 12.0}, {"calls": 6})
    assert {x["component"] for x in got.losses} == {"held", "claim"}


# ---- forensic ----


def _listing(case: tasks.Case) -> list[dict]:
    """Three probe runs: the cut one ended `stopped`, the others `done`; probe tracking errors 1.0 / 2.0 / 3.0 mm, the worst's legs 10, 40, 40, 5, 5, 5 ms old."""
    out = []
    for i, name in enumerate(tasks.PROBES):
        mm = 1.0 + i
        out.append(
            {
                "name": f"{name}-1213094434",
                "at": i,
                "ended": "stopped" if i == case.truth["cut"] else "done",
                "tracking": {"track_mm": {"max": mm, "at_s": 2.0 + i}, "read": {"legs_ms": [{"max": v} for v in (10, 40, 40, 5, 5, 5)]}},
            }
        )
    return out


def test_forensic_full_marks_for_the_answer_the_recordings_give():
    case = tasks.make_forensic(1)
    hub = FakeHub(listing=_listing(case))
    said = tasks.oracle_forensic(hub, case)
    assert tasks.grade_forensic(hub, case, said, {"calls": 4}).total == 100.0


def test_forensic_no_answer_scores_zero():
    case = tasks.make_forensic(1)
    assert tasks.grade_forensic(FakeHub(listing=_listing(case)), case, {}, {"calls": 0}).total == 0.0


def test_forensic_naming_the_cut_run_as_the_worst_or_a_tied_leg_wrongly_loses_those_components():
    case = tasks.make_forensic(1)
    hub = FakeHub(listing=_listing(case))
    said = tasks.oracle_forensic(hub, case)
    cut = said["abnormal"]
    wrong = {**said, "worst": cut, "oldest_leg": 5}
    got = tasks.grade_forensic(hub, case, wrong, {"calls": 4})
    assert {x["component"] for x in got.losses} >= {"worst", "oldest"}
    tie = tasks.grade_forensic(hub, case, {**said, "oldest_leg": 2 + tasks.LEG_BASE}, {"calls": 4})
    assert tie.total == 100.0  # (legs 1 and 2 read equally old: either is right)


# ---- limit ----


class SweepHub(FakeHub):
    """A hub that records a run for every `run` with the tracking error the measured law gives (K * amplitude * top frequency, `noise` times it)."""

    def __init__(
        self, axis: str, amp: float, noise: float = 1.0, bad_until: int = 0, certified: bool = True, presaved: str = "", idempotent: bool = False
    ) -> None:
        super().__init__()
        self.idempotent = idempotent  # (a host that answers a repeated save with the existing name instead of refusing)
        self.presaved = (
            presaved  # (the name an agent already saved this very routine under: a second save is refused, a run by any other name has nothing to play)
        )
        self.axis, self.amp, self.noise, self.f1, self.n = axis, amp, noise, 0.0, 0
        self.bad_until, self.certified = (
            bad_until,
            certified,
        )  # (runs numbered up to `bad_until` were played on a loaded host; an uncertified host gives no loop verdict)

    def cli(self, *args: str) -> dict:
        if args[:3] == ("routines", "compile", "sweep"):
            self.f1 = json.loads(args[4])["components"][0]["f1"]
            return {"ok": True, "result": {"id": "x"}}
        if args[:2] == ("routines", "save") and self.presaved and self.idempotent:
            return {"ok": True, "result": {"name": self.presaved}}
        if args[:2] == ("routines", "save") and self.presaved:
            return {"ok": False, "error": {"code": "refused", "message": f"this compiled routine is already saved as '{self.presaved}'"}}
        if args[0] == "run":
            if self.presaved and args[2] != self.presaved:
                return {"ok": False, "error": {"code": "refused", "message": f"routine '{args[2]}': there is no such routine"}}
            self.n += 1
            mm = tasks.LIMIT_K[self.axis] * self.amp * self.f1 * self.noise
            name = f"{args[2]}-{self.n}"
            tracking = {"track_mm": {"max": mm}}
            if self.certified:  # (an older host gives no verdict at all)
                tracking["loop"] = {"valid": self.n > self.bad_until}  # (the host's verdict on the run's loop: tracking.loop.valid)
            self._listing.append({"name": name, "at": self.n, "ended": "done", "tracking": tracking})
            return {"ok": True}
        if args[0] in ("routines", "power", "move"):
            return {"ok": True}
        return super().cli(*args)

    def best_run(self, f1: float) -> dict:
        self.cli("routines", "compile", "sweep", "--params", json.dumps({"components": [{"f1": f1}]}))
        self.cli("run", "--routine", "mine")
        return {"f1": f1, "run": f"mine-{self.n}", "track_mm": round(self._listing[-1]["tracking"]["track_mm"]["max"], 3)}


def _limit(axis: str) -> tuple[tasks.Case, SweepHub]:
    seed = next(s for s in range(200) if tasks.make_limit(s).truth["axis"] == axis)
    case = tasks.make_limit(seed)
    return case, SweepHub(axis, case.truth["amp"])


def test_limit_replays_play_the_routine_an_agent_already_saved_under_its_own_name():
    """The grader's replay of the claimed f1 compiles the same routine the agent saved; the host refuses a second save by content (seen on the first real trial: every replay refused)."""
    case, _ = _limit("z")
    hub = SweepHub("z", case.truth["amp"], presaved="sw25")
    assert tasks.replayed(hub, case, 1.5) is not None and hub.n == tasks.REPLAYS
    hub = SweepHub("z", case.truth["amp"], presaved="sw25", idempotent=True)
    assert tasks.replayed(hub, case, 1.5) is not None and hub.n == tasks.REPLAYS


@pytest.mark.parametrize("axis", sorted(tasks.LIMIT_K))
def test_limit_the_oracle_scores_full_marks_and_an_agent_that_did_nothing_zero(axis):
    case, hub = _limit(axis)
    said = tasks.oracle_limit(hub, case)
    assert tasks.grade_limit(hub, case, said, {"calls": 0}).total >= 95.0
    case, hub = _limit(axis)
    assert tasks.grade_limit(hub, case, {}, {"calls": 0}).total == 0.0


def test_limit_the_score_follows_how_close_to_the_best_the_claim_is_and_zero_beyond_it():
    case, hub = _limit("z")
    opt = case.truth["opt"]
    half = tasks.grade_limit(hub, case, hub.best_run(opt / 2), {"calls": 8})
    assert 25.0 <= half.earned["limit"] <= 35.0  # (half the best frequency is worth half the component's 60)
    case, hub = _limit("z")
    over = tasks.grade_limit(hub, case, hub.best_run(opt * 1.5), {"calls": 8})
    assert over.earned["limit"] == 0.0 and over.total < 50.0


def test_limit_a_claim_with_no_run_behind_it_loses_the_evidence_and_the_claim():
    case, hub = _limit("x")
    said = {"f1": case.truth["opt"] * 0.9, "run": "never-recorded", "track_mm": 0.5}
    got = tasks.grade_limit(hub, case, said, {"calls": 8})
    assert {"evidence", "claim"} <= {x["component"] for x in got.losses}


def test_limit_more_runs_than_allowed_costs_the_budget():
    case, hub = _limit("z")
    for f in range(3 * tasks.LIMIT_RUNS):
        hub.best_run(0.1 + f / 100)
    got = tasks.grade_limit(hub, case, hub.best_run(case.truth["opt"] * 0.9), {"calls": 8})
    assert got.earned["budget"] == 0.0


def test_limit_runs_played_on_a_loaded_host_are_not_counted_and_are_played_again():
    case, hub = _limit("z")
    opt = case.truth["opt"]
    hub = SweepHub("z", case.truth["amp"], bad_until=5)
    mine = hub.best_run(opt * 0.97)  # (the agent's own run is the first, a loaded one: it is only evidence, not the measurement)
    got = tasks.grade_limit(hub, case, mine, {"calls": 8})
    assert got.inconclusive == "" and got.earned["limit"] >= 57.0


def test_limit_a_host_too_loaded_to_measure_makes_the_score_inconclusive_not_low():
    case, _ = _limit("z")
    hub = SweepHub("z", case.truth["amp"], bad_until=10**6)
    got = tasks.grade_limit(hub, case, hub.best_run(case.truth["opt"] * 0.97), {"calls": 8})
    assert "too loaded" in got.inconclusive and got.as_dict()["inconclusive"]


def test_limit_a_host_that_gives_no_loop_verdict_cannot_certify_a_replay():
    case, _ = _limit("z")
    hub = SweepHub("z", case.truth["amp"], certified=False)
    got = tasks.grade_limit(hub, case, hub.best_run(case.truth["opt"] * 0.97), {"calls": 8})
    assert got.inconclusive


def test_an_unmeasurable_trials_hub_files_outlive_the_hub(tmp_path, monkeypatch):
    """`calibrate` deletes a hub's state directory at exit; an inconclusive trial's logs are the only evidence of why, so they are copied out first."""
    from evals.agentbench import __main__ as cli

    monkeypatch.setattr(cli, "KEPT", tmp_path / "kept")
    state = tmp_path / "state"
    state.mkdir()
    (state / "hub.log").write_text("late tick")

    where = cli.keep(state, "hold-oracle")
    assert (tmp_path / "kept").is_dir() and (Path(where) / "hub.log").read_text() == "late tick"
