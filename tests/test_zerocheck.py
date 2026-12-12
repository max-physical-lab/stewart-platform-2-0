"""The zeros check, two jobs (host/calrun/zerocheck.py). Safety: every leg within a half crank turn of the camera refuses nothing that a
correct zero needs; a whole turn refuses at any pose. Accuracy: a still near home, from a pose other than the re-zero's own, verifies the zero
to threshold(); the re-zero's own pose never does. A restart reads the state back. The fixtures are the 2026-12-04 REAL readings (the issue)."""

from types import SimpleNamespace

import numpy as np

from host.calrun import calwrites, rezero, zerocheck
from host.calrun.rezero import TURN
from host.cal import zerogate
from host.cal.calstore import CalStore
from host.cal.camnoise import SIGMA_STILL_DEG
from host.link.calmodel import TURN as MODEL_TURN
from space.scene import home_pose
from tests.calfixtures import check_vc, seed_cal
from tests.emufix import crude_session, wait_booted
from tests.zerofix import rezero_once

# The 2026-12-04 REAL readings (camera minus read, deg per leg). Off home, a correct zero read leg 1 at 2.97°: the deadlock (issue #310).
OFF_HOME_CORRECT = [-0.12, 2.97, 1.7, -0.57, 0.22, 0.72]
# The wrong re-zero that passed at the same pose (rev 97), later found 3.46° off at home.
SAME_POSE_WRONG = [-0.115, -0.0008, 1.71, -0.58, 0.22, 0.73]
AT_HOME_WRONG = [-0.07, -3.46, 0.76, -0.56, 0.02, 0.95]
OFF_HOME = home_pose() + np.array([0, 0, 35.0, 0, 0, 0])  # rho 0.875: outside the near-home window (0.75)
NEAR_HOME = home_pose() + np.array([0, 0, 10.0, 0, 0, 0])  # rho 0.25: inside it


def _still(s, e_deg, plate, later_deg=0.0):
    """A trusted still's row: its camera-minus-read `e_deg`, its plate pose, its raw crank read: the machine's own (the same pose as the
    re-zero) moved `later_deg` on leg 0 (a later pose)."""
    read = np.degrees(s.machine.status().q) + np.array([later_deg, 0, 0, 0, 0, 0])
    return {"e_deg": list(e_deg), "ok": True, "trusted": True, "plate": None if plate is None else list(plate), "read_deg": list(read)}


def _run(monkeypatch, s, row):
    monkeypatch.setattr(zerocheck, "trusted_still", lambda _vc, label: row)
    return zerocheck.run(check_vc(s))


def test_safety_bound_is_the_midpoint_between_a_correct_zero_and_the_smallest_whole_turn():
    assert zerocheck.TURN_DEG == 360 / 16 == MODEL_TURN * 180 / np.pi  # the gearbox's ratio (host/link/wiremsg.py), not a typed-in turn
    assert zerocheck.SAFE_DEG == zerocheck.TURN_DEG / 2 == 11.25
    assert zerocheck.MODEL_ERR_OFF_HOME_DEG == 4.4  # docs/geometric-identification.md §1: 2–4.4° off home
    assert zerocheck.MODEL_ERR_OFF_HOME_DEG + 3 * SIGMA_STILL_DEG < zerocheck.SAFE_DEG < zerocheck.TURN_DEG - zerocheck.MODEL_ERR_OFF_HOME_DEG
    assert max(map(abs, OFF_HOME_CORRECT)) < zerocheck.SAFE_DEG < zerocheck.TURN_DEG - max(map(abs, OFF_HOME_CORRECT))


def test_accuracy_threshold_is_the_pose_zero_residual_plus_three_noise_sd_and_clears_the_incident_by_a_wide_margin():
    t = zerocheck.threshold()
    assert t == 2.5  # 2.0 (the residual at pose 0, §9) + 3 × 0.16 (one still's noise), rounded up to 0.1°
    assert zerocheck.MODEL_RESIDUAL_DEG + 3 * 0.16 <= t < zerocheck.MODEL_RESIDUAL_DEG + 3 * 0.16 + 0.1
    assert 3.46 > t  # the 12-04 at-home error the same-pose check let through
    assert f"{t:g}°" in (zerocheck.flags({"rev": 7, "checked": False, "safe": True})[1] or "")


def test_rezero_leaves_the_zeros_unsafe_and_unverified_in_file_and_machine(tmp_path, monkeypatch):
    s, path = rezero_once(tmp_path, monkeypatch)
    try:
        doc = CalStore(path).read()
        assert doc["zeros"]["checked"] is False and doc["zeros"]["rev"] == doc["rev"]
        assert doc["zeros"]["pose_deg"] is not None  # the truth pose the re-zero made
        assert s.machine.zeros_unverified and s.machine.zeros_accuracy
        # a restart reads the same state back from the file
        m2 = SimpleNamespace(zeros_unverified=None, zeros_accuracy=None)
        zerocheck.restore_flags(m2, lambda: CalStore(path))
        assert (m2.zeros_unverified, m2.zeros_accuracy) == (s.machine.zeros_unverified, s.machine.zeros_accuracy)
    finally:
        s.close()


def test_gate_names_camd_when_it_is_not_running(tmp_path, monkeypatch):
    s, _ = rezero_once(tmp_path, monkeypatch)
    try:
        live = SimpleNamespace(session=s, vision=None)
        why = zerogate.gate(live)
        assert why and "camd is not running" in why
        s.machine.zeros_unverified = None
        assert zerogate.gate(live) is None  # a safe zero is not refused, though its accuracy is still flagged
    finally:
        s.close()


def test_deadlock_case_a_correct_zero_off_home_is_safe_so_enable_is_allowed_and_accuracy_stays_unverified(tmp_path, monkeypatch):
    s, path = rezero_once(tmp_path, monkeypatch)
    try:
        out = _run(monkeypatch, s, _still(s, OFF_HOME_CORRECT, OFF_HOME, later_deg=5.0))
        assert out["ok"] and out["accurate"] is False
        assert s.machine.zeros_unverified is None  # Enable and driving are allowed: the way home is open
        assert s.machine.zeros_accuracy is not None  # the zero is still flagged
        z = CalStore(path).read()["zeros"]
        assert z["safe"] is True and z["checked"] is False
        assert zerogate.gate(SimpleNamespace(session=s, vision=None)) is None
    finally:
        s.close()


def test_self_agreeing_case_a_still_at_the_re_zeros_own_pose_never_verifies_accuracy(tmp_path, monkeypatch):
    s, path = rezero_once(tmp_path, monkeypatch)
    try:
        # the same pose, near home, reading the rev 97 residuals: safe, but the pose is the truth source's own
        out = _run(monkeypatch, s, _still(s, SAME_POSE_WRONG, NEAR_HOME, later_deg=0.0))
        assert out["ok"] and out["accurate"] is False
        assert CalStore(path).read()["zeros"]["checked"] is False
        assert s.machine.zeros_accuracy is not None
    finally:
        s.close()


def test_a_later_near_home_still_that_reads_3_46_off_keeps_the_zero_unverified(tmp_path, monkeypatch):
    s, path = rezero_once(tmp_path, monkeypatch)
    try:
        out = _run(monkeypatch, s, _still(s, AT_HOME_WRONG, NEAR_HOME, later_deg=5.0))
        assert out["ok"] and out["accurate"] is False  # safe (3.46° is within a half turn), not accurate
        assert CalStore(path).read()["zeros"]["checked"] is False and s.machine.zeros_accuracy is not None
    finally:
        s.close()


def test_a_whole_turn_error_is_refused_at_any_pose(tmp_path, monkeypatch):
    whole = [0.0, 0.0, 0.0, 0.0, 0.0, -(22.5 - 4.4)]  # a wrong whole turn reads 22.5° − the model's 4.4° at the least
    for k, plate in enumerate((NEAR_HOME, OFF_HOME)):
        s, path = rezero_once(tmp_path / str(k), monkeypatch)
        try:
            out = _run(monkeypatch, s, _still(s, whole, plate, later_deg=5.0))
            assert not out["ok"] and out["legs"] == [5]
            assert s.machine.zeros_unverified is not None and CalStore(path).read()["zeros"].get("safe") is not True
        finally:
            s.close()


def test_a_marker_write_moves_the_sessions_rev_with_the_files(tmp_path, monkeypatch):
    """The marker write bumps the file's rev; the memory takes it, so the rev read from the file is the one zero.apply compares against."""
    s, path = rezero_once(tmp_path, monkeypatch)
    try:
        out = _run(monkeypatch, s, _still(s, [0.05, -0.1, 0.0, 0.02, 0.0, -0.08], NEAR_HOME, later_deg=5.0))
        assert out["ok"] and s.calib.rev == CalStore(path).read()["rev"] == s.machine.calib.rev
    finally:
        s.close()


def test_a_near_home_still_from_a_later_pose_verifies_the_zero(tmp_path, monkeypatch):
    s, path = rezero_once(tmp_path, monkeypatch)
    try:
        out = _run(monkeypatch, s, _still(s, [0.05, -0.1, 0.0, 0.02, 0.0, -0.08], NEAR_HOME, later_deg=5.0))
        assert out["ok"] and out["accurate"] is True
        assert s.machine.zeros_unverified is None and s.machine.zeros_accuracy is None
        z = CalStore(path).read()["zeros"]
        assert z["checked"] is True and z["rev"] == out["rev"] and z["safe"] is True
        assert zerocheck.pending(CalStore(path).read()) is None
    finally:
        s.close()


def test_a_leg_past_the_accuracy_threshold_near_home_keeps_the_zero_unverified_but_not_refused(tmp_path, monkeypatch):
    s, path = rezero_once(tmp_path, monkeypatch)
    try:
        out = _run(monkeypatch, s, _still(s, [0.05, zerocheck.threshold() + 0.1, 0.0, 0.0, 0.0, 0.0], NEAR_HOME, later_deg=5.0))
        assert out["ok"] and out["accurate"] is False
        assert CalStore(path).read()["zeros"]["checked"] is False and s.machine.zeros_unverified is None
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
        assert CalStore(path).read()["zeros"]["checked"] is True
    finally:
        s.close()


def test_a_still_off_home_with_no_plate_pose_says_so_and_cranks_that_reach_no_pose_say_that(tmp_path, monkeypatch):
    s, path = rezero_once(tmp_path, monkeypatch)
    try:
        row = _still(s, [0.0] * 6, None, later_deg=5.0)
        far = {**row, "read_deg": [x + (90.0 if i % 2 == 0 else -90.0) for i, x in enumerate(row["read_deg"])]}  # (cranks no plate fits)
        out = _run(monkeypatch, s, far)
        assert out["accurate"] is False and "not near home" in out["msg"] or "reach no plate pose" in out["msg"]
        assert CalStore(path).read()["zeros"]["checked"] is False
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
        rezero.rezero(s, q0 + np.array([1, 0, 0, 0, 0, 0]) * TURN, [0])  # writes the session's file, not the environment's
        assert not env_path.exists()
        assert CalStore(own).read()["zeros"]["checked"] is False
        assert _run(monkeypatch, s, _still(s, [0.0] * 6, NEAR_HOME, later_deg=5.0))["ok"] is True
        assert CalStore(own).read()["zeros"]["checked"] is True and not env_path.exists()
    finally:
        s.close()


def test_a_slip_marked_while_the_checks_still_is_taken_is_not_overwritten(tmp_path, monkeypatch):
    """#374 review B1: zerocheck.run read the marker, then took its still (seconds); the guard marked the zeros unsafe meanwhile. The check's
    write is a compare-and-set: it writes nothing and leaves the machine refused."""
    s, path = rezero_once(tmp_path, monkeypatch)
    try:
        row = _still(s, [0.0] * 6, NEAR_HOME, later_deg=5.0)
        why = "legs [2] slipped (test)"

        def still_while_it_slips(_vc, label):  # (the file only: the compare-and-set's case; the machine's flag is the next test's)
            zerocheck.mark_unsafe(CalStore(path), [0.1, 0.0, 36.0, 0.2, -0.1, 0.0], why)
            return row

        monkeypatch.setattr(zerocheck, "trusted_still", still_while_it_slips)
        out = zerocheck.run(check_vc(s))
        z = CalStore(path).read()["zeros"]
        assert out["ok"] is False and "changed since this check" in out["msg"]
        assert z["safe"] is False and z["why"] == why and s.machine.zeros_unverified is not None
        monkeypatch.setattr(zerocheck, "trusted_still", lambda _vc, label: row)  # (the leg fixed: the next check clears it, and its reason)
        assert zerocheck.run(check_vc(s))["ok"] is True
        z = CalStore(path).read()["zeros"]
        assert z["safe"] is True and "why" not in z and s.machine.zeros_unverified is None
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
    return SimpleNamespace(session=s, stops=SimpleNamespace(commit=lambda _epoch, _lock, fn: fn()), admitted_epoch=lambda: 0)


def test_a_restore_that_changes_the_zeros_owes_every_leg_whatever_marker_it_brings_back(tmp_path, monkeypatch):
    """#628: `cal restore` wrote an old file's `safe` marker back with it, so a later re-zero of two legs owed only those two and the other
    four (a whole turn off) passed Enable. A restore whose zeros differ from the file it replaces owes all six legs, unsafe."""
    s, path = rezero_once(tmp_path, monkeypatch)
    try:
        store = CalStore(path)
        marker_rev = store.rev()
        live = _live(s)
        calwrites.restore(live, {"rev": 1, "expect_rev": marker_rev})  # the seed: no marker, other zeros than the re-zero's
        z = store.read()["zeros"]
        assert z["safe"] is False and z["checked"] is False and "legs" not in z and z["rev"] == store.rev()
        assert zerocheck.owed(z, [1, 4]) == [0, 1, 2, 3, 4, 5]  # (a later re-zero of two legs still owes all)
        assert s.machine.zeros_unverified and s.machine.zeros_accuracy
        wait_booted(s)  # (a new CONFIG reboots the emulated G474)
        calwrites.restore(live, {"rev": marker_rev, "expect_rev": store.rev()})  # the re-zero's own file again: its zeros differ from the seed's
        assert (s.machine.zeros_unverified, s.machine.zeros_accuracy) == zerocheck.flags(store.read()["zeros"])
        assert s.machine.zeros_unverified and store.read()["zeros"]["safe"] is False
    finally:
        s.close()


def test_a_restore_that_changes_nothing_takes_the_flags_from_the_restored_file(tmp_path, monkeypatch):
    """#586: the hub kept the flags of the marker it replaced, so Enable stayed refused on a verified rev. Same zeros: the file's marker
    stands, and the machine's flags follow it."""
    s, path = rezero_once(tmp_path, monkeypatch)
    try:
        assert _run(monkeypatch, s, _still(s, OFF_HOME_CORRECT, OFF_HOME, later_deg=5.0))["ok"]  # safe in the file, accuracy owed
        store = CalStore(path)
        s.machine.zeros_unverified = "zeros rev 2 unverified: stale"  # (what a restart left in memory)
        calwrites.restore(_live(s), {"rev": store.rev(), "expect_rev": store.rev()})
        z = store.read()["zeros"]
        assert z["safe"] is True and z["checked"] is False
        assert (s.machine.zeros_unverified, s.machine.zeros_accuracy) == zerocheck.flags(z)
        assert s.machine.zeros_unverified is None and s.machine.zeros_accuracy is not None
    finally:
        s.close()


def _dark(monkeypatch):
    def no_still(_vc, label):
        raise ValueError(f"{label}: no trusted still in 3 tries (the board is off the plate)")

    monkeypatch.setattr(zerocheck, "trusted_still", no_still)


def test_without_a_still_zeros_the_file_marks_safe_clear_the_machines_refusal(tmp_path, monkeypatch):
    """#586: the file said safe, the machine kept a stale refusal, and the check with no still answered not-ok and never cleared it."""
    s, path = rezero_once(tmp_path, monkeypatch)
    try:
        assert _run(monkeypatch, s, _still(s, OFF_HOME_CORRECT, OFF_HOME, later_deg=5.0))["ok"]  # safe in the file, accuracy owed
        s.machine.zeros_unverified = "zeros rev 2 unverified: stale"  # (what a restore or a restart left in memory)
        _dark(monkeypatch)
        out = zerocheck.run(check_vc(s))
        assert out["ok"] is False and out["safe"] is True
        assert s.machine.zeros_unverified is None and s.machine.zeros_accuracy is not None  # Enable is allowed, accuracy stays flagged
        assert zerogate.gate(SimpleNamespace(session=s, vision=None)) is None
    finally:
        s.close()


def test_a_slip_trip_whose_marker_never_reached_the_file_is_not_cleared_by_the_files_safe(tmp_path, monkeypatch):
    s, path = rezero_once(tmp_path, monkeypatch)
    try:
        assert _run(monkeypatch, s, _still(s, OFF_HOME_CORRECT, OFF_HOME, later_deg=5.0))["ok"]
        s.machine.zeros_unverified = "legs [2] slipped"
        vc = check_vc(s)
        vc.slip.unwritten = True  # (the guard's mark_unsafe failed: the file's `safe` is stale)
        _dark(monkeypatch)
        out = zerocheck.run(vc)
        assert out["ok"] is False and "safe" not in out and s.machine.zeros_unverified == "legs [2] slipped"
    finally:
        s.close()


def test_a_write_that_leaves_the_reads_keeps_their_verdict(tmp_path, monkeypatch):
    """#699: a restore of the same zeros and whole turns, and a re-zero to the angles the legs already read, leave the verdict: it was read against
    these reads. A restore of other whole turns relabels the running legs (ORIGIN), so it owes every leg again."""
    verdict = {"rev": 3, "safe": True, "checked": True}
    doc = {"rev": 5, "turns": [-1] * 6, "zero": [0.1] * 6, "zeros": dict(verdict)}
    zerocheck.after_restore({"turns": [-1] * 6, "zero": [0.1] * 6}, doc)
    assert doc["zeros"] == verdict
    zerocheck.after_restore({"turns": [1, -1, -1, -1, -1, -1], "zero": [0.1] * 6}, doc)
    assert doc["zeros"]["safe"] is False and doc["zeros"]["checked"] is False and "legs" not in doc["zeros"]
    other = {"rev": 5, "turns": [-1] * 6, "zero": [0.1] * 6, "zeros": dict(verdict)}  # (the same whole turns, other zeros: #743)
    zerocheck.after_restore({"turns": [-1] * 6, "zero": [0.1, 0.1, 0.1, 0.1, 0.1, 0.4]}, other)
    assert other["zeros"]["safe"] is False and other["zeros"]["checked"] is False and "legs" not in other["zeros"]
    s, path = rezero_once(tmp_path, monkeypatch)
    try:
        assert _run(monkeypatch, s, _still(s, OFF_HOME_CORRECT, OFF_HOME, later_deg=5.0))["ok"]
        before = CalStore(path).read()["zeros"]
        rezero.rezero(s, s.machine.status().q + s.calib.zero_error, [0, 4])
        assert CalStore(path).read()["zeros"] == before and before["safe"] is True
    finally:
        s.close()
