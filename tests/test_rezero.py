"""Re-zeroing cranks live (host/calrun/rezero.py): the plan is pure; the operation runs on the emulated G474 (the C firmware), off and stopped,
with nothing moving, the calibration saved, and the host's zero following. A failure leaves the machine as it was (the journal)."""

import math
import time
from dataclasses import replace

import numpy as np
import pytest

from host.cal import calib as C
from host.link import calmodel
from host.calrun import rezero
from host.cal.calstore import CalStore, Conflict
from host.calrun.rezero import TURN
from host.base.linkvocab import Status
from tests.calfixtures import check_vc, seed_cal, trusted_row
from tests.emufix import crude_session, sent_with_status, wait_booted
from tests.livestub import resting_machine, session_stub

BASE = calmodel.Calib((1, 2, 3, 4, 5, 6), (1, -1, 1, -1, 1, -1), (0, 1, -2, 3, 0, 5), (0.0,) * 6)


def test_plan_takes_the_nearest_whole_turn_and_leaves_the_least_zero():
    q = np.array([0.30, -0.10, 1.2, 0.0, 0.5, -0.9])
    truth = np.array([0.33, -0.10 + 3 * TURN + 0.04, 1.2 - 2 * TURN - 0.07, 0.0, 0.5, -0.9])
    k, new = rezero.plan(BASE, q, truth, [0, 1, 2])
    for i in (0, 1, 2):
        frame = math.floor((q[i] + round((truth[i] - q[i]) / TURN) * TURN) / TURN)
        assert k[i] == frame == new.turns[i] and abs(new.zero[i]) <= TURN / 2 + 1e-12
        assert q[i] + round((truth[i] - q[i]) / TURN) * TURN + new.zero[i] == pytest.approx(truth[i])
    assert new.turns[3:] == BASE.turns[3:] and new.zero[3:] == BASE.zero[3:]  # the others untouched
    with pytest.raises(ValueError):
        rezero.plan(BASE, np.full(6, np.nan), truth, [0])


def test_keep_fraction_changes_only_the_whole_turn_and_keeps_the_calibrated_zero():
    cal = calmodel.Calib(BASE.legmap, BASE.sign, BASE.turns, (0.05, -0.1, 0.12, 0.0, -0.08, 0.0))
    q = np.array([0.30, -0.10, 1.2, 0.0, 0.5, -0.9])
    truth = q + cal.zero_error + np.array([0, 0, 2, 0, 0, 0]) * TURN + 0.03  # the truth is good to ~2°
    have = q + cal.zero_error
    want = have + np.round((truth - have) / TURN) * TURN
    _, new = rezero.plan(cal, q, want, [2])
    assert new.zero[2] == pytest.approx(cal.zero[2]) and new.zero[:2] == cal.zero[:2]
    assert (q[2] + 2 * TURN) // TURN == new.turns[2]


def _verify_zeros(s, monkeypatch) -> None:
    """A still taken after the re-zero that reads every leg on the camera (zero error): the hub's own check clears the hold."""
    from host.calrun import zerocheck

    monkeypatch.setattr(zerocheck, "trusted_still", lambda vc, label: trusted_row(s))
    out = zerocheck.run(check_vc(s))
    assert out["ok"] and s.machine.zeros_unverified is None


def _until_frame(s, want, limit_s: float = 10.0) -> None:
    """Bounded wait for the STATUS to show `want` again after an undo. The rollback returns before the G474 holds the
    restored config; the host resends it meanwhile. #1320"""
    deadline = time.monotonic() + limit_s
    while not np.allclose(s.machine.status().q, want, atol=1e-6) and time.monotonic() < deadline:
        time.sleep(0.05)


def test_rezero_while_off_and_stopped_moves_nothing_and_saves_the_calibration(tmp_path, monkeypatch):
    monkeypatch.setenv("SP2_CALIBRATION", str(tmp_path / "cal.json"))
    s = crude_session()
    try:
        wait_booted(s)  # booted: off
        assert s.machine.status().state == "off"
        before = s.machine.status().q.copy()
        truth = before + np.array([2, -1, 0, 0, 3, 0]) * TURN + np.radians([3.0, -2.0, 0, 0, 1.0, 0])
        out = rezero.rezero(s, truth, [0, 1, 4])
        s.clock.sleep(0.3)
        now = s.machine.status().q
        read = now + s.calib.zero_error
        assert np.allclose(read[[0, 1, 4]], truth[[0, 1, 4]], atol=1e-3)  # they read what they were told
        assert np.allclose(now[[2, 3, 5]], before[[2, 3, 5]], atol=1e-6)  # the others did not change
        assert s.machine.msg.cfg == s.machine.expect == s.calib.config().crc  # the G474 holds the new turns
        saved = C.load(tmp_path / "cal.json")
        assert saved.turns == s.calib.turns and saved.zero == s.calib.zero and out["legs"] == [0, 1, 4]
        assert saved.rev == 2 and [e.rev for e in CalStore(tmp_path / "cal.json").history()] == [
            1,
            2,
        ]  # begin, then commit
        assert s.host.cal is not None and np.allclose(s.host.cal, s.calib.zero_error)
        rezero.rezero(
            s, before, [0, 1, 4]
        )  # back to the pose the platform really has (a pose of the rig: Enable needs one)
        s.clock.sleep(0.3)
        assert np.allclose((s.machine.status().q + s.calib.zero_error)[[0, 1, 4]], before[[0, 1, 4]], atol=1e-3)
        now = s.machine.status().q
        assert s.machine.zeros_unverified is not None  # a re-zero's zeros wait for a still (host/calrun/zerocheck.py)
        _verify_zeros(s, monkeypatch)
        with sent_with_status(s) as sent:
            s.drive_power("enable")  # holds where it is: in the new frame, no leg is sent anywhere
            s.clock.sleep(2.0)
        assert s.machine.status().state == "on" and s.runner.failed is None
        on = [(q, r) for q, r, state in sent if state == "on"]
        assert len(on) > 100 and max(np.abs(q - r).max() for q, r in on) < np.radians(0.5)  # told what they read
        assert max(np.abs(on[i][0] - on[i - 1][0]).max() for i in range(1, len(on))) < np.radians(
            0.05
        )  # no tick moves a crank
        truth = before + np.array([0, 0, 1, 0, 0, 0]) * TURN
        out = rezero.rezero(s, truth, [2])  # on: stopped first, then relabelled
        assert s.machine.status().state == "stopped" and abs(out["read"][0] - truth[2]) < 1e-3
    finally:
        s.close()


def test_failed_rezero_rolls_back_origin(tmp_path, monkeypatch):
    """A leg that reads wrong after ORIGIN in all three tries: the G474 frame is put back, the file's host keys are unchanged, the journal
    says rolled back, and the session still holds what it held."""
    path = tmp_path / "cal.json"
    monkeypatch.setenv("SP2_CALIBRATION", str(path))
    s = crude_session()
    try:
        wait_booted(s)
        seed_cal(s.calib, path)  # the file as it stands before the operation (rev 1)
        keys = {k: C.load(path).to_json()[k] for k in ("legmap", "sign", "turns", "zero")}
        q0 = s.machine.status().q.copy()
        truth = q0 + np.array([1, 0, 0, 0, 0, 0]) * TURN
        real_plan, before = rezero.plan, s.calib

        def wrong_zero(calib, q, want, legs):  # the plan's zero, two degrees out: ORIGIN lands, the leg reads wrong
            k, new = real_plan(calib, q, want, legs)
            return k, replace(new, zero=tuple(z + math.radians(2.0) for z in new.zero))

        monkeypatch.setattr(rezero, "plan", wrong_zero)
        with pytest.raises(ValueError, match="off after three tries"):
            rezero.rezero(s, truth, [0])
        s.clock.sleep(0.3)
        assert np.abs(s.machine.status().q - q0).max() < 1e-6  # the frame is back
        assert (
            s.machine.msg.cfg == s.machine.expect
        )  # (the G474 holds the CRC of the calibration the machine now holds)
        assert s.calib.turns == before.turns and s.calib.zero == before.zero
        on_disk = CalStore(path).read()
        assert {k: on_disk[k] for k in keys} == keys and "pending" not in on_disk
        assert on_disk["last_abort"]["rolled_back"] is True
    finally:
        s.close()


def test_a_camera_still_rezero_never_plans_a_second_round_from_a_newer_read(tmp_path, monkeypatch):
    """#1690 review: a write paired with a camera still (`still_read`) plans only from that still's reads, in one round. Its first round
    reads wrong after ORIGIN (the plan's zero two degrees out, as in test_failed_rezero_rolls_back_origin): the write refuses and rolls
    back after that one round — no second round plans from a still newer than the camera's, at whatever pose the machine since took."""
    path = tmp_path / "cal.json"
    monkeypatch.setenv("SP2_CALIBRATION", str(path))
    s = crude_session()
    try:
        wait_booted(s)
        seed_cal(s.calib, path)  # the file as it stands before the operation (rev 1)
        keys = {k: C.load(path).to_json()[k] for k in ("legmap", "sign", "turns", "zero")}
        q0 = s.machine.status().q.copy()
        truth = q0 + np.array([1, 0, 0, 0, 0, 0]) * TURN
        still_read = q0 + s.calib.zero_error  # the camera still's paired calibrated reads
        real_plan, before, plans = rezero.plan, s.calib, []

        def wrong_zero(calib, q, want, legs):  # the plan's zero, two degrees out: ORIGIN lands, the leg reads wrong
            plans.append(1)
            k, new = real_plan(calib, q, want, legs)
            return k, replace(new, zero=tuple(z + math.radians(2.0) for z in new.zero))

        monkeypatch.setattr(rezero, "plan", wrong_zero)
        with pytest.raises(ValueError, match="off after one try"):
            rezero.rezero(s, truth, [0], still_read=still_read, still_at=time.time())
        assert plans == [1]  # (one round planned, from the still's reads: never a newer one)
        s.clock.sleep(0.3)
        assert np.abs(s.machine.status().q - q0).max() < 1e-6  # the frame is back
        assert s.calib.turns == before.turns and s.calib.zero == before.zero
        on_disk = CalStore(path).read()
        assert {k: on_disk[k] for k in keys} == keys and "pending" not in on_disk
        assert on_disk["last_abort"]["rolled_back"] is True
    finally:
        s.close()


def test_a_camera_still_write_without_the_stills_time_or_past_its_budget_refuses(tmp_path, monkeypatch):
    """#1690 round 3: a write paired with a camera still measures the still's age against the latency budget the match bound assumes
    ((0.25 − 0.05)° at 0.026°/s held creep ≈ 7.7 s, rezero.STILL_WRITE_MAX_S). No time (None) is not a silent pass, and a still older than
    the budget refuses before anything is journalled or moved."""
    path = tmp_path / "cal.json"
    monkeypatch.setenv("SP2_CALIBRATION", str(path))
    s = crude_session()
    try:
        wait_booted(s)
        seed_cal(s.calib, path)
        q0 = s.machine.status().q.copy()
        still_read = q0 + s.calib.zero_error
        with pytest.raises(ValueError, match="still's time"):
            rezero.rezero(s, q0, [0], still_read=still_read)
        with pytest.raises(ValueError, match="old"):
            rezero.rezero(
                s, q0, [0], still_read=still_read, still_at=time.time() - (rezero.STILL_WRITE_MAX_S + 5.0)
            )
        assert "pending" not in CalStore(path).read()  # (nothing was journalled: both refused before the write)
    finally:
        s.close()


def test_conflict_before_origin_moves_nothing(tmp_path, monkeypatch):
    path = tmp_path / "cal.json"
    monkeypatch.setenv("SP2_CALIBRATION", str(path))
    s = crude_session()
    try:
        wait_booted(s)
        seed_cal(s.calib, path)  # rev 1
        s.calib = replace(s.calib, rev=1)  # (loaded at rev 1, as the real gate would have)
        C.write_host(
            replace(s.calib, zero=(0.01, 0.0, 0.0, 0.0, 0.0, 0.0)), ("zero",), "host:trim", "another writer", path
        )  # rev 2
        moves = []
        origin = s.machine.origin
        monkeypatch.setattr(s.machine, "origin", lambda turns: (moves.append(turns), origin(turns)))
        q0 = s.machine.status().q.copy()
        with pytest.raises(Conflict, match="changed on disk by host:trim"):
            rezero.rezero(s, q0 + np.array([1, 0, 0, 0, 0, 0]) * TURN, [0])
        s.clock.sleep(0.3)
        assert moves == [] and np.abs(s.machine.status().q - q0).max() < 1e-9
    finally:
        s.close()


def test_rezero_on_an_absent_file_bootstraps_it(tmp_path, monkeypatch):
    path = tmp_path / "cal.json"
    monkeypatch.setenv("SP2_CALIBRATION", str(path))
    s = crude_session()
    try:
        wait_booted(s)
        assert not path.exists()
        before = s.machine.status().q.copy()
        rezero.rezero(s, before + np.array([0, 1, 0, 0, 0, 0]) * TURN, [1])
        loaded = C.load(path)
        assert loaded.rev == 2 and CalStore(path).rev() == 2
        assert loaded.turns == s.calib.turns and loaded.zero == s.calib.zero
    finally:
        s.close()


def test_a_failed_commit_rolls_the_origin_back(tmp_path, monkeypatch):
    """The file cannot take the commit after ORIGIN landed (the lock, the disk): the operation is undone on the G474 and the journal says so;
    the session keeps the calibration it had (the old frame and zero), never the new one the file did not take."""
    monkeypatch.setenv("SP2_CALIBRATION", str(tmp_path / "cal.json"))
    s = crude_session()
    try:
        wait_booted(s)
        q0 = s.machine.status().q.copy()
        truth = q0 + np.array([1, 0, 0, 0, 0, 0]) * TURN
        before = s.calib

        def refuse(self, *a, **k):
            raise Conflict("calibration busy", "locked")

        monkeypatch.setattr(CalStore, "commit", refuse)
        with pytest.raises(Conflict, match="busy"):
            rezero.rezero(s, truth, [0], lock_timeout=0.05)
        s.clock.sleep(0.3)
        assert np.abs(s.machine.status().q - q0).max() < 1e-6
        assert s.machine.msg.cfg == s.machine.expect
        assert s.calib.turns == before.turns and s.calib.zero == before.zero
        on_disk = CalStore(tmp_path / "cal.json").read()
        assert "pending" not in on_disk and on_disk["last_abort"]["rolled_back"] is True
    finally:
        s.close()


def test_writes_per_round_two_for_a_clean_round_and_one_more_for_each_retry(tmp_path, monkeypatch):
    """Acceptance: a first-round success on an existing file makes exactly two store writes (begin, commit); each further round, one
    more (the same operation's begin again). The first round's ORIGIN reads wrong here, so a second round is what succeeds."""
    path = tmp_path / "cal.json"
    monkeypatch.setenv("SP2_CALIBRATION", str(path))
    s = crude_session()
    try:
        wait_booted(s)
        seed_cal(s.calib, path)  # rev 1
        q0 = s.machine.status().q.copy()
        out = rezero.rezero(s, q0 + np.array([1, 0, 0, 0, 0, 0]) * TURN, [0])
        assert out["rev"] == 3  # begin (2), commit (3)
        real_plan, wrong = rezero.plan, {"on": True}

        def first_round_wrong(
            calib, q, want, legs
        ):  # the first round's zero two degrees out: ORIGIN lands, the leg reads wrong
            k, new = real_plan(calib, q, want, legs)
            if wrong["on"]:
                wrong["on"] = False
                return k, replace(new, zero=tuple(z + math.radians(2.0) for z in new.zero))
            return k, new

        monkeypatch.setattr(rezero, "plan", first_round_wrong)
        out = rezero.rezero(s, q0 + np.array([1, 0, 0, 0, 0, 0]) * TURN, [0])
        assert out["rev"] == 3 + 3  # begin, begin (round 2), commit
        assert [e.rev for e in CalStore(path).history()] == [1, 2, 3, 4, 5, 6]
    finally:
        s.close()


def test_a_commit_that_landed_before_its_history_index_failed_is_not_undone(tmp_path, monkeypatch):
    """The file is written before its history index: an index failure after the write means the operation is done. It is kept (not undone on
    the G474), and the file has the new calibration."""
    path = tmp_path / "cal.json"
    monkeypatch.setenv("SP2_CALIBRATION", str(path))
    s = crude_session()
    try:
        wait_booted(s)
        q0 = s.machine.status().q.copy()
        truth = q0 + np.array([1, 0, 0, 0, 0, 0]) * TURN
        real_commit = CalStore.commit

        def landed_then_index_fails(self, op_id, actor, apply, reason, origin=None):
            real_commit(self, op_id, actor, apply, reason, origin=origin)
            raise OSError("history index: no space left")

        monkeypatch.setattr(CalStore, "commit", landed_then_index_fails)
        out = rezero.rezero(s, truth, [0])
        s.clock.sleep(0.3)
        assert (
            abs(out["read"][0] - truth[0]) < 1e-3
            and np.abs(s.machine.status().q - (q0 + np.array([1, 0, 0, 0, 0, 0]) * TURN)).max() < 1e-3
        )
        on_disk = CalStore(path).read()
        assert "pending" not in on_disk and on_disk["turns"][0] == s.calib.turns[0] == out["turns"][0]
        assert out["rev"] == on_disk["rev"] and "last_abort" not in on_disk
    finally:
        s.close()


def test_an_unreadable_file_after_a_failed_commit_holds_the_machine_and_moves_nothing(tmp_path, monkeypatch):
    """The commit raised and the file cannot be read, so whether it took the new calibration is not known: the G474 is held (Enable is
    refused), not put back with ORIGIN, and the journal stays open with no abort written; reconcile settles it at the next open."""
    path = tmp_path / "cal.json"
    monkeypatch.setenv("SP2_CALIBRATION", str(path))
    s = crude_session()
    try:
        wait_booted(s)
        q0 = s.machine.status().q.copy()
        truth = q0 + np.array([1, 0, 0, 0, 0, 0]) * TURN
        real_read = CalStore.read
        failed = []

        def commit_fails(self, op_id, actor, apply, reason, origin=None):
            failed.append(op_id)
            raise OSError("disk: input/output error")

        def read(
            self,
        ):  # (CalStore.read on an unreadable file raises CalibrationError: host/cal/calstore.py _bytes, _error)
            if failed:
                raise calmodel.CalibrationError("cal.json: cannot be read (input/output error)")
            return real_read(self)

        def no_abort(self, *a, **k):
            raise AssertionError("an abort was written: the outcome is unknown, so nothing may be closed")

        monkeypatch.setattr(CalStore, "commit", commit_fails)
        monkeypatch.setattr(CalStore, "read", read)
        monkeypatch.setattr(CalStore, "abort", no_abort)
        with pytest.raises(OSError, match="input/output"):
            rezero.rezero(s, truth, [0], lock_timeout=0.05)
        s.clock.sleep(0.3)
        assert (
            np.abs(s.machine.status().q - (q0 + np.array([1, 0, 0, 0, 0, 0]) * TURN)).max() < 1e-3
        )  # the ORIGIN is not undone
        assert "outcome unknown" in (s.machine.hold_enable or "")
        monkeypatch.setattr(CalStore, "read", real_read)
        assert "pending" in CalStore(path).read()  # the journal is still open for reconcile
    finally:
        s.close()


def _stale_until(s, monkeypatch, view, hold: float) -> list:
    """Until `hold` link seconds after the first ORIGIN, status() answers `view` (a reading from before the ORIGIN), the way a reader that
    stalled past the old 0.1 s sleep does. Returns the ORIGIN calls (the undo is a second one: it is not stalled)."""
    m = s.machine
    real_origin, real_status = m.origin, m.status
    calls, until = [], []

    def origin(turns, origin=None):
        calls.append(dict(turns))
        real_origin(turns, origin=origin)
        if len(calls) == 1:
            until.append(s.clock.now() + hold)

    def status():
        if len(calls) == 1 and until and s.clock.now() < until[0]:
            return view
        return real_status()

    monkeypatch.setattr(m, "origin", origin)
    monkeypatch.setattr(m, "status", status)
    return calls


def _stale_view(before, kind: str):
    """A pre-ORIGIN reading as a stale status() gives it: plain (its old state and q), or the fault status() builds once the link is silent."""
    if kind == "settled":
        return before
    return replace(
        before, state="fault", clearable=False, fault="link lost: no status for 80 ms (the G474 last said off)"
    )


@pytest.mark.parametrize("kind", ["settled", "fault"])
def test_a_stale_reading_past_the_old_sleep_is_not_judged(tmp_path, monkeypatch, kind):
    """The reading after ORIGIN is the pre-ORIGIN one for 0.2 s (past the old fixed 0.1 s sleep). It must not be judged (a wrong result would
    be retried with a second ORIGIN, then undone); the first reading sent after the ORIGIN is the one that counts."""
    path = tmp_path / "cal.json"
    monkeypatch.setenv("SP2_CALIBRATION", str(path))
    s = crude_session()
    try:
        wait_booted(s)
        before = s.machine.status()
        truth = before.q + np.array([2, -1, 0, 0, 3, 0]) * TURN + np.radians([3.0, -2.0, 0, 0, 1.0, 0])
        calls = _stale_until(s, monkeypatch, _stale_view(before, kind), hold=0.2)
        out = rezero.rezero(s, truth, [0, 1, 4])
        assert len(calls) == 1  # one ORIGIN: nothing was retried or undone
        assert np.allclose(out["read"], truth[[0, 1, 4]], atol=1e-3)
        assert "pending" not in CalStore(path).read() and CalStore(path).read()["turns"] == list(s.calib.turns)
    finally:
        s.close()


@pytest.mark.parametrize("kind", ["settled", "fault"])
def test_no_fresh_reading_in_time_undoes_the_origin_and_never_judges_the_stale_one(tmp_path, monkeypatch, kind):
    """A reader that never catches up: the bounded wait ends, the stale reading is never the result, and the one ORIGIN is undone."""
    path = tmp_path / "cal.json"
    monkeypatch.setenv("SP2_CALIBRATION", str(path))
    s = crude_session()
    try:
        wait_booted(s)
        before = s.machine.status()
        truth = before.q + np.array([2, -1, 0, 0, 3, 0]) * TURN + np.radians([3.0, -2.0, 0, 0, 1.0, 0])
        calls = _stale_until(s, monkeypatch, _stale_view(before, kind), hold=math.inf)
        with pytest.raises(ValueError, match="fresh"):
            rezero.rezero(s, truth, [0, 1, 4])
        assert len(calls) == 2  # the ORIGIN and its undo, nothing else
        doc = CalStore(path).read()
        assert "pending" not in doc and doc["last_abort"]["rolled_back"] is True
        _until_frame(s, before.q)
        assert np.allclose(s.machine.status().q, before.q, atol=1e-6)  # the G474 frame is back where it was
    finally:
        s.close()


def test_the_host_follows_a_zero_that_a_slip_apply_writes_after_an_injection(tmp_path, monkeypatch):
    """#563 (REAL 12-12): after an injection (a manual re-zero of one leg) and a slip apply (all six legs, the reads corrected), the host's own
    angles must read what the calibration says on every leg: `host.enc.q` is the machine's angles plus the calibrated zero error."""
    monkeypatch.setenv("SP2_CALIBRATION", str(tmp_path / "cal.json"))
    s = crude_session()
    try:
        wait_booted(s)
        before = s.machine.status().q.copy()
        rezero.rezero(
            s, before + s.calib.zero_error + np.radians([0, 8.0, 0, 0, 0, 0]), [1]
        )  # the injection: leg 1 reads 8 deg more
        s.clock.sleep(0.5)
        here = s.machine.status().q + s.calib.zero_error
        corrected = here + np.radians(
            [0.9, -8.0, 1.1, 0.0, 0.0, 0.0]
        )  # the slip apply's truth: leg 1 back, small changes on 0 and 2
        rezero.rezero(s, corrected, [0, 1, 2, 3, 4, 5])
        s.clock.sleep(1.0)
        want = s.machine.status().q + s.calib.zero_error
        assert np.allclose(want, corrected, atol=1e-3)  # the calibration says the corrected reads
        enc = s.host.enc
        assert enc is not None
        assert np.allclose(enc.q, want, atol=1e-3), np.degrees(enc.q - want)
    finally:
        s.close()


def test_the_host_follows_a_zero_written_while_a_probe_left_the_trim_frozen(tmp_path, monkeypatch):
    """#563 root cause (REAL 12-12): the slip and IMU probes set `trim_frozen` for their drives and never put it back; a frozen trim with the drives
    off kept the OLD trim, so every zero written after it (the slip apply) never reached `host.enc.q` (leg 1 off by its whole 5.8 deg until a restart)."""
    monkeypatch.setenv("SP2_CALIBRATION", str(tmp_path / "cal.json"))
    s = crude_session()
    try:
        wait_booted(s)
        s.host.trim_frozen = True  # what a probe leaves behind
        here = s.machine.status().q + s.calib.zero_error
        corrected = here + np.radians([0.9, -8.0, 1.1, 0.0, 0.0, 0.0])
        rezero.rezero(s, corrected, [0, 1, 2, 3, 4, 5])
        s.clock.sleep(1.0)
        want = s.machine.status().q + s.calib.zero_error
        enc = s.host.enc
        assert enc is not None
        assert np.allclose(enc.q, want, atol=1e-3), np.degrees(enc.q - want)
    finally:
        s.close()


def test_a_keeper_seed_failure_after_the_publish_does_not_unwrite_the_commit(tmp_path, monkeypatch):
    """#1671: the keeper seed is a file write after the commit and the publish: its failure is logged, and the re-zero still returns the
    committed calibration — it used to raise over camera zeros already committed and trusted, reported as `did not pass`."""
    monkeypatch.setenv("SP2_CALIBRATION", str(tmp_path / "cal.json"))
    s = crude_session()
    try:
        wait_booted(s)
        attempts = []

        class Keeper:
            def seed(self, calib, rev, proved=None):
                attempts.append((calib, rev, proved))
                raise OSError("the keeper file is gone")

            def flush(self):  # (the session's close flushes and stops the keeper)
                pass

            def stop(self):
                pass

        from typing import Any, cast

        s.keeper = cast(Any, Keeper())
        was = s.calib.turns[0]
        truth = s.machine.status().q.copy()
        truth[0] += TURN
        out = rezero.rezero(s, truth, [0], camera=True)
        assert attempts and attempts[0][2] == [0]  # (the seed was tried, with the proved legs)
        saved = C.load(tmp_path / "cal.json")
        assert saved.turns[0] == was + 1 == s.calib.turns[0] and out["rev"] == saved.rev  # (the commit stands)
        assert s.machine.zeros_unverified is None  # (trusted by the camera commit, as saved)
    finally:
        s.close()


def test_a_turns_only_camera_rezero_keeps_the_fraction_and_leaves_the_zeros_doubted(tmp_path, monkeypatch):
    """#1690: a camera truth good to a few degrees (away from home) written with keep_fraction and camera=False takes the whole turn it picks and
    keeps each leg's calibrated fraction; the zeros are not trusted (doubted in file and machine until a still near home)."""
    monkeypatch.setenv("SP2_CALIBRATION", str(tmp_path / "cal.json"))
    s = crude_session()
    try:
        wait_booted(s)
        seed_cal(s.calib, tmp_path / "cal.json")
        fraction, turns = s.calib.zero_error.copy(), s.calib.turns
        truth = s.machine.status().q + s.calib.zero_error + np.array([TURN + 0.05, 0, 0, 0, 0, 0])
        rezero.rezero(s, truth, [0], keep_fraction=True, camera=False)
        assert s.calib.turns[0] == turns[0] + 1
        assert np.allclose(s.calib.zero_error, fraction, atol=1e-9)
        doc = CalStore(tmp_path / "cal.json").read()
        assert doc["zeros"]["state"] == "doubted" and s.machine.zeros_unverified is not None
    finally:
        s.close()


def test_a_revert_whose_file_write_fails_keeps_memory_on_the_g474_frame(tmp_path, monkeypatch):
    """#1671: a Stop-voided camera commit whose revert write fails: ORIGIN has already put the G474 back to floor0, so memory
    goes back to base/prior and matches the G474 (it interprets every crank reading, observation included, during the hold) —
    never the file's committed turns. The file keeps the committed values under the hold, which records the disagreement;
    reconcile on the next open resolves file vs G474."""
    import threading

    class Stops:
        """Admitted at the ask, voiding at the publish's commit: the Stop that came since."""

        def __init__(self):
            self.lock = threading.Lock()

        def check(self, epoch):
            pass

        def commit(self, epoch, lock, fn):
            raise ValueError("a Stop came since the ask")

    real_update = CalStore.update

    def fail_update(self, actor, msg, apply, origin=None, **kw):
        if "reverted" in msg:  # (only the revert's write fails: begin/commit run as they do)
            raise OSError("the file is gone")
        return real_update(self, actor, msg, apply, origin=origin, **kw)

    monkeypatch.setenv("SP2_CALIBRATION", str(tmp_path / "cal.json"))
    monkeypatch.setattr(CalStore, "update", fail_update)
    s = crude_session()
    try:
        wait_booted(s)
        was, zero0 = s.calib.turns[0], s.calib.zero[0]
        before = s.machine.status().q.copy()
        truth = before.copy()
        truth[0] += TURN
        with pytest.raises(ValueError, match="a Stop came since the ask"):
            rezero.rezero(s, truth, [0], stops=Stops(), epoch=1, camera=True)
        _until_frame(s, before)  # (the G474 is back in the floor0 frame the revert's ORIGIN put it in)
        saved = CalStore(tmp_path / "cal.json").read()
        assert (
            saved["turns"][0] == was + 1 and saved["zeros"]["state"] == "trusted"
        )  # (the camera commit the revert could not take back)
        assert s.calib.turns[0] == was and s.calib.zero[0] == zero0  # (memory matches the G474, not the file)
        assert s.calib.rev != saved["rev"]  # (the file's rev was not adopted on the failed write)
        assert s.machine.hold_enable is not None  # (held: the file disagrees until reconcile)
    finally:
        s.close()


class _StillClock:
    def __init__(self):
        self.t = 0.0

    def now(self):
        return self.t

    def sleep(self, s):
        self.t += s


def test_still_waits_for_a_leg_still_settling_then_takes_it_at_rest():
    """#1669: a leg sagging after an ORIGIN settles across samples: still() compares consecutive samples and waits (bounded session
    time), instead of judging one 0.3 s window — under host load that window caught the sag mid-flight and refused a leg at rest."""
    clock = _StillClock()
    samples = iter([np.array([v, 0.0, 0.0, 0.0, 0.0, 0.0]) for v in (0.02, 0.01, 0.004, 0.004)])
    machine = resting_machine(status=lambda: Status(np.zeros(6), next(samples), state="off"))
    got = rezero.still(session_stub(machine=machine, clock=clock))
    assert got[0] == 0.004 and clock.t == pytest.approx(0.9)  # (three windows: the sag, then still)


def test_still_refuses_a_leg_that_never_settles_and_one_with_no_angle():
    """#1669: the wait is bounded on session time: a leg that keeps moving, and one with no angle (NaN), refuse by the bound, named."""
    import itertools

    clock = _StillClock()
    n = itertools.count()

    def status():
        return Status(np.zeros(6), np.array([0.01 * next(n), np.nan, 0.0, 0.0, 0.0, 0.0]), state="off")

    with pytest.raises(ValueError, match=r"legs \[0, 1\] are moving or unknown"):
        rezero.still(session_stub(machine=resting_machine(status=status), clock=clock))
    assert clock.t <= rezero.STILL_WAIT_S + 0.3  # (bounded: no hang)
