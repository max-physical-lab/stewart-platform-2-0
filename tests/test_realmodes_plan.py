"""host/served/realmodes.py plan and host/session/modegate.py require: a mode's start on a snapshot of the real machine is refused with every
missing item, or is its request. Pure: snapshots."""

import pytest

from host.served import realmodes
from host.session import modegate


def ready(**kw):
    base = dict(kind="real", power="on", tilt_cap=2.4, planner=True, camera="live")
    return modegate.Snapshot(**{**base, **kw})


def test_a_mode_refused_names_every_missing_item_and_changes_nothing():
    snap = ready(power="off")
    with pytest.raises(ValueError) as e:
        realmodes.plan(snap, {"mode": "balance", "secs": 10.0})
    lines = str(e.value).splitlines()
    assert lines[0].startswith("mode balance: not ready") and "  power:" in lines[1]


def test_secs_is_required_and_bounded():
    snap = ready()
    with pytest.raises(ValueError, match="secs"):
        realmodes.plan(snap, {"mode": "balance"})
    with pytest.raises(ValueError, match="secs"):
        realmodes.plan(snap, {"mode": "balance", "secs": 500.0})


def test_a_ready_balance_runs_at_the_scale_asked_or_at_the_whole_cap():
    for msg, scale in (({}, 1.0), ({"scale": 0.4}, 0.4)):
        p = realmodes.plan(ready(), {"mode": "balance", "secs": 10.0, **msg})
        assert (p.secs, p.scale) == (10.0, scale)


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
