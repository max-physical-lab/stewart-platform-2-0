"""host/safety/turnres.py: the whole-turn decision for a leg the G474 refused as ambiguous, with the margins derived there. Pure: no link, no
camera. Every refusal is checked at its boundary, and the q_ref is always the camera's crank (never the reference or the file)."""

from __future__ import annotations

import math

import pytest

from host.cal.camnoise import SIGMA_STILL_DEG
from host.link.calmodel import TURN
from host.base.linkvocab import QREF_MAX
from host.safety import turnres
from host.safety.turnres import AGREE, AGREE_DEG, DELTA_ERR_DEG, RETRY_S, pick


def test_agree_is_the_derived_four_sigma_of_the_crank_difference():
    expect = 4 * math.sqrt(2 * SIGMA_STILL_DEG**2 + (DELTA_ERR_DEG / math.sqrt(3)) ** 2)
    assert AGREE_DEG == pytest.approx(expect)
    assert AGREE_DEG == pytest.approx(0.912, abs=0.001)  # the value the report states


def test_agree_is_at_most_a_sixth_of_the_g474_window():
    window = 0.25 * TURN  # fw_turn.c AMBIGUOUS: a quarter of a turn
    assert AGREE <= window / 6


def test_retry_is_two_no_reply_periods_of_misses():
    assert RETRY_S == pytest.approx(2 * 3 * 0.15)  # FW_MISSES 3, FW_NO_REPLY 0.15 (fw_cfg.h)


def test_a_camera_that_agrees_gives_the_camera_as_the_q_ref():
    p = pick(2, reference=0.20, delta=-0.10, camera=0.10 + math.radians(0.1))
    assert p.accepted and p.q_ref == pytest.approx(0.10 + math.radians(0.1))


def test_the_camera_picks_the_whole_turn():
    residue = 0.10
    camera = residue + 2 * TURN + math.radians(0.01)  # two whole turns up: the camera's turn, not the reference's
    p = pick(2, reference=0.20, delta=residue - 0.20, camera=camera)
    assert p.accepted and p.q_ref == pytest.approx(camera)


@pytest.mark.parametrize("off_deg, accepted", [(0.9, True), (0.92, False), (-0.9, True), (-0.92, False)])
def test_the_agreement_margin_is_exact(off_deg, accepted):
    residue = 0.10
    p = pick(1, reference=0.20, delta=residue - 0.20, camera=residue + math.radians(off_deg))
    assert p.accepted is accepted
    if not accepted:
        assert "disagree" in p.why and "not relabelled" in p.why


def test_a_camera_half_a_turn_off_is_refused_not_placed_on_the_other_turn():
    residue = 0.10
    p = pick(1, reference=0.20, delta=residue - 0.20, camera=residue + TURN / 2)
    assert not p.accepted and "disagree" in p.why


def test_a_leg_the_text_does_not_name_is_refused_saying_so():
    p = pick(5, reference=0.2, delta=None, camera=0.2)
    assert not p.accepted and "not named ambiguous" in p.why and "not guessed" in p.why


def test_no_reference_is_refused():
    p = pick(0, reference=None, delta=0.1, camera=0.2)
    assert not p.accepted and "no reference" in p.why


def test_no_fresh_camera_pose_is_refused():
    p = pick(0, reference=0.2, delta=0.0, camera=None)
    assert not p.accepted and "no fresh trusted camera pose" in p.why


def test_a_crank_the_constant_cannot_name_is_refused():
    camera = QREF_MAX + 0.05
    p = pick(3, reference=camera, delta=0.0, camera=camera)  # agrees with the residue, but past what a CONFIG names
    assert not p.accepted and "beyond what a CONFIG can name" in p.why


def test_the_reference_is_never_the_answer_even_when_it_agrees():
    camera = 0.30
    # residue = reference + delta = 0.30 = camera: the q_ref is the camera's, not the file's
    p = pick(4, reference=0.30 + 3 * TURN, delta=-3 * TURN, camera=camera)
    assert p.accepted and p.q_ref == pytest.approx(camera) and p.q_ref != pytest.approx(0.30 + 3 * TURN)


def test_a_refusal_is_not_accepted_and_carries_its_reason():
    p = turnres.Pick(0, None, "why")
    assert not p.accepted and p.why == "why"
    assert turnres.Pick(0, 0.0).accepted  # a q_ref of zero is a q_ref, not a refusal


def test_the_margin_is_stated_in_degrees_for_the_message():
    p = pick(1, reference=0.20, delta=0.0, camera=0.20 + math.radians(2.0))
    assert not p.accepted and f"{AGREE_DEG:.2f}°" in p.why


@pytest.mark.parametrize("off_deg", [6.0, -10.0])
def test_under_a_re_zero_a_slipped_leg_is_read_on_the_encoders_turn_nearest_the_camera_never_on_the_camera(off_deg):
    """A gear that slipped leaves the camera and the encoder apart for good (REAL 12-12: ±10° after the plate slumped unpowered). Only a camera
    re-zero may read such a leg: on the encoder's own turn nearest the camera (the G474 accepts that reference), flagged as a slip."""
    residue = 0.10
    camera = residue + 2 * TURN + math.radians(off_deg)
    assert not pick(1, reference=0.20, delta=residue - 0.20, camera=camera).accepted
    p = pick(1, reference=0.20, delta=residue - 0.20, camera=camera, rezeroing=True)
    assert p.q_ref == pytest.approx(residue + 2 * TURN) and p.slip == pytest.approx(math.radians(off_deg))
