"""host/modereg.py: the one registry of the host's modes (names, the page's labels, which ones go about home first)."""

import dataclasses

import pytest

from host.modereg import MODES, ModeSpec


def test_the_registry_names_every_mode_the_host_runs():
    assert list(MODES) == ["idle", "stream", "move", "script", "balance", "catch", "return", "rally"]


def test_only_the_four_modes_that_home_first_are_homing():
    assert {name for name, spec in MODES.items() if spec.homing} == {"balance", "catch", "return", "rally"}


def test_each_label_is_the_mode_name_capitalised():
    assert all(spec.label == name.capitalize() for name, spec in MODES.items())


def test_a_spec_is_frozen_and_homing_is_off_by_default():
    assert ModeSpec("X").homing is False
    with pytest.raises(dataclasses.FrozenInstanceError):
        MODES["idle"].label = "Other"  # type: ignore[misc] — the point of the test
