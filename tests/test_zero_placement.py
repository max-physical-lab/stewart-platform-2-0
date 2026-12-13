"""The platform's zero placement is read by one function (core/rig.py zero_placement_of): the key `zero_placement`, alone. A rig JSON
built before the rename (#795) carries only the old `home` key: refused with the rebuild command, never read (a reader would drift)."""

import pytest

from core.rig import zero_placement_of

PLACE = {"R": [[1, 0, 0], [0, 1, 0], [0, 0, 1]], "t": [0, 0, 1.5]}


def test_the_new_key_is_read():
    assert zero_placement_of({"platform": {"zero_placement": PLACE}}) is PLACE


def test_the_old_key_alone_is_refused_naming_the_rebuild():
    with pytest.raises(RuntimeError, match="npm run assets"):
        zero_placement_of({"platform": {"home": PLACE}})


def test_a_rig_with_neither_refuses_naming_the_rebuild():
    with pytest.raises(RuntimeError, match="npm run assets"):
        zero_placement_of({"platform": {"center": [0, 0, 0]}})
