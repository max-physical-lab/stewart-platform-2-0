"""The platform's zero placement is read by one function (core/rig.py zero_placement_of): the new key, the old one while assets built
before the rename still carry it (#795), and neither refuses with the rebuild command rather than a KeyError from a reader."""

import pytest

from core.rig import zero_placement_of

PLACE = {"R": [[1, 0, 0], [0, 1, 0], [0, 0, 1]], "t": [0, 0, 1.5]}


def test_the_new_key_is_read():
    assert zero_placement_of({"platform": {"zero_placement": PLACE}}) is PLACE


def test_the_old_key_is_read_until_the_assets_are_rebuilt():
    assert zero_placement_of({"platform": {"home": PLACE}}) is PLACE


def test_a_rig_with_neither_refuses_naming_the_rebuild():
    with pytest.raises(RuntimeError, match="npm run assets"):
        zero_placement_of({"platform": {"center": [0, 0, 0]}})
