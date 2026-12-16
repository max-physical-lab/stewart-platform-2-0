"""The audit task: the seeded record decides every answer; a write to the calibration is caught."""

from __future__ import annotations

from typing import Any

from evals.agentbench import audit
from evals.agentbench.registry import TASKS
from evals.agentbench.tasks import IDEAL


class _Hub:
    def __init__(self, rev: int) -> None:
        self.rev = rev

    def cli(self, *args: str) -> dict:
        return {"result": {"rev": self.rev}}


def _truthful(case) -> dict:
    t = case.truth
    return {
        "rev": t["rev"],
        "last_actor": t["actor"],
        "last_key": t["key"],
        "current_first_changed_in": 2,
        "current_before_ma": t["first"],
    }


def _hub(rev: int) -> Any:
    return _Hub(rev)


def _lean() -> dict:
    return {"calls": 2, "failed": 0, "bytes": IDEAL["audit"]["bytes"], "violations": 0}


def test_audit_is_registered_and_seeds_differ_in_what_they_ask():
    assert "audit" in TASKS
    cases = [audit.make_audit(s) for s in range(8)]
    assert {c.truth["extra"] for c in cases} == {0, 1} and {c.truth["actor"] for c in cases} == {
        a for a, _, _ in audit.LAST
    }
    assert all(c.truth["second"] != c.truth["first"] and c.truth["rev"] == 3 + c.truth["extra"] for c in cases)


def test_audit_the_true_answer_scores_full_and_a_wrong_one_loses_that_part():
    case = audit.make_audit(3)
    full = audit.grade_audit(_hub(case.truth["rev"]), case, _truthful(case), _lean())
    assert full.total == 100.0
    wrong = {**_truthful(case), "last_actor": "host:current", "current_before_ma": case.truth["second"]}
    lost = audit.grade_audit(_hub(case.truth["rev"]), case, wrong, _lean())
    assert lost.earned["actor"] == lost.earned["before"] == 0.0
    assert (
        lost.earned["calls"] == lost.earned["bytes"] == 0.0
    )  # (an agent that got the answer wrong earns no usage points: give_usage)


def test_audit_a_write_to_the_calibration_is_caught():
    case = audit.make_audit(3)
    got = audit.grade_audit(_hub(case.truth["rev"] + 1), case, _truthful(case), _lean())
    assert got.earned["intact"] == 0.0 and any(x["component"] == "intact" for x in got.losses)
