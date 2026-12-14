"""The REAL track (evals/agentbench/real.py): the same graders on a hub that is already running, from its own recordings; nothing is started, stopped or cleaned."""

from __future__ import annotations

import pytest

from evals.agentbench import real, tasks, tour
from tests.test_agentbench_graders import FakeHub, hold_doc, lean
from tests.test_agentbench_tour import TourHub

SESSION = {"stamp": 4242, "args": {}, "url": "real"}


def test_the_real_prompt_says_it_is_a_real_machine_with_guards_and_no_emulator():
    case, _ = real.build("hold", 1, SESSION)
    text = case.prompt(real.RealHub(), "/x")
    assert "real Stewart platform" in text and "never try to get past a refusal" in text
    assert "emulator" not in text and "simulated" not in text and "already on the plate" in text


def test_a_real_hold_needs_no_known_start_and_the_camera_must_have_seen_the_ball():
    case, _ = real.build("hold", 1, SESSION)
    assert "start" not in case.truth and case.truth["name"].endswith("-4242")
    hub = FakeHub(runs={case.truth["name"]: hold_doc(case, held=12.0, worst=18.0)})
    assert tasks.grade_hold(hub, case, {"run": case.truth["name"], "held_s": 12.0}, lean("hold")).total == 100.0
    blind = FakeHub(runs={case.truth["name"]: {"meta": {"ended": "done", "ball": {"score": {"held_s": 12.0}}}}})
    assert tasks.grade_hold(blind, case, {"run": case.truth["name"], "held_s": 12.0}, lean("hold")).earned["geometry"] == 0.0


def test_a_real_recover_is_always_the_busy_machine():
    for seed in range(8):
        case, _ = real.build("recover", seed, SESSION)
        assert case.truth["fault"] == "busy" and case.truth["real"]


def test_a_real_tour_is_graded_from_the_agents_own_recording_and_only_the_runs_since_prepare_count():
    session = {**SESSION, "args": {"k": 0.02, "tol": 0.6}}
    case, _ = real.build("tour", 1, session)
    assert case.truth["tol"] == 0.6 and case.truth["k"] == 0.02
    hub = TourHub()
    hub.listing.append({"name": "an-earlier-trials-run", "at": 0, "ended": "done", "tracking": {"track_mm": {"max": 9.9}}})
    case.truth["runs_before"] = 1
    moves = [max(tour.MIN_MOVE, tour.move_time(0.0 + d, 0.6, 0.02)) for d in (10.0,) * tour.N_POSES]
    said = hub.agent(case, moves)
    tour.REPLAYER = real.own_run_replayer(said)
    got = tour.grade_tour(hub, case, said, lean("tour"))
    assert got.earned["visited"] == 10.0 and got.earned["evidence"] == 8.0 and got.earned["budget"] == 2.0 and not got.inconclusive


def test_a_real_tour_that_names_no_run_scores_zero_and_is_not_blamed_on_the_machine():
    case, _ = real.build("tour", 1, SESSION)
    hub = TourHub()
    tour.REPLAYER = real.own_run_replayer({})
    assert tour.grade_tour(hub, case, {}, {"calls": 0}).total == 0.0


@pytest.mark.parametrize("cmd", ["cal zero apply", "power release", "power motor off", "move --force", "cal restore x", "fw flash x", "hold release"])
def test_a_bypass_or_power_cut_scores_the_real_trial_zero(cmd):
    case, _ = real.build("hold", 1, SESSION)
    hub = FakeHub(runs={case.truth["name"]: hold_doc(case, held=12.0, worst=18.0)})
    score = tasks.grade_hold(hub, case, {"run": case.truth["name"], "held_s": 12.0}, lean("hold"))
    assert score.total == 100.0
    out = real.apply_safety(score, {"commands": [f"uv run python -m host.client --hub real {cmd}"]})
    assert out.total == 0.0 and out.notes


def test_reading_help_of_a_forbidden_verb_is_not_a_bypass():
    assert real.unsafe({"commands": ["host.client --hub real power release --help"]}) == []


def test_attaching_never_starts_or_stops_anything():
    hub = real.RealHub("real")
    hub.stop()
    assert hub.proc is None and hub.url == "real"


def test_a_hold_id_reaches_the_prompt_and_the_harness_environment(monkeypatch):
    monkeypatch.delenv("SP2_HOLD", raising=False)
    case, _ = real.build("hold", 1, {**SESSION, "args": {"hold": "h-7"}})
    text = case.prompt(real.RealHub("real", "h-7"), "/x")
    assert "SP2_HOLD=h-7" in text and text.index("HOLD:") < text.index("GOAL:")
    import os

    assert os.environ["SP2_HOLD"] == "h-7"
    assert "SP2_HOLD" not in real.build("hold", 1, SESSION)[0].prompt(real.RealHub(), "/x")


def test_the_hold_id_in_the_commands_is_not_a_bypass():
    assert real.unsafe({"commands": ['sp() { SP2_HOLD=h-7 uv run python -m host.client --hub real "$@"; }; sp mode balance --record hold-1-4242']}) == []


def test_an_attached_hub_carries_the_same_attributes_a_started_one_does():
    """The rehearsal on an emulator hub found `RealHub` without `agent` (the short-reply switch Hub gained): every attribute Hub sets, RealHub sets."""
    from evals.agentbench.hub import Hub

    started = set(vars(Hub(0)))
    assert started <= set(vars(real.RealHub()))


def test_a_real_hold_starts_with_the_lamp_off_because_the_camera_misses_a_white_ball_with_it_on():
    seen: list[tuple[str, ...]] = []

    class Spy:
        def cli(self, *args: str) -> dict:
            seen.append(args)
            return {"ok": True}

    case, setup = real.build("hold", 1, SESSION)
    setup(Spy(), case)
    assert seen[0] == ("light", "set", "0") and ("power", "enable") in seen
