"""host/served/realmodes.py plan and host/session/modegate.py require: a mode's start on a snapshot of the real machine is refused with every
missing item, or runs at the stage and scale the ladder allows. And the ladder's status for the hub. Pure: snapshots, tmp files."""

import pytest
from typing import Any

from host.served import realmodes
from host.session import modegate
from host.safety.ladder import Evidence, Ladder, status

SIG = "abc"


def ready(**kw):
    base = dict(kind="real", power="on", tilt_cap=2.4, planner=True, stage_max="S2", sig=SIG, camera="live")
    return modegate.Snapshot(**{**base, **kw})


def passed_s1(store, scale=0.25):
    Ladder(store, "real").add(
        Evidence(
            stage="S1",
            mode="balance",
            machine="real",
            scale=scale,
            secs=12.0,
            ended="done",
            ok=True,
            checks=[],
            sig=SIG,
            at="2026-11-29T00:00:00Z",
        )
    )


def test_a_ready_s1_balance_runs_at_the_first_rung_and_its_plan_says_so(tmp_path):
    snap = ready(camera="none", ladder=Ladder(tmp_path / "l.json", "real"), stage_max="S1")
    p = realmodes.plan(snap, {"mode": "balance", "secs": 10.0})
    assert (p.stage, p.scale) == ("S1", 0.25) and p.request.secs == 10.0


def test_a_mode_refused_names_every_missing_item_and_changes_nothing(tmp_path):
    snap = ready(power="off", ladder=Ladder(tmp_path / "l.json", "real"))
    with pytest.raises(ValueError) as e:
        realmodes.plan(snap, {"mode": "balance", "secs": 10.0})
    lines = str(e.value).splitlines()
    assert lines[0].startswith("mode balance: not ready") and "  power:" in lines[1]


def test_secs_is_required_and_bounded(tmp_path):
    snap = ready(camera="none", ladder=Ladder(tmp_path / "l.json", "real"), stage_max="S1")
    with pytest.raises(ValueError, match="secs"):
        realmodes.plan(snap, {"mode": "balance"})
    with pytest.raises(ValueError, match="secs"):
        realmodes.plan(snap, {"mode": "balance", "secs": 500.0})


def test_a_scale_above_the_allowance_is_refused_with_the_allowance(tmp_path):
    snap = ready(camera="none", ladder=Ladder(tmp_path / "l.json", "real"), stage_max="S2")
    with pytest.raises(ValueError, match="ladder allows at most"):
        realmodes.plan(snap, {"mode": "balance", "secs": 10.0, "scale": 0.64})


def test_s2_needs_no_earlier_pass_and_takes_any_scale(tmp_path):
    snap = ready(
        camera="live", ladder=Ladder(tmp_path / "l.json", "real"), stage_max="S2"
    )  # (no evidence at all, #623)
    for msg, scale in (({}, 1.0), ({"scale": 0.4}, 0.4)):  # (none named: all of the certified cap)
        p = realmodes.plan(snap, {"mode": "balance", "secs": 10.0, **msg})
        assert p.stage == "S2" and p.scale == p.request.scale == pytest.approx(scale)


def test_a_mode_with_no_stage_runs_without_a_ladder(tmp_path):
    snap = ready(kind="real", ladder=Ladder(tmp_path / "l.json", "real"), power="off")
    p = realmodes.plan(snap, {"mode": "idle", "secs": 1.0})
    assert (p.stage, p.scale) == (None, None)


def test_base_is_balance_s_only_and_only_home_is_offered():
    with pytest.raises(ValueError, match="base is balance's"):
        realmodes.parse({"mode": "script", "secs": 5.0, "base": "plan"})
    with pytest.raises(ValueError, match="only 'home'"):
        realmodes.parse({"mode": "balance", "secs": 5.0, "base": "plan"})


def test_at_is_a_balance_point_of_two_finite_numbers():
    assert realmodes.parse({"mode": "balance", "secs": 5.0, "at": [20, -10.5]}).at == (20.0, -10.5)
    assert realmodes.parse({"mode": "balance", "secs": 5.0}).at is None
    with pytest.raises(ValueError, match="at is balance's"):
        realmodes.parse({"mode": "script", "secs": 5.0, "at": [1, 2]})
    for bad in ([1], [1, 2, 3], [1, "2"], [1, float("nan")], [True, 2], "1,2", 5):
        with pytest.raises(ValueError, match="want \\[x, y\\]"):
            realmodes.parse({"mode": "balance", "secs": 5.0, "at": bad})


def test_at_on_a_mode_that_is_no_trial_is_refused_not_dropped():
    """`mode idle --at 10,0` answered ok with the ball not set down (the command only reached the trial modes' parse)."""
    from host.served import realcmd

    for name in ("idle", "move", "script"):
        with pytest.raises(ValueError, match="at is balance's"):
            realcmd.mode(None, name, {"mode": name, "at": [10, 0]})


def test_the_ladder_status_the_hub_answers(tmp_path):
    passed_s1(tmp_path / "l.json", 0.25)
    doc: dict[str, Any] = status(Ladder(tmp_path / "l.json", "real"), SIG)
    assert doc["sig"] == SIG and doc["machine"] == "real" and set(doc["stages"]) == {"S1", "S2"}
    assert (
        doc["stages"]["S1"]["passed"]
        and not doc["stages"]["S2"]["passed"]
        and doc["stages"]["S2"]["allowed"] == pytest.approx(1.0)
    )


def test_finish_keeps_a_done_trial_and_no_other(tmp_path):
    from host.served import realmodes
    from host.safety.trialmeter import Meter, Trial
    import numpy as np

    tr = Trial("balance", "S1", 0.25, 0.0, 12.0, None)
    m = Meter(tr, np.zeros(6))
    for i in range(120):
        m.sample(i * 0.1, (0.1, 0, 0, 0, 0, 0))
    store = tmp_path / "ladder.emu.json"
    stopped = realmodes.finish(tr, m, "stopped", SIG, "emu", store, 0.0)
    assert (
        stopped is not None and stopped.ok is False and stopped.ended == "stopped"
    )  # judged; a stopped trial is no evidence
    assert not store.exists()
    ev = realmodes.finish(tr, m, "done", SIG, "emu", store, 0.0)
    assert ev is not None and ev.ok and Ladder(store, "emu").passed("S1", SIG)
    assert realmodes.finish(None, None, "done", SIG, "emu", store, 0.0) is None
    assert realmodes.store_path("real").name == "ladder.json" and realmodes.store_path("emu").name == "ladder.emu.json"
