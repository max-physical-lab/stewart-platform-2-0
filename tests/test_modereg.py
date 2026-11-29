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


def test_every_calibration_step_a_mode_needs_is_a_step_of_the_calibration_file():
    from ident.calfile import STEPS

    assert all(spec.needs <= set(STEPS) for spec in MODES.values())


def test_every_stage_a_mode_names_is_a_ladder_stage_and_matches_stage_of():
    from host.ladder import STAGES, stage_of

    assert all(spec.stage is None or spec.stage in STAGES for spec in MODES.values())
    assert {n: spec.stage for n, spec in MODES.items() if spec.stage} == {
        "balance": "S1", "catch": "S3", "return": "S4", "rally": "S5"}
    assert stage_of("balance", True) == "S2"


def test_the_missing_codes_are_the_readiness_table():
    from host.modereg import CODES

    assert {"rig", "signoff", "power", "pose", "lease", "busy", "step", "camera", "ball", "tilt_cap", "ladder", "planner",
            "stage_max", "lag"} <= set(CODES)
    assert "ext" not in CODES
