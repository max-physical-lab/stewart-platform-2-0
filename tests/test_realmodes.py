"""host/served/realmodes.py (a mode request's shape and limits, before anything moves). Pure: no simulator, no assets."""

import pytest

from host.safety.ladder import FIRST_SCALE
from host.served.realmodes import parse
from host.safety.trialmeter import TRIAL_MAX_S


def test_a_mode_request_has_its_limits():
    r = parse({"mode": "balance", "secs": 20.0})
    assert (r.mode, r.secs, r.scale, r.record, r.base) == ("balance", 20.0, FIRST_SCALE, None, "home")
    assert parse({"mode": "balance", "secs": 20.0, "scale": 0.4}, done=0.25).scale == pytest.approx(0.4)


@pytest.mark.parametrize(
    "msg, match",
    [
        ({"mode": "nope", "secs": 5}, "mode"),
        ({"mode": "balance"}, "secs"),
        ({"mode": "balance", "secs": TRIAL_MAX_S + 1}, "secs"),
        ({"mode": "balance", "secs": 5, "scale": 0.5}, "ladder allows"),
        ({"mode": "balance", "secs": 5, "record": "a/b"}, "record"),
        ({"mode": "script", "secs": 5, "base": "home"}, None),
        ({"mode": "move", "secs": 5, "base": "plan"}, "base"),
        ({"mode": "balance", "secs": 5, "base": "plan"}, "base"),
    ],
)
def test_a_bad_request_is_refused_before_anything_moves(msg, match):
    if match is None:  # (base home is every mode's own: accepted)
        assert parse(msg).base == "home"
        return
    with pytest.raises(ValueError, match=match):
        parse(msg)


def test_a_scale_past_the_ladder_is_the_ladders_to_say():
    with pytest.raises(ValueError, match="ladder allows at most 0.4"):
        parse({"mode": "balance", "secs": 5, "scale": 0.5}, done=0.25)
