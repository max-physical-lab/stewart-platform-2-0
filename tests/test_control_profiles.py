"""control/balancer.py PROFILES: a named bundle of ControlSpec fields that --ctl accepts next to k=v."""

import pytest

from control.balancer import PROFILES, ControlSpec, overrides


def test_a_profile_expands_to_its_fields_and_explicit_fields_win_over_it():
    assert overrides("windy") == {"i_band": 40.0, "i_speed": 60.0, "i_dwell": 0.15}
    assert overrides("windy,i_band=25,guard=0") == {"i_band": 25.0, "i_speed": 60.0, "i_dwell": 0.15, "guard": 0.0}
    assert overrides("") == {}


def test_every_profile_field_is_a_control_field_and_the_default_spec_is_untouched():
    for fields in PROFILES.values():
        assert set(fields) <= set(ControlSpec.__dataclass_fields__)
    assert ControlSpec().i_band == 10.0 and ControlSpec().i_speed == 1e9  # the default stays the gate-off one


def test_an_unknown_name_is_refused():
    with pytest.raises(ValueError, match="not a profile"):
        overrides("windyy")
