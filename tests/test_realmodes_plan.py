"""host/served/realmodes.py plan and host/session/modegate.py require: a mode's start on a snapshot of the real machine is refused with every
missing item, or runs at the stage and scale the ladder allows. Pure: snapshots."""

import pytest

from host.served import realmodes
from host.session import modegate


def ready(**kw):
    base = dict(kind="real", power="on", tilt_cap=2.4, planner=True, stage_max="S2", camera="live")
    return modegate.Snapshot(**{**base, **kw})


def test_a_ready_s1_balance_runs_at_the_first_rung_and_its_plan_says_so():
    snap = ready(camera="none", stage_max="S1")
    p = realmodes.plan(snap, {"mode": "balance", "secs": 10.0})
    assert (p.stage, p.scale) == ("S1", 0.25) and p.request.secs == 10.0


def test_a_mode_refused_names_every_missing_item_and_changes_nothing():
    snap = ready(power="off")
    with pytest.raises(ValueError) as e:
        realmodes.plan(snap, {"mode": "balance", "secs": 10.0})
    lines = str(e.value).splitlines()
    assert lines[0].startswith("mode balance: not ready") and "  power:" in lines[1]


def test_secs_is_required_and_bounded():
    snap = ready(camera="none", stage_max="S1")
    with pytest.raises(ValueError, match="secs"):
        realmodes.plan(snap, {"mode": "balance"})
    with pytest.raises(ValueError, match="secs"):
        realmodes.plan(snap, {"mode": "balance", "secs": 500.0})


def test_a_scale_above_the_allowance_is_refused_with_the_allowance():
    snap = ready(camera="none", stage_max="S2")
    with pytest.raises(ValueError, match="ladder allows at most"):
        realmodes.plan(snap, {"mode": "balance", "secs": 10.0, "scale": 0.64})


def test_s2_needs_no_earlier_pass_and_takes_any_scale():
    snap = ready(camera="live", stage_max="S2")
    for msg, scale in (({}, 1.0), ({"scale": 0.4}, 0.4)):  # (none named: all of the certified cap)
        p = realmodes.plan(snap, {"mode": "balance", "secs": 10.0, **msg})
        assert p.stage == "S2" and p.scale == p.request.scale == pytest.approx(scale)


def test_a_mode_with_no_stage_runs_without_a_ladder():
    snap = ready(kind="real", power="off")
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
