"""host/safety/turnres.py: the whole-turn decision for a leg the G474 refused as ambiguous. Pure: no link, no camera. The camera is the absolute
authority for the whole turn: the q_ref is the encoder's fraction on the camera's nearest whole turn, whatever the encoder reads now. Only the
inputs' own absence and the G474's own limit refuse a pick."""

from __future__ import annotations

import math

import pytest

from host.link.calmodel import TURN
from host.base.linkvocab import QREF_MAX
from host.safety import turnres
from host.safety.turnres import RETRY_S, pick


def test_retry_is_two_no_reply_periods_of_misses():
    assert RETRY_S == pytest.approx(2 * 3 * 0.15)  # FW_MISSES 3, FW_NO_REPLY 0.15 (fw_cfg.h)


def test_a_camera_that_agrees_keeps_the_encoders_fraction_on_the_camera_turn():
    residue = 0.10
    p = pick(2, reference=0.20, delta=residue - 0.20, camera=residue + math.radians(0.1))
    assert p.accepted and p.q_ref == pytest.approx(residue)


@pytest.mark.parametrize("off_deg", [0.9, 0.92, -0.9, -0.92, 6.0, -10.0])
def test_a_camera_off_the_encoder_is_never_refused_for_the_disagreement(off_deg):
    """The encoder's disagreement with the camera is not a gate: any gap the G474 can take is relabelled on the camera's turn."""
    residue = 0.10
    p = pick(1, reference=0.20, delta=residue - 0.20, camera=residue + math.radians(off_deg))
    assert p.accepted and "disagree" not in p.why


def test_the_camera_picks_the_whole_turn_and_the_encoder_keeps_the_fraction():
    residue = 0.10
    camera = residue + 2 * TURN + math.radians(0.01)
    p = pick(2, reference=0.20, delta=residue - 0.20, camera=camera)
    assert p.accepted and p.q_ref == pytest.approx(residue + 2 * TURN)


def test_a_residue_twenty_degrees_off_the_camera_is_relabelled_one_turn_up():
    residue = 0.10
    camera = residue + math.radians(20.0)
    p = pick(0, reference=0.20, delta=residue - 0.20, camera=camera)
    assert p.accepted and p.q_ref == pytest.approx(residue + TURN)


def test_a_leg_the_text_does_not_name_is_refused_saying_so():
    p = pick(5, reference=0.2, delta=None, camera=0.2)
    assert not p.accepted and "not named ambiguous" in p.why and "not guessed" in p.why


def test_with_no_reference_the_leg_is_measured_from_the_cameras_crank():
    """#1904: refused, the leg had no way out: its Δ is from an angle the host does not have, and a reboot brought the same refusal back."""
    p = pick(0, reference=None, delta=0.1, camera=0.2)
    assert p.accepted and p.q_ref == 0.2


@pytest.mark.parametrize("delta, camera, why", [(None, 0.2, "not named ambiguous"), (0.1, None, "camera pose")])
def test_with_no_reference_a_leg_not_named_or_not_seen_is_refused(delta, camera, why):
    p = pick(0, reference=None, delta=delta, camera=camera)
    assert not p.accepted and why in p.why


def test_with_no_reference_a_camera_crank_the_constant_cannot_name_is_refused():
    p = pick(3, reference=None, delta=0.1, camera=QREF_MAX + 0.05)
    assert not p.accepted and "beyond what a CONFIG can name" in p.why
    assert pick(3, reference=None, delta=0.1, camera=QREF_MAX - 0.05).accepted


def test_no_fresh_camera_pose_is_refused():
    p = pick(0, reference=0.2, delta=0.0, camera=None)
    assert not p.accepted and "no fresh trusted camera pose" in p.why


def test_a_crank_the_constant_cannot_name_is_refused():
    camera = QREF_MAX + 0.05
    p = pick(3, reference=camera, delta=0.0, camera=camera)  # agrees with the residue, but past what a CONFIG names
    assert not p.accepted and "beyond what a CONFIG can name" in p.why


def test_the_reference_is_never_the_answer_even_when_it_agrees():
    camera = 0.30
    p = pick(4, reference=0.30 + 3 * TURN, delta=-3 * TURN, camera=camera)
    assert p.accepted and p.q_ref == pytest.approx(0.30) and p.q_ref != pytest.approx(0.30 + 3 * TURN)


def test_a_refusal_is_not_accepted_and_carries_its_reason():
    p = turnres.Pick(0, None, "why")
    assert not p.accepted and p.why == "why"
    assert turnres.Pick(0, 0.0).accepted  # a q_ref of zero is a q_ref, not a refusal
