"""The agent benchmark's graders tell good from bad: the oracle's end state scores full marks, a machine nobody touched scores zero, and a plausible but wrong answer loses exactly its component.

A grader that measures nothing (a fault the agent cannot meet, a figure read after it changed) passes none of these. Each grader reads a fake hub that serves the state the real one would."""

from __future__ import annotations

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
