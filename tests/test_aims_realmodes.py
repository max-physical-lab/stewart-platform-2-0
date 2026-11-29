"""host/aims.py (the Return and Rally aims: defaults, ranges, the offset refused on a real machine) and host/realmodes.py (a mode
request's shape and limits, before anything moves). Pure: no simulator, no assets."""

import pytest

from host import aims, returner, rallylive
from host.ladder import FIRST_SCALE
from host.realmodes import parse
from host.trialmeter import TRIAL_MAX_S


def test_the_aims_are_the_modules_defaults_and_ranges():
    assert returner.AIM is aims.RETURN_AIM and rallylive.AIM is aims.RALLY_AIM and rallylive.RANGE is aims.RALLY_RANGE
    assert aims.RALLY_AIM["distance"] == 300.0 and aims.RETURN_AIM["distance"] == 1000.0


def test_return_aim_sets_only_what_the_message_names_and_checks_each():
    new = aims.return_aim(aims.RETURN_AIM, {"distance": 2000})
    assert new["distance"] == 2000.0 and new["azimuth"] == aims.RETURN_AIM["azimuth"]
    assert aims.RETURN_AIM["distance"] == 1000.0  # the old one is not touched
    for bad in ({"distance": -1}, {"azimuth": True}, {"height": float("nan")}, {"distance": "x"}):
        with pytest.raises(ValueError, match="return:"):
            aims.return_aim(aims.RETURN_AIM, bad)


def test_rally_aim_refuses_the_offset_on_a_real_machine_and_checks_the_ranges():
    assert aims.rally_aim(aims.RALLY_AIM, {"offset": 5.0})["offset"] == 5.0
    with pytest.raises(ValueError, match="simulated world"):
        aims.rally_aim(aims.RALLY_AIM, {"offset": 5.0}, offset_allowed=False)
    with pytest.raises(ValueError, match="rally: distance"):
        aims.rally_aim(aims.RALLY_AIM, {"distance": 900.0})


def test_a_mode_request_has_its_limits():
    r = parse({"mode": "balance", "secs": 20.0})
    assert (r.mode, r.secs, r.scale, r.record, r.base) == ("balance", 20.0, FIRST_SCALE, None, "home")
    assert parse({"mode": "balance", "secs": 20.0, "scale": 0.4}, done=0.25).scale == pytest.approx(0.4)


@pytest.mark.parametrize("msg, match", [
    ({"mode": "nope", "secs": 5}, "mode"),
    ({"mode": "balance"}, "secs"),
    ({"mode": "balance", "secs": TRIAL_MAX_S + 1}, "secs"),
    ({"mode": "balance", "secs": 5, "scale": 0.5}, "ladder allows"),
    ({"mode": "balance", "secs": 5, "record": "a/b"}, "record"),
    ({"mode": "catch", "secs": 5, "base": "home"}, None),
    ({"mode": "return", "secs": 5, "base": "plan"}, "base"),
    ({"mode": "balance", "secs": 5, "base": "plan"}, "base"),
])
def test_a_bad_request_is_refused_before_anything_moves(msg, match):
    if match is None:  # (base home is every mode's own: accepted)
        assert parse(msg).base == "home"
        return
    with pytest.raises(ValueError, match=match):
        parse(msg)


def test_a_scale_past_the_ladder_is_the_ladders_to_say():
    with pytest.raises(ValueError, match="ladder allows at most 0.4"):
        parse({"mode": "balance", "secs": 5, "scale": 0.5}, done=0.25)
