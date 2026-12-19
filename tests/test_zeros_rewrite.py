"""The machine's zeros state and the IMU tilt watch (the calibration rewrite, phase 1).

The state is the machine's, not a leg's: trusted(source, rev) or doubted(reason, legs). Doubted refuses Enable and names the one remedy (the board
calibration). The watch is detect only: it judges each look's tilt residual against zeroswatch.THRESHOLD_DEG (#992); the look itself is tested in
test_zeroswatch_look.py."""

from __future__ import annotations

import numpy as np
import pytest

from core.rig import rig_of
from host.rules import zeros, zeroswatch
from kin.crank import CrankIK, pose_of, pose_rotation

ik = CrankIK(rig_of())
EZ = np.array([0.0, 0.0, 1.0])
WHOLE_TURN = np.radians(360.0 / 16.0)  # one crank turn at the gear's ratio 16: 22.5 deg


# --- the state -------------------------------------------------------------------------------------------------


def test_trusted_zeros_name_their_source_and_rev():
    z = zeros.Zeros(zeros.TRUSTED, source=zeros.VISION, rev=2011)
    assert z.refusal() is None
    with pytest.raises(ValueError, match="source and rev"):
        zeros.Zeros(zeros.TRUSTED, source=None, rev=2011)  # a zero with no writer is not a zero
    with pytest.raises(ValueError, match="source and rev"):
        zeros.Zeros(zeros.TRUSTED, source="imu", rev=2011)  # only the board calibration writes zeros


def test_doubted_zeros_refuse_motion_and_name_the_still_remedy_never_enable():
    z = zeros.Zeros(zeros.DOUBTED, reason="a whole-turn jump on leg 2 (turn_jump)", legs=(2,))
    msg = z.refusal()
    assert msg is not None
    assert msg.startswith("motion refused")  # Enable is never refused for the zeros (#1559)
    assert "whole-turn jump" in msg  # the reason is named as given
    assert "board" in msg and "stickers" in msg and "still" in msg  # the one remedy, the same for every leg
    with pytest.raises(ValueError, match="reason"):
        zeros.Zeros(zeros.DOUBTED, reason="")


def test_the_state_round_trips_through_the_store_document():
    """to_doc() is the `zeros` block of the store document; from_doc() reads the whole document (the block sits under `zeros`)."""
    t = zeros.Zeros(zeros.TRUSTED, source=zeros.VISION, rev=7)
    assert zeros.Zeros.from_doc({"zeros": t.to_doc()}) == t
    d = zeros.Zeros(zeros.DOUBTED, reason="tilt watch", legs=(0, 4))
    assert zeros.Zeros.from_doc({"zeros": d.to_doc()}) == d


def test_a_store_with_no_zeros_written_is_doubted_not_trusted():
    z = zeros.Zeros.from_doc({})
    assert z.state == zeros.DOUBTED and z.refusal() is not None


# --- the watch: detect only -------------------------------------------------------------------------------------


def test_unclosed_reads_say_nothing_and_are_never_ok():
    w = zeroswatch.Watch(threshold_deg=1.0, streak=2)
    w2, status = zeroswatch.step(w, float("inf"))
    assert status == zeroswatch.UNCLOSED
    assert w2.streak == 2  # no gravity judgement: the streak stays, and it is not counted as a clean hold


def test_k_holds_over_the_threshold_make_a_doubt_and_a_clean_hold_resets_it():
    w = zeroswatch.Watch(threshold_deg=1.0)
    statuses = []
    for r in (2.0, 2.0, 0.1, 2.0, 2.0, 2.0):
        w, s = zeroswatch.step(w, r)
        statuses.append(s)
    assert statuses == ["suspect", "suspect", "ok", "suspect", "suspect", zeroswatch.DOUBT]


def test_an_unset_threshold_judges_nothing():
    with pytest.raises(ValueError, match="threshold"):
        zeroswatch.step(zeroswatch.Watch(threshold_deg=None), 5.0)


# --- the watch against the kinematics: what the tilt sees --------------------------------------------------------


def _home() -> tuple[np.ndarray, np.ndarray]:
    """The first level pose the crank closes at, going down from 120 mm: its cranks and its pose (the FK guess)."""
    for z in np.arange(120.0, 40.0, -1.0):
        q, ok = ik.reach(pose_of(pose_rotation(0.0, 0.0, 0.0), [0.0, 0.0, z]), None, None)
        if np.all(ok):
            q = np.asarray(q, float)
            return q, ik.forward(q, np.zeros(6))
    raise AssertionError("no level home pose closes")


def _residual(q0, q1) -> float:
    """The tilt the watch would see: the angle between the vertical the reads' FK gives and the true one (deg); inf: the reads close no pose."""
    from host.cal import imucal

    try:
        v1 = imucal.plate_vertical(ik, EZ, q1)
    except ValueError:
        return float("inf")
    v0 = imucal.plate_vertical(ik, EZ, q0)
    return float(np.degrees(np.arccos(np.clip(np.dot(v0, v1), -1.0, 1.0))))


def test_a_single_leg_whole_turn_tilts_the_plate_where_it_closes():
    q0, _ = _home()
    # the directions that close at this pose; the others read as unclosed (the next test)
    seen = {}
    for leg in range(6):
        for sgn in (+1, -1):
            d = np.zeros(6)
            d[leg] = sgn * WHOLE_TURN
            r = _residual(q0, q0 + d)
            if np.isfinite(r):
                seen[(leg, sgn)] = r
    assert len(seen) >= 3, f"too few closing single-leg whole turns to test: {seen}"
    assert all(r > 1.0 for r in seen.values()), f"a closing single-leg whole turn should tilt the plate: {seen}"


def test_a_slip_that_closes_no_pose_is_unclosed_not_ok():
    """Since the FK also starts from the far seeds (#1085) every single whole turn at this home closes a pose (and tilts it); two whole turns
    the cranks cannot fold through close none in half the directions: those read as unclosed, never as ok."""
    q0, _ = _home()
    closed, unclosed = [], []
    for leg in range(6):
        for sgn in (+1, -1):
            d = np.zeros(6)
            d[leg] = sgn * 2 * WHOLE_TURN
            (closed if np.isfinite(_residual(q0, q0 + d)) else unclosed).append((leg, sgn))
    assert unclosed, "expected some two-turn directions to close no pose at this home"
    w = zeroswatch.Watch(threshold_deg=0.5)
    for leg, sgn in unclosed:
        d = np.zeros(6)
        d[leg] = sgn * 2 * WHOLE_TURN
        _, status = zeroswatch.step(w, _residual(q0, q0 + d))
        assert status == zeroswatch.UNCLOSED, (leg, sgn, status)


def test_alternating_and_tri_symmetric_patterns_are_tilt_blind():
    """The plate's vertical is unchanged by these whole-turn patterns at level: pure height or yaw. Only continuity sees them."""
    q0, _ = _home()
    for pattern in ([1, -1, 1, -1, 1, -1], [1, 0, 1, 0, 1, 0]):
        d = WHOLE_TURN * np.array(pattern, float)
        r = _residual(q0, q0 + d)
        assert np.isfinite(r) and r < 0.01, f"{pattern} should be invisible to tilt: {r}"
        _, status = zeroswatch.step(zeroswatch.Watch(threshold_deg=0.5), r)
        assert status == zeroswatch.OK


# --- the Enable gate reads the zeros state (phase 2: the consumer switch) ----------------------------------------


class _Store:
    def __init__(self, doc: dict) -> None:
        self._doc = doc

    def read(self) -> dict:
        return self._doc


def _restored(doc: dict):
    """The machine's flags as the hub restores them at open, from a store document."""
    from types import SimpleNamespace

    from host.calrun import zerocheck

    m = SimpleNamespace(zeros_unverified=None, zeros_injected=None)
    zerocheck.restore_flags(m, lambda: _Store(doc))
    return m


def test_a_legacy_zeros_marker_with_no_state_refuses_enable_as_doubted():
    """The old marker (checked, safe, no state) read as safe and refused nothing. Only a board-written state is trusted: a marker with none is doubted."""
    m = _restored({"zeros": {"rev": 2011, "safe": True, "checked": True, "by": "camera"}})
    assert m.zeros_unverified is not None
    assert "board" in m.zeros_unverified


def test_a_board_written_trusted_state_lets_enable_through():
    m = _restored({"zeros": {"state": "trusted", "source": "vision", "rev": 2011}})
    assert m.zeros_unverified is None
