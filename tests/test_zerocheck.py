"""The zeros check, two jobs (host/calrun/zerocheck.py). Safety: every leg within a half crank turn of the camera; a whole turn refuses at any pose.
Accuracy: a still near home, from a pose other than the re-zero's own, verifies the zero to threshold(). The zeros are trusted by such a still or
doubted (refused) otherwise: there is no third state. A restart reads the state back. The fixtures are the 2026-12-04 REAL readings (the issue)."""

import threading
from types import MethodType, SimpleNamespace

import numpy as np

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
OK_NEAR_HOME = [
    0.05,
    -0.1,
    0.0,
    0.02,
    0.0,
    -0.08,
]  # a correct zero, within noise: verifies from a near-home, later pose
OFF_HOME = home_pose() + np.array([0, 0, 35.0, 0, 0, 0])  # rho 0.875: outside the near-home window (0.75)
NEAR_HOME = home_pose() + np.array([0, 0, 10.0, 0, 0, 0])  # rho 0.25: inside it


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
    zero = 0.0 if s.host.cal is None else s.host.cal
    read = np.degrees(s.machine.status().q + zero) + np.array([later_deg, 0, 0, 0, 0, 0])
    return {
        "e_deg": list(e_deg),
        "ok": True,
        "trusted": True,
        "plate": None if plate is None else list(plate),
        "read_deg": list(read),
    }


def _run(monkeypatch, s, row):
    monkeypatch.setattr(zerocheck, "trusted_still", lambda _vc, label: row)
    return zerocheck.run(check_vc(s))


def _zeros(path) -> zeros.Zeros:
    """The zeros state the file holds, read as the machine reads it (host/rules/zeros.py)."""
    return zeros.Zeros.from_doc(CalStore(path).read())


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


def test_accuracy_threshold_is_the_pose_zero_residual_plus_three_noise_sd_and_clears_the_incident_by_a_wide_margin():
    t = zerocheck.threshold()
    assert t == 2.5  # 2.0 (the residual at pose 0, §9) + 3 × 0.16 (one still's noise), rounded up to 0.1°
    assert zerocheck.MODEL_RESIDUAL_DEG + 3 * 0.16 <= t < zerocheck.MODEL_RESIDUAL_DEG + 3 * 0.16 + 0.1
    assert 3.46 > t  # the 12-04 at-home error the same-pose check let through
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


def test_a_correct_zero_off_home_is_safe_but_stays_doubted_and_refused_until_a_still_near_home_verifies_it(
    tmp_path, monkeypatch
):
    """#310: a correct zero read off home was safe but unverified, and the old gate let Enable through. Now the zeros are doubted until a camera
    still near home verifies them; the remedy is the board calibration, which needs no pose (so there is no deadlock)."""
    s, path = rezero_once(tmp_path, monkeypatch)
    _carrier(s)
    try:
        out = _run(monkeypatch, s, _still(s, OFF_HOME_CORRECT, OFF_HOME, later_deg=5.0))
        assert out["ok"] is False and out["accurate"] is False and "not near home" in out["msg"]
        assert _zeros(path).state == zeros.DOUBTED
        assert s.machine.zeros_unverified is not None  # the zeros stay doubted: the remedy is the board calibration
        # A coarse proof authorizes only the recovery Home path.
        assert s.machine.turns_proven is True
        assert zerogate.gate(SimpleNamespace(session=s, vision=None), action="move_home") is None
        s.machine.turns_proven = False  # the state ended: the doubt refuses again
        assert zerogate.gate(SimpleNamespace(session=s, vision=None)) is not None
    finally:
        s.close()


def test_self_agreeing_case_a_still_at_the_re_zeros_own_pose_never_verifies_accuracy(tmp_path, monkeypatch):
    s, path = rezero_once(tmp_path, monkeypatch)
    try:
        s.host.cal = np.radians([-3.42, 10.83, 6.68, -8.98, 5.32, 3.08])  # #1209, including legs not re-zeroed
        # the same pose, near home, reading the rev 97 residuals: within the threshold, but the pose is the truth source's own
        out = _run(monkeypatch, s, _still(s, SAME_POSE_WRONG, NEAR_HOME, later_deg=0.0))
        assert out["ok"] is False and out["accurate"] is False and "re-zero's own pose" in out["msg"]
        assert _zeros(path).state == zeros.DOUBTED
        assert s.machine.zeros_unverified is not None
    finally:
        s.close()


def test_a_later_near_home_still_that_reads_3_46_off_keeps_the_zero_doubted(tmp_path, monkeypatch):
    s, path = rezero_once(tmp_path, monkeypatch)
    try:
        out = _run(monkeypatch, s, _still(s, AT_HOME_WRONG, NEAR_HOME, later_deg=5.0))
        assert (
            out["ok"] is False and out["accurate"] is False and "3.46°" in out["msg"]
        )  # within a half turn (safe), past the threshold
        assert _zeros(path).state == zeros.DOUBTED and s.machine.zeros_unverified is not None
    finally:
        s.close()


def test_a_whole_turn_error_is_refused_at_any_pose(tmp_path, monkeypatch):
    whole = [0.0, 0.0, 0.0, 0.0, 0.0, -(22.5 - 4.4)]  # a wrong whole turn reads 22.5° − the model's 4.4° at the least
    for k, plate in enumerate((NEAR_HOME, OFF_HOME)):
        s, path = rezero_once(tmp_path / str(k), monkeypatch)
        _carrier(s)
        try:
            s.machine.turns_proven = True  # a state proven before the check: a refused still ends it
            out = _run(monkeypatch, s, _still(s, whole, plate, later_deg=5.0))
            assert not out["ok"] and out["legs"] == [5]
            assert s.machine.zeros_unverified is not None and _zeros(path).state == zeros.DOUBTED
            assert s.machine.turns_proven is False  # (host/calrun/zerocheck.py: this still decides the state)
        finally:
            s.close()


def test_the_verifying_write_moves_the_sessions_rev_with_the_files(tmp_path, monkeypatch):
    """The verifying write bumps the file's rev; the memory takes it, so the rev read from the file is the one zero.apply compares against."""
    s, path = rezero_once(tmp_path, monkeypatch)
    try:
        out = _run(monkeypatch, s, _still(s, OK_NEAR_HOME, NEAR_HOME, later_deg=5.0))
        assert out["ok"] and s.calib.rev == CalStore(path).read()["rev"] == s.machine.calib.rev
    finally:
        s.close()


def test_a_near_home_still_from_a_later_pose_verifies_the_zero(tmp_path, monkeypatch):
    s, path = rezero_once(tmp_path, monkeypatch)
    try:
        out = _run(monkeypatch, s, _still(s, OK_NEAR_HOME, NEAR_HOME, later_deg=5.0))
        assert out["ok"] and out["accurate"] is True
        assert s.machine.zeros_unverified is None
        z = _zeros(path)
        assert z.state == zeros.TRUSTED and z.source == zeros.VISION and z.rev == CalStore(path).read()["rev"]
        assert zerocheck.pending(CalStore(path).read()) is None
    finally:
        s.close()


def test_a_leg_past_the_accuracy_threshold_near_home_keeps_the_zero_doubted_and_refused(tmp_path, monkeypatch):
    s, path = rezero_once(tmp_path, monkeypatch)
    try:
        out = _run(
            monkeypatch, s, _still(s, [0.05, zerocheck.threshold() + 0.1, 0.0, 0.0, 0.0, 0.0], NEAR_HOME, later_deg=5.0)
        )
        assert out["ok"] is False and out["accurate"] is False and f"threshold {zerocheck.threshold():g}°" in out["msg"]
        assert _zeros(path).state == zeros.DOUBTED and s.machine.zeros_unverified is not None
    finally:
        s.close()


def test_a_still_with_no_plate_pose_is_placed_by_the_cranks_the_camera_implies(tmp_path, monkeypatch):
    """#629: the handheld board model gives no plate pose, so `near_home` was false for every still and the accuracy flag could never clear (the
    message said the still was not near home while the plate stood at home). The pose is the FK of read + e: near home, it verifies."""
    s, path = rezero_once(tmp_path, monkeypatch)
    try:
        from core.rig import rig_of
        from kin.crank import CrankIK

        row = _still(s, [0.0] * 6, None)
        row["read_deg"] = list(
            np.degrees(CrankIK(rig_of()).solve(NEAR_HOME))
        )  # (the cranks the plate near home reads: the machine's own are a turn off on leg 0)
        out = _run(monkeypatch, s, row)
        assert out["ok"] and out["accurate"] is True and "verified against the camera" in out["msg"], out
        assert _zeros(path).state == zeros.TRUSTED
    finally:
        s.close()


def test_a_still_off_home_with_no_plate_pose_says_so_and_cranks_that_reach_no_pose_say_that(tmp_path, monkeypatch):
    s, path = rezero_once(tmp_path, monkeypatch)
    try:
        row = _still(s, [0.0] * 6, None, later_deg=5.0)
        far = {
            **row,
            "read_deg": [x + (90.0 if i % 2 == 0 else -90.0) for i, x in enumerate(row["read_deg"])],
        }  # (cranks no plate fits)
        out = _run(monkeypatch, s, far)
        assert out["accurate"] is False and ("not near home" in out["msg"] or "reach no plate pose" in out["msg"]), out
        assert _zeros(path).state == zeros.DOUBTED
    finally:
        s.close()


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
        assert _run(monkeypatch, s, _still(s, [0.0] * 6, NEAR_HOME, later_deg=5.0))["ok"] is True
        assert _zeros(own).state == zeros.TRUSTED and not env_path.exists()
    finally:
        s.close()


def test_a_slip_marked_while_the_checks_still_is_taken_is_not_overwritten(tmp_path, monkeypatch):
    """#374 review B1: zerocheck.run read the doubted state, then took its still (seconds); the guard marked the zeros unsafe meanwhile. The
    check's write is a compare-and-set: it writes nothing, and the next check reads the guard's reason and verifies from a clean read."""
    s, path = rezero_once(tmp_path, monkeypatch)
    try:
        row = _still(s, [0.0] * 6, NEAR_HOME, later_deg=5.0)
        why = "legs [2] slipped (test)"

        def still_while_it_slips(
            _vc, label
        ):  # (the file only: the compare-and-set's case; the machine's flag is the next test's)
            zerocheck.mark_unsafe(CalStore(path), [0.1, 0.0, 36.0, 0.2, -0.1, 0.0], why)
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


def test_a_slip_refused_in_memory_while_the_checks_still_is_taken_stands(tmp_path, monkeypatch):
    """#374 review r2 B1: the guard sets the machine's refusal first and writes the file after; a check whose still spans that moment writes
    nothing and leaves the refusal (it clears only the refusal it saw before its still)."""
    s, path = rezero_once(tmp_path, monkeypatch)
    try:
        before = CalStore(path).read()["zeros"]
        row = _still(s, [0.0] * 6, NEAR_HOME, later_deg=5.0)

        def still_while_it_slips(_vc, label):
            s.machine.zeros_unverified = "legs [2] slipped (test)"
            return row

        monkeypatch.setattr(zerocheck, "trusted_still", still_while_it_slips)
        out = zerocheck.run(check_vc(s))
        assert out["ok"] is False and "refused while this check ran" in out["msg"]
        assert s.machine.zeros_unverified == "legs [2] slipped (test)" and CalStore(path).read()["zeros"] == before
    finally:
        s.close()


def _live(s):
    return live_stub(session=s, stops=SimpleNamespace(commit=lambda _epoch, _lock, fn: fn()), admitted_epoch=lambda: 0)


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
        assert _run(monkeypatch, s, _still(s, OK_NEAR_HOME, NEAR_HOME, later_deg=5.0))["ok"]  # trusted in the file
        store = CalStore(path)
        s.machine.zeros_unverified = "zeros rev 2 unverified: stale"  # (what a restart left in memory)
        calwrites.restore(_live(s), {"rev": store.rev(), "expect_rev": store.rev()})
        assert _zeros(path).state == zeros.TRUSTED
        assert s.machine.zeros_unverified is None and s.machine.zeros_unverified == zerocheck.flags(
            store.read()["zeros"]
        )
    finally:
        s.close()


def _dark(monkeypatch):
    def no_still(_vc, label):
        raise ValueError(f"{label}: no trusted still in 3 tries (the board is off the plate)")

    monkeypatch.setattr(zerocheck, "trusted_still", no_still)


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
        assert _run(monkeypatch, s, _still(s, OK_NEAR_HOME, NEAR_HOME, later_deg=5.0))["ok"]
        before = CalStore(path).read()["zeros"]
        assert before["state"] == zeros.TRUSTED
        rezero.rezero(s, s.machine.status().q + s.calib.zero_error, [0, 4])
        assert CalStore(path).read()["zeros"] == before
    finally:
        s.close()


def test_1559_a_whole_turn_doubt_at_the_rest_pose_is_lifted_by_sticker_stills_with_no_board(tmp_path, monkeypatch):
    """#1559 (a): a whole-turn doubt (a slip) at the unpowered rest pose, which is never near home. A still there with every leg under SAFE_DEG
    proves the whole turns (the turns-proven state), so Enable is reachable with no board. One leg at SAFE_DEG or more keeps the doubt."""
    s, path = rezero_once(tmp_path, monkeypatch)
    _carrier(s)
    try:
        zerocheck.owe(s, "legs slipped: a whole turn is in doubt")
        assert _zeros(path).state == zeros.DOUBTED
        assert zerogate.gate(SimpleNamespace(session=s, vision=None)) is not None
        ok_legs = [-7.2, 0.5, 1.0, -2.0, 3.0, -6.0]  # the worst leg -7.2 deg: every leg under SAFE_DEG
        out = _run(monkeypatch, s, _still(s, ok_legs, OFF_HOME))
        assert out["ok"] is False and out["accurate"] is False and "not near home" in out["msg"]
        assert s.machine.turns_proven is True
        assert zerogate.gate(SimpleNamespace(session=s, vision=None), action="move_home") is None
        s.machine.turns_proven = False
        whole = [-7.2, 0.5, 1.0, -2.0, zerocheck.SAFE_DEG, -6.0]  # one leg at SAFE_DEG: a whole turn is in doubt
        out = _run(monkeypatch, s, _still(s, whole, OFF_HOME))
        assert out["ok"] is False and out["legs"] == [4]
        assert s.machine.turns_proven is False
        assert zerogate.gate(SimpleNamespace(session=s, vision=None)) is not None
    finally:
        s.close()


def test_home_camera_proof_clears_doubt_without_an_imu_read(tmp_path, monkeypatch):
    """A successful Home calibration commits camera trust even when no IMU can be queried."""
    from host.calrun import zerostate

    s, path = rezero_once(tmp_path, monkeypatch)
    try:
        zerocheck.owe(s, "tilt alarm")
        before = s.calib.rev
        assert before is not None
        assert zeros.trust_of(s.machine) is zeros.ZeroTrust.UNCONFIRMED
        out = zerostate.trust_by_vision(check_vc(s))
        assert out["ok"] and out["rev"] == before + 1
        assert _zeros(path).source == zeros.VISION
        assert zeros.trust_of(s.machine) is zeros.ZeroTrust.HOME_VERIFIED
    finally:
        s.close()
