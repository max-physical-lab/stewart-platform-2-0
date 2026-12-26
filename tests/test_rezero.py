"""Re-zeroing cranks live (host/calrun/rezero.py): the plan is pure; the operation runs on the emulated G474 (the C firmware), off and stopped,
with nothing moving, the calibration saved, and the host's zero following. A failure leaves the machine as it was (the journal)."""

import contextlib
import math
import time
from dataclasses import replace
from types import SimpleNamespace

import numpy as np
import pytest

from host.cal import calib as C
from host.link import calmodel
from host.calrun import rezero
from host.cal.calstore import CalStore, Conflict
from host.calrun.rezero import TURN
from host.base.linkvocab import LinkError, Status
from tests.calfixtures import check_vc, seed_cal, trusted_row
from tests.emufix import crude_session, sent_with_status, wait_booted
from tests.livestub import resting_machine, session_stub

BASE = calmodel.Calib((1, 2, 3, 4, 5, 6), (1, -1, 1, -1, 1, -1), (0, 1, -2, 3, 0, 5), (0.0,) * 6)


@pytest.fixture(scope="module")
def _shared():
    """One cold crude session for the module (tests/emufix.py's cold pattern): the boot
    (~seconds) is paid once, not per test; each test's calibration file stays its own
    tmp_path, and the fixture below puts the machine back to this snapshot after each."""
    s = crude_session()
    wait_booted(s)
    q = s.machine.status().q
    home = SimpleNamespace(
        calib=s.calib,
        frame={i: math.floor(float(q[i]) / TURN) for i in range(6)},
        host_cal=None if s.host.cal is None else np.array(s.host.cal, float),
        mode=s.host.mode,
        trim_frozen=s.host.trim_frozen,
        keeper=s.keeper,
        zeros_unverified=s.machine.zeros_unverified,
        hold_enable=s.machine.hold_enable,
    )
    yield s, home
    s.close()


@pytest.fixture
def s(_shared):
    s, home = _shared
    yield s
    _reset(s, home)


def _reset(s, home) -> None:
    """The shared session back to its booted-off snapshot: nothing in these tests moves
    a leg (an ORIGIN only relabels), so the frame goes back by ORIGIN and the calibration
    the host and machine hold by the setter, as host/calrun/rezero.py's undo does."""
    m = s.machine
    if m.status().state == "on":
        with contextlib.suppress(ValueError):  # (somebody stopped it a moment ago)
            m.power("stop")
        s.wait(("stopped", "off"), timeout=10)
    m.origin(home.frame)
    s.calib = home.calib
    m.zeros_unverified = home.zeros_unverified
    m.hold_enable = home.hold_enable
    s.host.cal = None if home.host_cal is None else home.host_cal.copy()
    s.host.mode = home.mode
    s.host.trim_frozen = home.trim_frozen
    s.keeper = home.keeper
    s.runner.failed = None
    if m.status().state == "stopped":
        m.power("release")
        s.wait("off", timeout=10)
    wait_booted(s)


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


def test_rezero_while_off_and_stopped_moves_nothing_and_saves_the_calibration(s, tmp_path, monkeypatch):
    monkeypatch.setenv("SP2_CALIBRATION", str(tmp_path / "cal.json"))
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


def test_failed_rezero_rolls_back_origin(s, tmp_path, monkeypatch):
    """A leg that reads wrong after ORIGIN in all three tries: the G474 frame is put back, the file's host keys are unchanged, the journal
    says rolled back, and the session still holds what it held."""
    path = tmp_path / "cal.json"
    monkeypatch.setenv("SP2_CALIBRATION", str(path))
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
    assert s.machine.msg.cfg == s.machine.expect  # (the G474 holds the CRC of the calibration the machine now holds)
    assert s.calib.turns == before.turns and s.calib.zero == before.zero
    on_disk = CalStore(path).read()
    assert {k: on_disk[k] for k in keys} == keys and "pending" not in on_disk
    assert on_disk["last_abort"]["rolled_back"] is True


def test_conflict_before_origin_moves_nothing(s, tmp_path, monkeypatch):
    path = tmp_path / "cal.json"
    monkeypatch.setenv("SP2_CALIBRATION", str(path))
    wait_booted(s)
    seed_cal(s.calib, path)  # rev 1
    s.calib = replace(s.calib, rev=1)  # (loaded at rev 1, as the real gate would have)
    C.write_host(
        replace(s.calib, zero=(0.01, 0.0, 0.0, 0.0, 0.0, 0.0)), ("zero",), "host:reconcile", "another writer", path
    )  # rev 2
    moves = []
    origin = s.machine.origin
    monkeypatch.setattr(s.machine, "origin", lambda turns: (moves.append(turns), origin(turns)))
    q0 = s.machine.status().q.copy()
    with pytest.raises(Conflict, match="changed on disk by host:reconcile"):
        rezero.rezero(s, q0 + np.array([1, 0, 0, 0, 0, 0]) * TURN, [0])
    s.clock.sleep(0.3)
    assert moves == [] and np.abs(s.machine.status().q - q0).max() < 1e-9


def test_rezero_on_an_absent_file_bootstraps_it(s, tmp_path, monkeypatch):
    path = tmp_path / "cal.json"
    monkeypatch.setenv("SP2_CALIBRATION", str(path))
    wait_booted(s)
    assert not path.exists()
    before = s.machine.status().q.copy()
    rezero.rezero(s, before + np.array([0, 1, 0, 0, 0, 0]) * TURN, [1])
    loaded = C.load(path)
    assert loaded.rev == 2 and CalStore(path).rev() == 2
    assert loaded.turns == s.calib.turns and loaded.zero == s.calib.zero


def test_a_failed_commit_rolls_the_origin_back(s, tmp_path, monkeypatch):
    """The file cannot take the commit after ORIGIN landed (the lock, the disk): the operation is undone on the G474 and the journal says so;
    the session keeps the calibration it had (the old frame and zero), never the new one the file did not take."""
    monkeypatch.setenv("SP2_CALIBRATION", str(tmp_path / "cal.json"))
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


@pytest.mark.parametrize("took", [True, False])
def test_an_origin_whose_answer_was_lost_leaves_the_journal_open_for_reconcile(s, tmp_path, monkeypatch, took):
    """The ORIGIN's answer never comes (took: the board carried it out, its answer was lost on the way back; not took: it never
    landed): the journal stays open naming the new config, Enable is held, the file is unchanged — and reconcile at the next open
    settles it by what the board reports (committed when it holds the new frame, aborted when it holds the file's)."""
    from host.calrun import reconcile
    from host.rtclient.conn import RtRpcRefused

    path = tmp_path / "cal.json"
    monkeypatch.setenv("SP2_CALIBRATION", str(path))
    wait_booted(s)
    seed_cal(s.calib, path)  # rev 1: the file the operation starts from
    file_calib = C.load(path)
    truth = s.machine.status().q.copy() + np.array([1, 0, 0, 0, 0, 0]) * TURN
    client = s.machine.client
    real_rpc = client.rpc

    def lost_answer(cmd, params=None, timeout_s=2.0):
        if cmd != "origin":
            return real_rpc(cmd, params, timeout_s=timeout_s)
        if took:
            real_rpc(cmd, params, timeout_s=timeout_s)  # the board carried it out; its answer back is the one lost
        raise RtRpcRefused("reply timeout")

    monkeypatch.setattr(client, "rpc", lost_answer)
    with pytest.raises(LinkError, match="reply timeout"):
        rezero.rezero(s, truth, [0])
    doc = CalStore(path).read()
    assert doc["pending"]["state"] == "unknown" and "last_abort" not in doc  # the journal stayed open
    assert "outcome unknown" in (s.machine.hold_enable or "")
    assert C.load(path).turns == file_calib.turns  # the file took nothing
    if took:  # the newest STATUS naming the new config reaches the host before reconcile judges by it
        pend = doc["pending"]
        new_crc = replace(file_calib, turns=tuple(pend["new"]["turns"]), zero=tuple(pend["new"]["zero"])).config().crc
        deadline = time.monotonic() + 3.0
        while time.monotonic() < deadline and (s.machine.msg is None or s.machine.msg.cfg != new_crc):
            time.sleep(0.05)
        assert s.machine.msg is not None and s.machine.msg.cfg == new_crc, s.machine.msg
    out = reconcile.reconcile(s.machine, CalStore(path, geom=s.geom), C.load(path))
    on_disk = CalStore(path).read()
    assert "pending" not in on_disk
    if took:
        assert out.turns[0] == file_calib.turns[0] + 1 and on_disk["turns"][0] == out.turns[0]
    else:
        assert out.turns == file_calib.turns and on_disk["last_abort"]["rolled_back"] is True


def test_a_rollback_whose_answer_was_lost_leaves_the_journal_open(s, tmp_path, monkeypatch):
    """The operation's ORIGINs land and read wrong, then the rollback ORIGIN's answer is lost: the journal stays open (outcome
    unknown, Enable held) instead of closing as rolled back."""
    from host.rtclient.conn import RtRpcRefused

    path = tmp_path / "cal.json"
    monkeypatch.setenv("SP2_CALIBRATION", str(path))
    wait_booted(s)
    seed_cal(s.calib, path)
    q0 = s.machine.status().q.copy()
    truth = q0 + np.array([1, 0, 0, 0, 0, 0]) * TURN
    real_plan = rezero.plan

    def wrong_zero(calib, q, want, legs):  # ORIGIN lands, the leg reads two degrees out, every round
        k, new = real_plan(calib, q, want, legs)
        return k, replace(new, zero=tuple(z + math.radians(2.0) for z in new.zero))

    monkeypatch.setattr(rezero, "plan", wrong_zero)
    client = s.machine.client
    real_rpc = client.rpc
    calls = []

    def rpc(cmd, params=None, timeout_s=2.0):
        if cmd != "origin":
            return real_rpc(cmd, params, timeout_s=timeout_s)
        calls.append(cmd)
        if len(calls) == 4:  # the three rounds landed; the rollback is the fourth ORIGIN, its answer lost
            raise RtRpcRefused("reply timeout")
        return real_rpc(cmd, params, timeout_s=timeout_s)

    monkeypatch.setattr(client, "rpc", rpc)
    with pytest.raises(ValueError, match="off after three tries"):
        rezero.rezero(s, truth, [0])
    assert len(calls) == 4
    doc = CalStore(path).read()
    assert "pending" in doc and doc["pending"]["state"] == "unknown"
    assert "outcome unknown" in (s.machine.hold_enable or "")


def test_writes_per_round_two_for_a_clean_round_and_one_more_for_each_retry(s, tmp_path, monkeypatch):
    """Acceptance: a first-round success on an existing file makes exactly two store writes (begin, commit); each further round, one
    more (the same operation's begin again). The first round's ORIGIN reads wrong here, so a second round is what succeeds."""
    path = tmp_path / "cal.json"
    monkeypatch.setenv("SP2_CALIBRATION", str(path))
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


def test_a_commit_that_landed_before_its_history_index_failed_is_not_undone(s, tmp_path, monkeypatch):
    """The file is written before its history index: an index failure after the write means the operation is done. It is kept (not undone on
    the G474), and the file has the new calibration."""
    path = tmp_path / "cal.json"
    monkeypatch.setenv("SP2_CALIBRATION", str(path))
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


def test_an_unreadable_file_after_a_failed_commit_holds_the_machine_and_moves_nothing(s, tmp_path, monkeypatch):
    """The commit raised and the file cannot be read, so whether it took the new calibration is not known: the G474 is held (Enable is
    refused), not put back with ORIGIN, and the journal stays open with no abort written; reconcile settles it at the next open."""
    path = tmp_path / "cal.json"
    monkeypatch.setenv("SP2_CALIBRATION", str(path))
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
def test_a_stale_reading_past_the_old_sleep_is_not_judged(s, tmp_path, monkeypatch, kind):
    """The reading after ORIGIN is the pre-ORIGIN one for 0.2 s (past the old fixed 0.1 s sleep). It must not be judged (a wrong result would
    be retried with a second ORIGIN, then undone); the first reading sent after the ORIGIN is the one that counts."""
    path = tmp_path / "cal.json"
    monkeypatch.setenv("SP2_CALIBRATION", str(path))
    wait_booted(s)
    before = s.machine.status()
    truth = before.q + np.array([2, -1, 0, 0, 3, 0]) * TURN + np.radians([3.0, -2.0, 0, 0, 1.0, 0])
    calls = _stale_until(s, monkeypatch, _stale_view(before, kind), hold=0.2)
    out = rezero.rezero(s, truth, [0, 1, 4])
    assert len(calls) == 1  # one ORIGIN: nothing was retried or undone
    assert np.allclose(out["read"], truth[[0, 1, 4]], atol=1e-3)
    assert "pending" not in CalStore(path).read() and CalStore(path).read()["turns"] == list(s.calib.turns)


def test_a_backlogged_pre_origin_reading_is_not_judged_even_with_a_later_stamp(s, tmp_path, monkeypatch):
    """#1976: a STATUS generated before the ORIGIN applied can reach the host after the reply, stamped after the newest STATUS the
    reply found (telemetry backlog under load). Its stamp passes the freshness check, so judging it reads the relabelled legs a whole
    turn off: a camera-still write (one round) is refused, a direct one retried with a second ORIGIN. The cfg the board reports
    changes only when fw_origin relabels, so the read is dated from the first STATUS carrying the new cfg, not from receipt order."""
    path = tmp_path / "cal.json"
    monkeypatch.setenv("SP2_CALIBRATION", str(path))
    wait_booted(s)
    m = s.machine
    before, old_cfg = m.status(), m.msg.cfg
    truth = before.q + np.array([2, -1, 0, 0, 3, 0]) * TURN + np.radians([3.0, -2.0, 0, 0, 1.0, 0])
    calls, until = [], []
    real_origin, real_status, real_msg = m.origin, m.status, type(m).msg.fget

    def origin(turns, origin=None):
        calls.append(dict(turns))
        real_origin(turns, origin=origin)
        if len(calls) == 1:
            until.append(s.clock.now() + 0.2)

    def status():
        if len(calls) == 1 and until and s.clock.now() < until[0]:
            return replace(before, now=before.now + 0.01 + (s.clock.now() - (until[0] - 0.2)))
        return real_status()

    def msg(self):
        cur = real_msg(self)
        if cur is not None and len(calls) == 1 and until and s.clock.now() < until[0]:
            return replace(cur, cfg=old_cfg)
        return cur

    monkeypatch.setattr(m, "origin", origin)
    monkeypatch.setattr(m, "status", status)
    monkeypatch.setattr(type(m), "msg", property(msg))
    out = rezero.rezero(s, truth, [0, 1, 4])
    assert len(calls) == 1  # one ORIGIN: the backlogged reading was never judged
    assert np.allclose(out["read"], truth[[0, 1, 4]], atol=1e-3)
    assert "pending" not in CalStore(path).read() and CalStore(path).read()["turns"] == list(s.calib.turns)


@pytest.mark.parametrize("kind", ["settled", "fault"])
def test_no_fresh_reading_in_time_undoes_the_origin_and_never_judges_the_stale_one(s, tmp_path, monkeypatch, kind):
    """A reader that never catches up: the bounded wait ends, the stale reading is never the result, and the one ORIGIN is undone."""
    path = tmp_path / "cal.json"
    monkeypatch.setenv("SP2_CALIBRATION", str(path))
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


def test_the_host_follows_a_zero_that_a_slip_apply_writes_after_an_injection(s, tmp_path, monkeypatch):
    """#563 (REAL 12-12): after an injection (a manual re-zero of one leg) and a slip apply (all six legs, the reads corrected), the host's own
    angles must read what the calibration says on every leg: `host.enc.q` is the machine's angles plus the calibrated zero error."""
    monkeypatch.setenv("SP2_CALIBRATION", str(tmp_path / "cal.json"))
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


def test_the_host_follows_a_zero_written_while_a_probe_left_the_trim_frozen(s, tmp_path, monkeypatch):
    """#563 root cause (REAL 12-12): the slip and IMU probes set `trim_frozen` for their drives and never put it back; a frozen trim with the drives
    off kept the OLD trim, so every zero written after it (the slip apply) never reached `host.enc.q` (leg 1 off by its whole 5.8 deg until a restart)."""
    monkeypatch.setenv("SP2_CALIBRATION", str(tmp_path / "cal.json"))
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


def test_a_keeper_seed_failure_after_the_publish_does_not_unwrite_the_commit(s, tmp_path, monkeypatch):
    """#1671: the keeper seed is a file write after the commit and the publish: its failure is logged, and the re-zero still returns the
    committed calibration — it used to raise over camera zeros already committed and trusted, reported as `did not pass`."""
    monkeypatch.setenv("SP2_CALIBRATION", str(tmp_path / "cal.json"))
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


def test_a_revert_whose_file_write_fails_keeps_memory_on_the_g474_frame(s, tmp_path, monkeypatch):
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
