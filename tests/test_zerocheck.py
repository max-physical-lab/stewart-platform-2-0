"""The zeros check (host/calrun/zerocheck.py). The camera is the absolute authority for the crank angles, gated only by its own quality and by
where its model is accurate (#1690): a trusted still near home writes every leg's fraction from the camera and trusts the zeros by the same commit;
a still away from home writes whole turns only (the encoder keeps its fraction), proves the turns (move home is then allowed) and leaves the zeros
doubted, the fraction pending near home. No encoder agreement decides either write. Doubted zeros are checked; trusted zeros have nothing to check.
Without a camera still the zeros stay doubted and refused. A restart reads the state back. The fixtures are the 2026-12-04 REAL readings (the issue)."""

import threading
import time
from types import MethodType, SimpleNamespace
from typing import Any, cast

import numpy as np
import pytest

from host.cal import zerogate
from host.cal.calstore import CalStore
from host.cal.camnoise import SIGMA_STILL_DEG
from host.calrun import calwrites, rezero, zerocheck
from host.calrun.rezero import TURN
from host.link.calmodel import TURN as MODEL_TURN
from host.rtclient.machine import RtMachine
from host.rules import zeros
from space.scene import home_pose
from tests.calfixtures import check_vc, seed_cal
from tests.emufix import crude_session, wait_booted
from tests.livestub import live_stub
from tests.zerofix import rezero_once

# The 2026-12-04 REAL readings (camera minus read, deg per leg). Off home, a correct zero read leg 1 at 2.97°: the deadlock (issue #310).
OFF_HOME_CORRECT = [-0.12, 2.97, 1.7, -0.57, 0.22, 0.72]
# The wrong re-zero that passed at the same pose (rev 97), later found 3.46° off at home.
SAME_POSE_WRONG = [-0.115, -0.0008, 1.71, -0.58, 0.22, 0.73]
AT_HOME_WRONG = [-0.07, -3.46, 0.76, -0.56, 0.02, 0.95]
OK_NEAR_HOME = [0.05, -0.1, 0.0, 0.02, 0.0, -0.08]
READ_TOL_DEG = (
    zerocheck.TURN_DEG / 45
)  # deg: a leg reads the camera's crank within a forty-fifth of a turn after a write
OFF_HOME = home_pose() + np.array([0, 0, 35.0, 0, 0, 0])  # rho 0.875: a plate pose away from home
NEAR_HOME = home_pose() + np.array([0, 0, 10.0, 0, 0, 0])  # rho 0.25: a plate pose near home


def _carrier(s) -> None:
    """The rtcore machine carries the turns-proven state (host/rules/zeros.py TurnsProvenHolder); the emulated one given the same fields, turns_writes
    (no origin or set_calib in flight) included, and the rtcore machine's own end and proof (RtMachine.end_turns_proven, RtMachine.prove_turns), so these
    tests can read what the check does to the state. Production sets none of them on the emulator (it never takes the state)."""
    s.machine.admits_turns_proven = True
    s.machine.turns_proven = False
    s.machine.turns_epoch = 0
    s.machine.turns_writes = 0
    s.machine.end_turns_proven = MethodType(RtMachine.end_turns_proven, s.machine)
    s.machine.turns_lock = threading.Lock()
    s.machine.prove_turns = MethodType(RtMachine.prove_turns, s.machine)


def _still(s, e_deg, plate, later_deg=0.0):
    """A trusted still's row: its camera-minus-read `e_deg`, its plate pose, its calibrated crank read: the machine's own (the same pose as the
    re-zero) moved `later_deg` on leg 0 (a later pose)."""
    read = np.degrees(s.machine.status().q + s.calib.zero_error) + np.array([later_deg, 0, 0, 0, 0, 0])
    return {
        "at": time.time(),
        "e_deg": list(e_deg),
        "ok": True,
        "trusted": True,
        "plate": None if plate is None else list(plate),
        "read_deg": list(read),
    }


def _run(monkeypatch, s, row):
    monkeypatch.setattr(zerocheck, "trusted_still", lambda _vc, label: row)
    return zerocheck.run(check_vc(s))


def _reads(s) -> np.ndarray:
    """Each leg's calibrated crank read now (degrees): the machine's encoder angle plus the zero the calibration holds."""
    return np.degrees(np.asarray(s.machine.status().q, float) + s.calib.zero_error)


def _zeros(path) -> zeros.Zeros:
    """The zeros state the file holds, read as the machine reads it (host/rules/zeros.py)."""
    return zeros.Zeros.from_doc(CalStore(path).read())


def _dark(monkeypatch):
    def no_still(_vc, label):
        raise ValueError(f"{label}: no trusted still in 3 tries (the board is off the plate)")

    monkeypatch.setattr(zerocheck, "trusted_still", no_still)


def _live(s):
    return live_stub(session=s, stops=SimpleNamespace(commit=lambda _epoch, _lock, fn: fn()), admitted_epoch=lambda: 0)


def test_safety_bound_is_the_midpoint_between_a_correct_zero_and_the_smallest_whole_turn():
    assert (
        zerocheck.TURN_DEG == 360 / 16 == MODEL_TURN * 180 / np.pi
    )  # the gearbox's ratio (host/base/linkvocab.py), not a typed-in turn
    assert zerocheck.SAFE_DEG == zerocheck.TURN_DEG / 2 == 11.25
    assert zerocheck.MODEL_ERR_OFF_HOME_DEG == 4.4  # docs/geometric-identification.md §1: 2–4.4° off home
    assert (
        zerocheck.MODEL_ERR_OFF_HOME_DEG + 3 * SIGMA_STILL_DEG
        < zerocheck.SAFE_DEG
        < zerocheck.TURN_DEG - zerocheck.MODEL_ERR_OFF_HOME_DEG
    )
    assert max(map(abs, OFF_HOME_CORRECT)) < zerocheck.SAFE_DEG < zerocheck.TURN_DEG - max(map(abs, OFF_HOME_CORRECT))


def test_the_flags_of_a_doubted_and_a_trusted_zero():
    doubted = zeros.Zeros(zeros.DOUBTED, reason="test reason").to_doc()
    assert zerocheck.flags(doubted) == f"motion refused: zeros doubted (test reason): {zeros.REMEDIES[zeros.DOUBT][0]}"
    assert zerocheck.flags(zeros.Zeros(zeros.TRUSTED, source=zeros.VISION, rev=7).to_doc()) is None


def test_rezero_leaves_the_zeros_doubted_in_file_and_machine(tmp_path, monkeypatch):
    s, path = rezero_once(tmp_path, monkeypatch)
    try:
        doc = CalStore(path).read()
        z = _zeros(path)
        assert z.state == zeros.DOUBTED and 0 in z.legs and z.rev == doc["rev"]
        assert z.pose_deg is not None  # the truth pose the re-zero made
        assert s.machine.zeros_unverified == z.refusal()
        # a restart reads the same state back from the file
        m2 = SimpleNamespace(zeros_unverified=None, zeros_injected=None)
        zerocheck.restore_flags(m2, lambda: CalStore(path))
        assert m2.zeros_unverified == s.machine.zeros_unverified
    finally:
        s.close()


def test_gate_names_camd_when_it_is_not_running(tmp_path, monkeypatch):
    s, _ = rezero_once(tmp_path, monkeypatch)
    try:
        live = live_stub(session=s, vision=None)
        why = zerogate.gate(live)
        assert why and "camd is not running" in why
        s.machine.zeros_unverified = None
        assert zerogate.gate(live) is None  # a trusted zero is not refused
    finally:
        s.close()


def test_a_correct_zero_off_home_writes_whole_turns_only_and_proves_them(tmp_path, monkeypatch):
    """#310/#1690: a correct zero read off home. The still is safe (every leg far inside a half turn) but the camera's fraction there is the model's
    pose-dependent error, so the check writes whole turns only (each leg's fraction is the encoder's, unchanged), proves the turns in memory
    (WHOLE_TURNS: move home allowed, other motion refused) and leaves the zeros doubted in file and machine until a still near home."""
    s, path = rezero_once(tmp_path, monkeypatch)
    _carrier(s)
    try:
        fraction = s.calib.zero_error.copy()
        out = _run(monkeypatch, s, _still(s, OFF_HOME_CORRECT, OFF_HOME, later_deg=0.0))
        assert out["ok"] is True and "fraction is pending near home" in out["msg"]
        assert _zeros(path).state == zeros.DOUBTED and s.machine.zeros_unverified is not None
        assert np.allclose(s.calib.zero_error, fraction, atol=1e-9)  # (the encoder kept its fraction)
        assert zeros.trust_of(s.machine) is zeros.ZeroTrust.WHOLE_TURNS
        assert zerogate.gate(SimpleNamespace(session=s, vision=None), "move_home") is None
    finally:
        s.close()


def test_a_near_home_check_after_a_turns_only_check_completes_the_trust(tmp_path, monkeypatch):
    """#1690 autonomous completion: after a turns-only check away from home proved the turns, a still near home (the pose the machine held after
    moving home) writes the fraction and marks the zeros trusted, with no person in the loop."""
    s, path = rezero_once(tmp_path, monkeypatch)
    _carrier(s)
    try:
        out = _run(monkeypatch, s, _still(s, OFF_HOME_CORRECT, OFF_HOME, later_deg=0.0))
        assert out["ok"] is True and _zeros(path).state == zeros.DOUBTED
        assert zeros.trust_of(s.machine) is zeros.ZeroTrust.WHOLE_TURNS
        row = _still(s, AT_HOME_WRONG, NEAR_HOME, later_deg=0.0)
        out = _run(monkeypatch, s, row)
        assert out["ok"] is True and _zeros(path).state == zeros.TRUSTED and s.machine.zeros_unverified is None
        assert zeros.trust_of(s.machine) is zeros.ZeroTrust.HOME_VERIFIED
        assert (
            abs(_reads(s)[1] - (row["read_deg"][1] + AT_HOME_WRONG[1])) < READ_TOL_DEG
        )  # (the fraction is the camera's now)
    finally:
        s.close()


def test_a_check_while_held_on_is_refused_and_stops_nothing(tmp_path, monkeypatch):
    """#1690 review: no check stops or brakes a machine. Held `on` at rest near home, the check's write is refused (off or stopped, at write
    time), nothing is written, and the machine is left held exactly as it was — the operator stops it first."""
    s, path = rezero_once(tmp_path, monkeypatch)
    try:
        assert _run(monkeypatch, s, _still(s, OK_NEAR_HOME, NEAR_HOME, later_deg=0.0))["ok"]  # trusted at rest first
        zerocheck.owe(s, "legs slipped (test)")  # doubted again, as a slip doubts them
        for _ in range(100):  # (Enable waits for rest: the re-zero's settle may still be moving)
            try:
                s.drive_power("enable")
                break
            except Exception:  # (the platform is still moving: wait and Enable again)
                s.clock.sleep(0.1)
        for _ in range(100):  # (Enable lands on the runner: wait for the held state)
            if s.machine.status().state == "on":
                break
            s.clock.sleep(0.1)
        assert s.machine.status().state == "on"
        rev = CalStore(path).rev()
        out = _run(monkeypatch, s, _still(s, OK_NEAR_HOME, NEAR_HOME, later_deg=0.0))
        assert out["ok"] is False and "the machine is on" in out["msg"] and "nothing checked" in out["msg"]
        assert _zeros(path).state == zeros.DOUBTED and CalStore(path).rev() == rev  # (nothing written)
        assert s.machine.zeros_unverified is not None
        assert s.machine.status().state == "on"  # (not settled: still held, untouched)
    finally:
        s.close()


def test_calwrites_refuses_while_on_without_naming_camera_kinds(tmp_path, monkeypatch):
    """#1690 review: calwrites.zero_from_truth names its kind (`camera`, `keep_fraction`, required keywords, never both) and refuses while `on`
    with no settling ask left: held, it writes nothing and stops nothing."""
    import pytest
    from host.base.refused import Refused
    from host.cal.calstore import origin_of

    s, path = rezero_once(tmp_path, monkeypatch)
    try:
        assert _run(monkeypatch, s, _still(s, OK_NEAR_HOME, NEAR_HOME, later_deg=0.0))["ok"]
        zerocheck.owe(s, "legs slipped (test)")
        for _ in range(100):  # (Enable waits for rest: the re-zero's settle may still be moving)
            try:
                s.drive_power("enable")
                break
            except Exception:  # (the platform is still moving: wait and Enable again)
                s.clock.sleep(0.1)
        for _ in range(100):
            if s.machine.status().state == "on":
                break
            s.clock.sleep(0.1)
        assert s.machine.status().state == "on"
        truth = np.degrees(s.machine.status().q + s.calib.zero_error).tolist()
        rev = CalStore(path).rev()
        with pytest.raises(Refused, match="zero it off or stopped"):
            calwrites.zero_from_truth(
                s,
                list(range(6)),
                truth,
                s.calib.rev,
                10.0,
                origin_of("vision", verb="calrun.vision.apply"),
                camera=True,
                keep_fraction=False,
            )
        assert (
            s.machine.status().state == "on" and CalStore(path).rev() == rev
        )  # (refused: still held, nothing written)
        with pytest.raises(Refused, match="cannot keep the encoder's fraction"):
            calwrites.zero_from_truth(
                s,
                list(range(6)),
                truth,
                s.calib.rev,
                10.0,
                origin_of("vision", verb="calrun.vision.apply"),
                camera=True,
                keep_fraction=True,
            )
        assert s.machine.status().state == "on" and CalStore(path).rev() == rev
    finally:
        s.close()


def test_zero_from_truth_names_its_kind_or_it_is_not_called(tmp_path, monkeypatch):
    """The kind is required, not defaulted: omitting `camera`/`keep_fraction` does not write (TypeError before anything moves)."""
    import pytest

    s, path = rezero_once(tmp_path, monkeypatch)
    try:
        before = CalStore(path).read()
        truth = np.degrees(s.machine.status().q + s.calib.zero_error).tolist()
        with pytest.raises(TypeError):
            calwrites.zero_from_truth(s, list(range(6)), truth, s.calib.rev, 10.0)  # type: ignore[call-arg]  # the kind keywords are omitted on purpose: the unnamed call is the behaviour under test
        after = CalStore(path).read()
        assert after["rev"] == before["rev"] and after["turns"] == before["turns"], "an unnamed zero wrote"
        assert np.allclose(after["zero"], before["zero"]), "an unnamed zero wrote the fraction"
    finally:
        s.close()


def test_a_still_at_the_re_zeros_own_pose_is_written_and_trusted_too(tmp_path, monkeypatch):
    """The pose a still is taken at is not a gate: the camera is the truth wherever the plate stands, the re-zero's own pose included."""
    s, path = rezero_once(tmp_path, monkeypatch)
    try:
        out = _run(monkeypatch, s, _still(s, SAME_POSE_WRONG, NEAR_HOME, later_deg=0.0))
        assert out["ok"] is True and _zeros(path).state == zeros.TRUSTED
        assert s.machine.zeros_unverified is None
    finally:
        s.close()


def test_a_camera_still_3_46_off_at_home_is_written_and_trusted(tmp_path, monkeypatch):
    """The 12-04 at-home error (3.46° on leg 1) is within a half turn, so the camera's crank is written as the zero and trusted: no accuracy
    threshold holds it back."""
    s, path = rezero_once(tmp_path, monkeypatch)
    try:
        row = _still(s, AT_HOME_WRONG, NEAR_HOME, later_deg=0.0)
        out = _run(monkeypatch, s, row)
        assert out["ok"] is True and _zeros(path).state == zeros.TRUSTED and s.machine.zeros_unverified is None
        assert abs(_reads(s)[1] - (row["read_deg"][1] + AT_HOME_WRONG[1])) < READ_TOL_DEG
    finally:
        s.close()


def test_a_whole_turn_residual_is_written_from_the_camera_at_any_pose(tmp_path, monkeypatch):
    """(a) A whole-turn residual (the encoder 18.1° off the camera on leg 5) is not refused at any pose: near home the camera's crank is written
    with the fraction and trusted; away from home the camera's whole turn is written (the leg then reads the camera's turn within the model's
    off-home error, its fraction still the encoder's) and the zeros stay doubted (#1690)."""
    whole = [0.0, 0.0, 0.0, 0.0, 0.0, 22.5 - 4.4]
    s, path = rezero_once(tmp_path / "near", monkeypatch)
    try:
        row = _still(s, whole, NEAR_HOME, later_deg=0.0)
        out = _run(monkeypatch, s, row)
        assert out["ok"] is True and _zeros(path).state == zeros.TRUSTED
        assert s.machine.zeros_unverified is None
        assert abs(_reads(s)[5] - (row["read_deg"][5] + whole[5])) < READ_TOL_DEG
    finally:
        s.close()
    s, path = rezero_once(tmp_path / "off", monkeypatch)
    try:
        fraction, turns = s.calib.zero_error.copy(), s.calib.turns
        row = _still(s, whole, OFF_HOME, later_deg=0.0)
        out = _run(monkeypatch, s, row)
        assert out["ok"] is True and _zeros(path).state == zeros.DOUBTED and s.machine.zeros_unverified is not None
        assert np.allclose(s.calib.zero_error, fraction, atol=1e-9)  # (the fraction is the encoder's, away from home)
        assert s.calib.turns[5] == turns[5] + 1  # (the camera's whole turn is written: 18.1° rounds to the next turn)
        assert (
            abs((_reads(s)[5] - (row["read_deg"][5] + whole[5]) + 11.25) % 22.5 - 11.25) < 5.0
        )  # (within a turn of the camera)
    finally:
        s.close()


def test_a_camera_twenty_degrees_off_the_encoder_relabels_the_leg_and_trusts_it(tmp_path, monkeypatch):
    """(a) A camera check with an encoder 20° off: the leg reads the camera's crank after the write, and the zeros are trusted by the same commit."""
    s, path = rezero_once(tmp_path, monkeypatch)
    try:
        row = _still(s, [0.0, 0.0, 0.0, 0.0, 20.0, 0.0], NEAR_HOME)
        out = _run(monkeypatch, s, row)
        assert out["ok"] is True and _zeros(path).state == zeros.TRUSTED
        assert abs(_reads(s)[4] - (row["read_deg"][4] + 20.0)) < READ_TOL_DEG, (
            "the leg does not read the camera's crank after the write"
        )
    finally:
        s.close()


def test_the_camera_write_moves_the_sessions_rev_with_the_files(tmp_path, monkeypatch):
    """The camera write bumps the file's rev; the memory takes it, so the rev read from the file is the one zero.apply compares against."""
    s, path = rezero_once(tmp_path, monkeypatch)
    try:
        out = _run(monkeypatch, s, _still(s, OK_NEAR_HOME, NEAR_HOME, later_deg=0.0))
        assert out["ok"] and s.calib.rev == CalStore(path).read()["rev"] == s.machine.calib.rev
    finally:
        s.close()


def test_a_camera_still_from_a_later_pose_trusts_the_zeros(tmp_path, monkeypatch):
    s, path = rezero_once(tmp_path, monkeypatch)
    try:
        out = _run(monkeypatch, s, _still(s, OK_NEAR_HOME, NEAR_HOME, later_deg=0.0))
        assert out["ok"] and s.machine.zeros_unverified is None
        z = _zeros(path)
        assert z.state == zeros.TRUSTED and z.source == zeros.VISION and z.rev == CalStore(path).read()["rev"]
        assert zerocheck.pending(CalStore(path).read()) is None
    finally:
        s.close()


def test_motion_between_the_still_and_the_write_refuses_the_write(tmp_path, monkeypatch):
    """#1690 review (defence in depth): the still paired its reads at one pose; the drives now read another (leg 0 moved 5° since). The write
    is refused — a fraction (or a turn) measured at the still's pose is never written at another — and nothing is written."""
    s, path = rezero_once(tmp_path, monkeypatch)
    try:
        rev = CalStore(path).rev()
        out = _run(monkeypatch, s, _still(s, OK_NEAR_HOME, NEAR_HOME, later_deg=5.0))
        assert out["ok"] is False and "moved" in out["msg"] and "since the camera still" in out["msg"]
        assert _zeros(path).state == zeros.DOUBTED and CalStore(path).rev() == rev
        assert s.machine.zeros_unverified is not None
    finally:
        s.close()


def test_an_off_home_still_whose_turns_already_match_proves_without_writing(tmp_path, monkeypatch):
    """#1690 review (refused-path churn): away from home the camera picks the whole turns the file already holds, so the check proves them in
    memory only: no ORIGIN, no rev bump, the fraction still the encoder's, the zeros still doubted. Repeated asks do not churn the store."""
    s, path = rezero_once(tmp_path, monkeypatch)
    _carrier(s)
    try:
        rev = CalStore(path).rev()
        fraction = s.calib.zero_error.copy()
        out = _run(monkeypatch, s, _still(s, OFF_HOME_CORRECT, OFF_HOME, later_deg=0.0))
        assert out["ok"] is True and out.get("wrote") is False and out["rev"] == rev
        assert "nothing written" in out["msg"] and "fraction is pending near home" in out["msg"]
        assert CalStore(path).rev() == rev and _zeros(path).state == zeros.DOUBTED
        assert np.allclose(s.calib.zero_error, fraction, atol=1e-9)
        assert zeros.trust_of(s.machine) is zeros.ZeroTrust.WHOLE_TURNS
        out = _run(monkeypatch, s, _still(s, OFF_HOME_CORRECT, OFF_HOME, later_deg=0.0))
        assert out["ok"] is True and CalStore(path).rev() == rev  # (the refused-path re-ask writes nothing either)
    finally:
        s.close()


def test_an_off_home_still_while_held_on_proves_nothing(tmp_path, monkeypatch):
    """#1690 review: the prove-only path is no exception to the held rule. Held `on`, an off-home still whose turns already match proves
    nothing (no in-memory proof either), writes nothing, and leaves the machine held untouched."""
    from host.base.refused import Refused

    s, path = rezero_once(tmp_path, monkeypatch)
    _carrier(s)
    try:
        for _ in range(100):  # (Enable waits for rest: the re-zero's settle may still be moving)
            try:
                s.drive_power("enable")
                break
            except Refused:
                s.clock.sleep(0.1)
        for _ in range(100):
            if s.machine.status().state == "on":
                break
            s.clock.sleep(0.1)
        assert s.machine.status().state == "on"
        rev = CalStore(path).rev()
        out = _run(monkeypatch, s, _still(s, OFF_HOME_CORRECT, OFF_HOME, later_deg=0.0))
        assert out["ok"] is False and "nothing checked" in out["msg"] and "the machine is on" in out["msg"]
        assert CalStore(path).rev() == rev and zeros.trust_of(s.machine) is not zeros.ZeroTrust.WHOLE_TURNS
        assert s.machine.status().state == "on"
    finally:
        s.close()


def test_an_end_during_the_still_voids_the_proof_but_not_the_turns_write(tmp_path, monkeypatch):
    """#1690 review (epoch): the epoch is read before the still; an end during it (here the proof ends inside the still) voids the proof. The
    turns write still lands, but the machine does not take WHOLE_TURNS from a stale still."""
    s, path = rezero_once(tmp_path, monkeypatch)
    _carrier(s)
    try:
        turns = s.calib.turns
        row = _still(s, [0.0, 0.0, 0.0, 0.0, 0.0, 22.5 - 4.4], OFF_HOME, later_deg=0.0)

        def still_then_end(_vc, label):
            zeros.end_turns_proven(s.machine)  # (a slip/coverage end while the still is taken)
            return row

        monkeypatch.setattr(zerocheck, "trusted_still", still_then_end)
        out = zerocheck.run(check_vc(s))
        assert out["ok"] is True and "proof voided" in out["msg"]
        assert s.calib.turns[5] == turns[5] + 1  # (the camera's whole turn was written)
        assert zeros.trust_of(s.machine) is zeros.ZeroTrust.UNCONFIRMED  # (but nothing was proven from that still)
    finally:
        s.close()


def test_no_plate_pose_at_the_park_cranks_writes_turns_only(tmp_path, monkeypatch):
    """#1690: no judge plate (the handheld board model): the plate is the FK of the cranks the camera implies. At the park cranks that plate
    is away from home, so the fraction is not written (turns only, proven, zeros doubted) — the FK fallback does not sneak a trust in."""
    s, path = rezero_once(tmp_path, monkeypatch)
    _carrier(s)
    try:
        fraction = s.calib.zero_error.copy()
        out = _run(monkeypatch, s, _still(s, OFF_HOME_CORRECT, None, later_deg=0.0))
        assert out["ok"] is True and out["near"] is False  # (the FK plate: the rest pose, far from home)
        assert "fraction is pending near home" in out["msg"]
        assert np.allclose(s.calib.zero_error, fraction, atol=1e-9)
        assert _zeros(path).state == zeros.DOUBTED and s.machine.zeros_unverified is not None
        assert zeros.trust_of(s.machine) is zeros.ZeroTrust.WHOLE_TURNS
    finally:
        s.close()


def test_a_still_with_no_plate_pose_gets_its_plate_from_the_cranks_the_camera_implies():
    """#629/#1690: the handheld board model gives no plate pose, so the plate is the FK of the cranks the camera implies (read + e). At
    near-home cranks that plate is near home (a write there would fraction+trust, as the plate-carrying rows show); at the machine's own park
    cranks it is away from home and the write is turns-only (test_no_plate_pose_at_the_park_cranks_writes_turns_only). A write-level near-home
    FK case would need the machine standing at those cranks: its still reads must match the drives' (WRITE_MATCH), so it is not faked here."""
    from core.rig import rig_of
    from kin.crank import CrankIK

    row = {"read_deg": list(np.degrees(CrankIK(rig_of()).solve(NEAR_HOME))), "e_deg": [0.0] * 6}
    plate, why = zerocheck.plate_of(row, np.zeros(6))
    assert why is None and plate is not None and zerocheck.near_home(plate)


def test_the_check_reads_the_sessions_own_store_not_the_environment_default(tmp_path, monkeypatch):
    env_path = tmp_path / "env.json"
    monkeypatch.setenv("SP2_CALIBRATION", str(env_path))
    own = tmp_path / "sim" / "cal.json"
    own.parent.mkdir()
    s = crude_session()
    try:
        wait_booted(s)
        s.calib_path = own
        seed_cal(s.calib, own)
        q0 = s.machine.status().q.copy()
        rezero.rezero(
            s, q0 + np.array([1, 0, 0, 0, 0, 0]) * TURN, [0]
        )  # writes the session's file, not the environment's
        assert not env_path.exists()
        assert _zeros(own).state == zeros.DOUBTED
        assert _run(monkeypatch, s, _still(s, [0.0] * 6, NEAR_HOME, later_deg=0.0))["ok"] is True
        assert _zeros(own).state == zeros.TRUSTED and not env_path.exists()
    finally:
        s.close()


def test_a_slip_marked_while_the_checks_still_is_taken_is_not_overwritten(tmp_path, monkeypatch):
    """#374 review B1: zerocheck.run read the doubted state, then took its still (seconds); the guard marked the zeros unsafe meanwhile. The
    check's write is a compare-and-set: it writes nothing, and the next check reads the guard's reason and verifies from a clean read."""
    s, path = rezero_once(tmp_path, monkeypatch)
    try:
        row = _still(s, [0.0] * 6, NEAR_HOME, later_deg=0.0)
        why = "legs [2] slipped (test)"

        def still_while_it_slips(_vc, label):
            # the slip guard's own write, adopted into the session as it does (slipguard.py): the file moved since the check began
            zerocheck.adopt_rev(s, zerocheck.mark_unsafe(CalStore(path), [0.1, 0.0, 36.0, 0.2, -0.1, 0.0], why))
            return row

        monkeypatch.setattr(zerocheck, "trusted_still", still_while_it_slips)
        out = zerocheck.run(check_vc(s))
        z = _zeros(path)
        assert out["ok"] is False and "changed since this check" in out["msg"]
        assert z.state == zeros.DOUBTED and z.reason == why and s.machine.zeros_unverified is not None
        monkeypatch.setattr(
            zerocheck, "trusted_still", lambda _vc, label: row
        )  # (the leg fixed: the next check verifies, and clears the refusal)
        assert zerocheck.run(check_vc(s))["ok"] is True
        assert _zeros(path).state == zeros.TRUSTED and s.machine.zeros_unverified is None
    finally:
        s.close()


def test_a_stop_while_the_checks_still_is_taken_voids_its_write(tmp_path, monkeypatch):
    """The check's write is admitted under the Stop count its command was (visioncal.check_zeros): a Stop during the still writes nothing."""
    s, path = rezero_once(tmp_path, monkeypatch)
    try:
        row = _still(s, [0.0] * 6, NEAR_HOME, later_deg=0.0)
        vc = check_vc(s)

        def still_then_stop(_vc, label):
            vc.live.stops.epoch += 1  # a Stop admitted while the still is taken
            return row

        monkeypatch.setattr(zerocheck, "trusted_still", still_then_stop)
        rev = CalStore(path).rev()
        out = zerocheck.run(vc)
        assert out["ok"] is False and "Stop" in out["msg"]
        assert _zeros(path).state == zeros.DOUBTED and CalStore(path).rev() == rev
        assert s.machine.zeros_unverified is not None
    finally:
        s.close()


def test_a_slip_flag_set_while_the_checks_still_is_taken_is_overwritten_by_its_camera_write(tmp_path, monkeypatch):
    """The slip guard is an alarm only. The machine's in-memory flag set during the still is no veto; the camera write, trusted, clears it."""
    s, path = rezero_once(tmp_path, monkeypatch)
    try:
        row = _still(s, [0.0] * 6, NEAR_HOME, later_deg=0.0)

        def still_while_it_slips(_vc, label):
            s.machine.zeros_unverified = "legs [2] slipped (test)"
            return row

        monkeypatch.setattr(zerocheck, "trusted_still", still_while_it_slips)
        out = zerocheck.run(check_vc(s))
        assert out["ok"] is True and _zeros(path).state == zeros.TRUSTED and s.machine.zeros_unverified is None
    finally:
        s.close()


def test_a_restore_that_changes_the_zeros_owes_every_leg_whatever_marker_it_brings_back(tmp_path, monkeypatch):
    """#628: `cal restore` wrote an old file's `safe` marker back with it, so a later re-zero of two legs owed only those two and the other
    four (a whole turn off) passed Enable. A restore whose zeros differ from the file it replaces owes all six legs, doubted."""
    s, path = rezero_once(tmp_path, monkeypatch)
    try:
        store = CalStore(path)
        marker_rev = store.rev()
        live = _live(s)
        calwrites.restore(
            live, {"rev": 1, "expect_rev": marker_rev}
        )  # the seed: no marker, other zeros than the re-zero's
        z = _zeros(path)
        assert (
            z.state == zeros.DOUBTED and z.reason == zerocheck.RESTORED_UNREAD and z.legs == () and z.rev == store.rev()
        )
        assert zerocheck.owed(store.read()["zeros"], [1, 4]) == [
            0,
            1,
            2,
            3,
            4,
            5,
        ]  # (a later re-zero of two legs still owes all)
        assert s.machine.zeros_unverified
        wait_booted(s)  # (a new CONFIG reboots the emulated G474)
        calwrites.restore(
            live, {"rev": marker_rev, "expect_rev": store.rev()}
        )  # the re-zero's own file again: its zeros differ from the seed's
        assert s.machine.zeros_unverified == zerocheck.flags(store.read()["zeros"])
        assert _zeros(path).state == zeros.DOUBTED
    finally:
        s.close()


def test_a_restore_that_changes_nothing_takes_the_flags_from_the_restored_file(tmp_path, monkeypatch):
    """#586: the hub kept the flags of the state it replaced, so Enable stayed refused on a verified rev. Same zeros: the file's state stands, and
    the machine's refusal follows it."""
    s, path = rezero_once(tmp_path, monkeypatch)
    try:
        assert _run(monkeypatch, s, _still(s, OK_NEAR_HOME, NEAR_HOME, later_deg=0.0))["ok"]  # trusted in the file
        store = CalStore(path)
        s.machine.zeros_unverified = "zeros rev 2 unverified: stale"  # (what a restart left in memory)
        calwrites.restore(_live(s), {"rev": store.rev(), "expect_rev": store.rev()})
        assert _zeros(path).state == zeros.TRUSTED
        assert s.machine.zeros_unverified is None and s.machine.zeros_unverified == zerocheck.flags(
            store.read()["zeros"]
        )
    finally:
        s.close()


def test_without_a_still_the_zeros_stay_doubted_and_refused_and_the_check_never_clears_them(tmp_path, monkeypatch):
    """#586: the check with no still answered not-ok and never cleared the machine's refusal. Only a camera still trusts a zero."""
    s, path = rezero_once(tmp_path, monkeypatch)
    try:
        s.machine.zeros_unverified = "zeros rev 2 unverified: stale"  # (what a restore or a restart left in memory)
        _dark(monkeypatch)
        out = zerocheck.run(check_vc(s))
        assert out["ok"] is False and "no camera still" in out["msg"]
        assert s.machine.zeros_unverified == "zeros rev 2 unverified: stale"
        assert _zeros(path).state == zeros.DOUBTED
    finally:
        s.close()


def test_a_slip_refusal_is_not_cleared_by_a_check_with_no_still(tmp_path, monkeypatch):
    s, path = rezero_once(tmp_path, monkeypatch)
    try:
        s.machine.zeros_unverified = "legs [2] slipped"
        _dark(monkeypatch)
        out = zerocheck.run(check_vc(s))
        assert out["ok"] is False and s.machine.zeros_unverified == "legs [2] slipped"
        assert _zeros(path).state == zeros.DOUBTED
    finally:
        s.close()


def test_a_write_that_leaves_the_reads_keeps_their_verdict(tmp_path, monkeypatch):
    """#699: a restore of the same zeros and whole turns, and a re-zero to the angles the legs already read, leave the verdict: it was read against
    these reads. A restore of other whole turns relabels the running legs (ORIGIN), so it owes every leg again."""
    verdict = {"state": "trusted", "source": "vision", "rev": 3}
    doc = {"rev": 5, "turns": [-1] * 6, "zero": [0.1] * 6, "zeros": dict(verdict)}
    zerocheck.after_restore({"turns": [-1] * 6, "zero": [0.1] * 6, "zeros": dict(verdict)}, doc)
    assert doc["zeros"] == verdict
    zerocheck.after_restore({"turns": [1, -1, -1, -1, -1, -1], "zero": [0.1] * 6}, doc)
    assert (
        doc["zeros"]["state"] == zeros.DOUBTED
        and doc["zeros"]["reason"] == zerocheck.RESTORED_UNREAD
        and doc["zeros"]["legs"] == []
    )
    other = {
        "rev": 5,
        "turns": [-1] * 6,
        "zero": [0.1] * 6,
        "zeros": dict(verdict),
    }  # (the same whole turns, other zeros: #743)
    zerocheck.after_restore({"turns": [-1] * 6, "zero": [0.1, 0.1, 0.1, 0.1, 0.1, 0.4]}, other)
    assert other["zeros"]["state"] == zeros.DOUBTED and other["zeros"]["reason"] == zerocheck.RESTORED_UNREAD
    s, path = rezero_once(tmp_path, monkeypatch)
    try:
        assert _run(monkeypatch, s, _still(s, OK_NEAR_HOME, NEAR_HOME, later_deg=0.0))["ok"]
        before = CalStore(path).read()["zeros"]
        assert before["state"] == zeros.TRUSTED
        rezero.rezero(s, s.machine.status().q + s.calib.zero_error, [0, 4])
        assert CalStore(path).read()["zeros"] == before
    finally:
        s.close()


def test_1559_a_whole_turn_doubt_at_the_rest_pose_is_lifted_by_a_camera_still_with_no_board(tmp_path, monkeypatch):
    """#1559 (a)/#1690: a whole-turn doubt (a slip) at the unpowered rest pose, which is never near home. A camera still there writes the whole
    turns from the camera whatever the residuals (a leg at a half turn is the camera's turn, not a refusal) and proves them, so move home is
    allowed; the zeros stay doubted (the fraction pending) until a still near home trusts them."""
    s, path = rezero_once(tmp_path, monkeypatch)
    _carrier(s)
    try:
        zerocheck.owe(s, "legs slipped: a whole turn is in doubt")
        assert _zeros(path).state == zeros.DOUBTED
        assert zerogate.gate(SimpleNamespace(session=s, vision=None)) is not None
        whole = [-7.2, 0.5, 1.0, -2.0, zerocheck.SAFE_DEG, -6.0]  # one leg at SAFE_DEG: the camera's turn is the truth
        out = _run(monkeypatch, s, _still(s, whole, OFF_HOME))
        assert out["ok"] is True and _zeros(path).state == zeros.DOUBTED
        assert s.machine.zeros_unverified is not None
        assert zeros.trust_of(s.machine) is zeros.ZeroTrust.WHOLE_TURNS
        assert zerogate.gate(SimpleNamespace(session=s, vision=None), "move_home") is None
        out = _run(
            monkeypatch, s, _still(s, [0.0] * 6, NEAR_HOME, later_deg=0.0)
        )  # (home again: the fraction, trusted)
        assert out["ok"] is True and _zeros(path).state == zeros.TRUSTED
        assert s.machine.zeros_unverified is None
        assert zerogate.gate(SimpleNamespace(session=s, vision=None)) is None
    finally:
        s.close()


def test_a_camera_still_clears_a_tilt_doubt_without_an_imu_read(tmp_path, monkeypatch):
    """A camera still clears the doubt a tilt alarm set, with no IMU read: the zeros are trusted by the camera's commit."""
    s, path = rezero_once(tmp_path, monkeypatch)
    try:
        zerocheck.owe(s, "tilt alarm")
        before = s.calib.rev
        assert before is not None
        assert zeros.trust_of(s.machine) is zeros.ZeroTrust.UNCONFIRMED
        out = _run(monkeypatch, s, _still(s, [0.0] * 6, NEAR_HOME))
        # begin, then commit: the two writes of a clean re-zero (test_rezero)
        assert out["ok"] and out["rev"] == before + 2
        assert _zeros(path).source == zeros.VISION
        assert zeros.trust_of(s.machine) is zeros.ZeroTrust.HOME_VERIFIED
    finally:
        s.close()


def test_a_check_that_wakes_behind_a_recovery_move_ends_no_proof_and_takes_no_still(tmp_path, monkeypatch):
    """#1690 round 3 (wake-window race): the check was queued while the machine was off; by the time the vision thread wakes it, a recovery
    move_home (admitted under the whole-turns proof) is installed and the machine is on. Ending the proof at the check's start would void the
    move's epoch and the watchdog would hold the machine mid-move. The check refuses before ending anything: no still, no write, the proof and
    its epoch untouched — first with the recovery mode installed while still off, then held on."""
    s, path = rezero_once(tmp_path, monkeypatch)
    _carrier(s)
    try:
        # (prove the turns: WHOLE_TURNS, the state a recovery move_home is admitted under)
        out = _run(monkeypatch, s, _still(s, OFF_HOME_CORRECT, OFF_HOME, later_deg=0.0))
        assert out["ok"] is True and zeros.trust_of(s.machine) is zeros.ZeroTrust.WHOLE_TURNS
        epoch = zeros.turns_epoch(s.machine)
        rev = CalStore(path).rev()
        calls: list = []
        row = _still(s, OFF_HOME_CORRECT, OFF_HOME, later_deg=0.0)

        def recording_still(_vc, label):
            calls.append(label)
            return row

        monkeypatch.setattr(zerocheck, "trusted_still", recording_still)
        # (the wake window: a recovery Go is installed, bound to the proof epoch, the machine not yet read as on)
        host = cast(Any, s.host)  # (the stub mode is no Host mode type: the install is the behaviour under test)
        installed = host.mode
        host.mode = SimpleNamespace(recovery_epoch=epoch, frame=None, label="move", pose=lambda t, h: home_pose())
        try:
            out = zerocheck.run(check_vc(s))
        finally:
            host.mode = installed
        assert out["ok"] is False and "nothing checked" in out["msg"] and "proof is untouched" in out["msg"]
        assert calls == [] and _proof_intact(s, epoch) and CalStore(path).rev() == rev
        # (and held on, the plain form of the same race)
        for _ in range(100):  # (Enable waits for rest: the re-zero's settle may still be moving)
            try:
                s.drive_power("enable")
                break
            except Exception:  # (the platform is still moving: wait and Enable again)
                s.clock.sleep(0.1)
        for _ in range(100):
            if s.machine.status().state == "on":
                break
            s.clock.sleep(0.1)
        assert s.machine.status().state == "on"
        out = zerocheck.run(check_vc(s))
        assert out["ok"] is False and "nothing checked" in out["msg"]
        assert calls == [] and _proof_intact(s, epoch) and CalStore(path).rev() == rev
        assert s.machine.status().state == "on"  # (not stopped, not braked: the move keeps its machine)
    finally:
        s.close()


def _proof_intact(s, epoch) -> bool:
    return bool(s.machine.turns_proven) and zeros.turns_epoch(s.machine) == epoch


@pytest.mark.parametrize("later_deg, written", [(0.24, True), (0.26, False)])
def test_the_write_match_bound_is_a_quarter_degree_on_both_sides(tmp_path, monkeypatch, later_deg, written):
    """#1690 round 3: WRITE_MATCH_DEG itself is pinned, not only its distant points. The drives read leg 0 `later_deg` from the still's
    paired read: just inside 0.25° the fraction is written (and trusted near home); just outside the write refuses and nothing is written.
    (Mutating the constant to 2.0 made the outside case pass before this test existed.)"""
    s, path = rezero_once(tmp_path, monkeypatch)
    try:
        rev = CalStore(path).rev()
        out = _run(monkeypatch, s, _still(s, OK_NEAR_HOME, NEAR_HOME, later_deg=later_deg))
        if written:
            assert out["ok"] is True and _zeros(path).state == zeros.TRUSTED
        else:
            assert out["ok"] is False and "moved" in out["msg"] and "since the camera still" in out["msg"]
            assert _zeros(path).state == zeros.DOUBTED and CalStore(path).rev() == rev
            assert s.machine.zeros_unverified is not None
    finally:
        s.close()


def test_an_end_during_the_write_voids_the_proof_but_not_the_turns_write(tmp_path, monkeypatch):
    """#1690 round 3 (write-path epoch): the proof is taken against the epoch captured before the write (rezero compares it at its round,
    and publishes the epoch its own ends left). An end during the write's staging — after the still, before ORIGIN — voids the proof: the
    turns are still written, but the machine does not take WHOLE_TURNS from a check an external end crossed. (Proving with a fresh epoch
    read after the write forgave exactly this end.)"""
    s, path = rezero_once(tmp_path, monkeypatch)
    _carrier(s)
    try:
        turns = s.calib.turns
        row = _still(s, [0.0, 0.0, 0.0, 0.0, 0.0, 22.5 - 4.4], OFF_HOME, later_deg=0.0)
        real_still = rezero.still

        def still_then_end(session, seconds=0.3):
            zeros.end_turns_proven(s.machine)  # (an external end while the write stages, after the camera still)
            return real_still(session, seconds)

        monkeypatch.setattr(rezero, "still", still_then_end)
        out = _run(monkeypatch, s, row)
        assert out["ok"] is True and "proof voided" in out["msg"] and "unproven" in out["msg"]
        assert s.calib.turns[5] == turns[5] + 1  # (the camera's whole turn was written)
        assert zeros.trust_of(s.machine) is zeros.ZeroTrust.UNCONFIRMED  # (but nothing was proven across the end)
    finally:
        s.close()


def test_a_still_older_than_the_write_latency_budget_writes_nothing(tmp_path, monkeypatch):
    """#1690 round 3: WRITE_MATCH_DEG assumes a still-to-write latency budget — (0.25 − 0.05)° at the held creep of 0.026°/s is ≈7.7 s
    (rezero.STILL_WRITE_MAX_S). A still older than the budget refuses the write (its reads may have crept past the match unseen); the same
    still inside the budget writes. Age is measured from the still row's own time, never silently passed."""
    s, path = rezero_once(tmp_path, monkeypatch)
    try:
        rev = CalStore(path).rev()
        stale = _still(s, OK_NEAR_HOME, NEAR_HOME, later_deg=0.0)
        stale["at"] = time.time() - (rezero.STILL_WRITE_MAX_S + 5.0)
        out = _run(monkeypatch, s, stale)
        assert out["ok"] is False and "old" in out["msg"] and "measure again" in out["msg"]
        assert _zeros(path).state == zeros.DOUBTED and CalStore(path).rev() == rev
        fresh = _still(s, OK_NEAR_HOME, NEAR_HOME, later_deg=0.0)
        fresh["at"] = time.time() - (rezero.STILL_WRITE_MAX_S - 2.0)
        out = _run(monkeypatch, s, fresh)
        assert out["ok"] is True and _zeros(path).state == zeros.TRUSTED
    finally:
        s.close()
