"""host/served/realmodes.py (a mode request's shape and limits, before anything moves). Pure: no simulator, no assets."""

import pytest

from control.balltests import SECS, program
from host.safety.ladder import TOP
from host.served.realmodes import parse
from host.safety.trialmeter import TRIAL_MAX_S


def test_a_mode_request_has_its_limits():
    r = parse({"mode": "balance", "secs": 20.0})
    assert (r.mode, r.secs, r.scale, r.record, r.base) == ("balance", 20.0, TOP, None, "home")
    assert parse({"mode": "balance", "secs": 20.0, "scale": 0.4}).scale == pytest.approx(0.4)


@pytest.mark.parametrize(
    "msg, match",
    [
        ({"mode": "nope", "secs": 5}, "mode"),
        ({"mode": "balance"}, "secs"),
        ({"mode": "balance", "secs": TRIAL_MAX_S + 1}, "secs"),
        ({"mode": "balance", "secs": 5, "scale": 1.5}, "ladder allows"),
        ({"mode": "balance", "secs": 5, "record": "a/b"}, "record"),
        ({"mode": "script", "secs": 5, "base": "home"}, None),
        ({"mode": "move", "secs": 5, "base": "plan"}, "base"),
        ({"mode": "balance", "secs": 5, "base": "plan"}, "base"),
        ({"mode": "balance", "test": "G9"}, "test 'G9': one of G1"),
        ({"mode": "balance", "test": "G4", "seed": -1}, "seed -1"),
        ({"mode": "balance", "test": "G4", "seed": True}, "seed True"),
        ({"mode": "balance", "test": "G4", "secs": 20}, "test G4 says itself .*: no secs"),
        ({"mode": "balance", "test": "G4", "at": [10, 0]}, "no at"),
        ({"mode": "balance", "secs": 5, "seed": 1}, "name the test"),
        ({"mode": "script", "test": "G4"}, "test is balance's"),
    ],
)
def test_a_bad_request_is_refused_before_anything_moves(msg, match):
    if match is None:  # (base home is every mode's own: accepted)
        assert parse(msg).base == "home"
        return
    with pytest.raises(ValueError, match=match):
        parse(msg)


def test_a_balance_requests_ctl_sets_tunable_fields_of_the_law_and_nothing_else():
    assert parse({"mode": "balance", "secs": 20.0}).ctl == ""
    assert parse({"mode": "balance", "secs": 20.0, "ctl": "e=1.5,rest=5,rest_lean=0"}).ctl == "e=1.5,rest=5,rest_lean=0"
    for bad in ("tilt_max=20", "target=1", "e=0", "rest=-1", "omega=nan", "e", 3):
        with pytest.raises(ValueError, match="ctl|k=v"):
            parse({"mode": "balance", "secs": 20.0, "ctl": bad})


def test_a_ball_test_is_named_by_its_level_and_seed_alone():
    r = parse({"mode": "balance", "test": "G4", "seed": 7, "record": "t"})
    assert (r.test, r.secs, r.at, r.record) == (program("G4", 7), SECS, None, "t")
    assert parse({"mode": "balance", "test": "G4"}).test == program("G4", 0)
    assert parse({"mode": "balance", "secs": 5.0}).test is None
