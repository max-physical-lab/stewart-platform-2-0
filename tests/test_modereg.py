"""host/contract/modereg.py: the one registry of the host's modes (names, the page's labels, which ones go about home first)."""

import dataclasses

import pytest

from host.contract.modereg import MODES, ModeSpec, hello_modes


def test_the_registry_names_every_mode_the_host_runs():
    assert list(MODES) == ["idle", "stream", "move", "script", "balance"]  # (Catch, Return and Rally are gone)


def test_only_balance_homes_first():
    assert {name for name, spec in MODES.items() if spec.homing} == {"balance"}


def test_each_label_is_the_mode_name_capitalised():
    assert all(spec.label == name.capitalize() for name, spec in MODES.items())


def test_groups_and_needs():
    assert {n for n, m in MODES.items() if m.group == "Auto"} == {n for n, m in MODES.items() if m.homing}
    assert all(m.summary for m in MODES.values()) and not any(m.needs for n, m in MODES.items() if not m.homing)
    assert [m["name"] for m in hello_modes()] == list(MODES) and set(hello_modes()[0]) == {
        "name",
        "label",
        "group",
        "summary",
    }


def test_a_spec_is_frozen_and_homing_is_off_by_default():
    assert ModeSpec("X").homing is False
    with pytest.raises(dataclasses.FrozenInstanceError):
        MODES["idle"].label = "Other"  # type: ignore[misc] — the point of the test


def test_every_code_a_mode_needs_is_a_code_of_the_readiness_table():
    from host.session.modegate import CODES

    assert all(set(spec.needs) <= set(CODES) for spec in MODES.values())


def test_every_stage_a_mode_names_is_a_ladder_stage_and_matches_stage_of():
    from host.safety.ladder import STAGES, stage_of

    assert all(spec.stage is None or spec.stage in STAGES for spec in MODES.values())
    assert {n: spec.stage for n, spec in MODES.items() if spec.stage} == {"balance": "S1"}
    assert stage_of("balance", True) == "S2"


def test_the_readiness_codes_have_no_ext():
    from host.session.modegate import CODES

    assert (
        {"power", "pose", "lease", "busy", "step", "camera", "ball", "tilt_cap", "planner", "stage_max", "lag"}
        <= set(CODES)
        and "rig" not in CODES
        and "ext" not in CODES
        and "signoff" not in CODES
    )
