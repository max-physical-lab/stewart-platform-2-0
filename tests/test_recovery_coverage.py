"""Recovery's camera evidence must survive no gaps and expire from camera time."""

from unittest.mock import Mock

from host.camera import visioncal
from host.camera.visionstream import VisionStream
from host.rules.zeros import RECOVERY_EVIDENCE_MAX_S
from host.served.realmove import Go
from space.scene import home_pose
from tests.livestub import host_stub, live_stub, resting_machine, session_stub


def camera(monkeypatch, tmp_path):
    now = [99.0]
    monkeypatch.setattr(visioncal.time, "monotonic", lambda: now[0])
    machine = resting_machine()
    session = session_stub(host=host_stub(), machine=machine)
    live = live_stub(session=session)
    v = visioncal.VisionCal(live, {}, store_path=str(tmp_path / "cal.json"), log_dir=tmp_path, worker=Mock())
    v.stream = Mock(spec=VisionStream)
    v.stream.ended.return_value = False
    now[0] = 100.0
    return v, now, session


def row(at, **changes):
    return {"mono": at, "t_exp": at, "ok": True, "trusted": True, "e_deg": [0.0] * 6, **changes}


def test_deadline_inherits_frame_time_and_expires(monkeypatch, tmp_path):
    v, now, _ = camera(monkeypatch, tmp_path)
    v.coverage.row(row(99.9), v.live.session)
    epoch = v.coverage.epoch()
    assert v.coverage.deadline(epoch, 0.3) == 100.2
    now[0] = 100.21
    assert v.coverage.deadline(epoch, 0.3) is None


def test_gap_and_queued_old_frame_cannot_restore_old_epoch(monkeypatch, tmp_path):
    v, now, _ = camera(monkeypatch, tmp_path)
    v.coverage.row(row(99.9), v.live.session)
    epoch = v.coverage.epoch()
    assert v.coverage.evidence(epoch, 0.3) is None
    v.coverage.gap()
    v.coverage.row(row(99.95), v.live.session)
    now[0] = 100.1
    v.coverage.row(row(100.05), v.live.session)
    assert v.coverage.evidence(epoch, 0.3) is not None


def test_untrusted_row_never_renews_and_existing_deadline_still_expires(monkeypatch, tmp_path):
    v, now, _ = camera(monkeypatch, tmp_path)
    v.coverage.row(row(99.9), v.live.session)
    epoch = v.coverage.epoch()
    assert v.coverage.evidence(epoch, 0.3) is None
    deadline = v.coverage.deadline(epoch, 0.3)
    v.coverage.row(row(100.0, trusted=False, why="judge was uncertain"), v.live.session)
    assert v.coverage.epoch() == epoch and v.coverage.deadline(epoch, 0.3) == deadline
    now[0] = 100.21
    why = v.coverage.evidence(epoch, 0.3)
    assert why is not None and "judge was uncertain" in why
    assert v.coverage.deadline(epoch, 0.3) is None
    v.coverage.row(row(100.2), v.live.session)
    assert v.coverage.evidence(epoch, 0.3) is not None


def test_unusable_frame_then_good_frame_renews_before_deadline(monkeypatch, tmp_path):
    v, now, _ = camera(monkeypatch, tmp_path)
    v.coverage.row(row(99.9), v.live.session)
    epoch = v.coverage.epoch()
    assert v.coverage.evidence(epoch, 0.3) is None
    v.coverage.row(row(100.0, ok=False, e_deg=None, why="no encoder pair"), v.live.session)
    now[0] = 100.1
    v.coverage.row(row(100.05), v.live.session)
    assert v.coverage.epoch() == epoch
    assert v.coverage.deadline(epoch, 0.3) == 100.35


def test_one_missing_frame_keeps_only_the_original_authorization_until_a_good_frame(monkeypatch, tmp_path):
    v, now, _ = camera(monkeypatch, tmp_path)
    v.coverage.row(row(100.0), v.live.session)
    epoch = v.coverage.epoch()
    now[0] = 100.1
    v.coverage.row(row(100.1, ok=False, e_deg=None, why="too few corners"), v.live.session)
    now[0] = 100.202
    assert v.coverage.evidence(epoch, RECOVERY_EVIDENCE_MAX_S) is None
    assert v.coverage.deadline(epoch, RECOVERY_EVIDENCE_MAX_S) == 100.3
    v.coverage.row(row(100.1997), v.live.session)
    assert v.coverage.deadline(epoch, RECOVERY_EVIDENCE_MAX_S) == 100.4997
    now[0] = 100.5
    assert v.coverage.evidence(epoch, RECOVERY_EVIDENCE_MAX_S) is not None
    v.coverage.row(row(100.49), v.live.session)
    assert v.coverage.evidence(epoch, RECOVERY_EVIDENCE_MAX_S) is not None


def test_out_of_order_untrusted_frame_revokes_immediately(monkeypatch, tmp_path):
    v, _, _ = camera(monkeypatch, tmp_path)
    v.coverage.row(row(99.9), v.live.session)
    epoch = v.coverage.epoch()
    v.coverage.row(row(99.8, trusted=False), v.live.session)
    why = v.coverage.evidence(epoch, 0.3)
    assert why is not None and "out of order" in why


def test_unset_deadline_never_authorizes(monkeypatch, tmp_path):
    v, _, _ = camera(monkeypatch, tmp_path)
    v.coverage.row(row(99.9), v.live.session)
    assert v.coverage.evidence(v.coverage.epoch(), None) is not None


def test_adverse_row_revokes_proof_on_first_look(monkeypatch, tmp_path):
    v, _, session = camera(monkeypatch, tmp_path)
    session.machine.turns_proof.proven = True
    before = session.machine.turns_proof.epoch
    v.coverage.row(row(99.9), v.live.session)
    epoch = v.coverage.epoch()
    v.coverage.row(row(99.95, e_deg=[visioncal.zerocheck.OFF_HOME_DEG, 0, 0, 0, 0, 0]), v.live.session)
    assert not session.machine.turns_proof.proven and session.machine.turns_proof.epoch > before
    assert v.coverage.evidence(epoch, 0.2) is not None


def test_the_cameras_own_error_away_from_home_keeps_the_proof_and_near_home_ends_it(monkeypatch, tmp_path):
    v, _, session = camera(monkeypatch, tmp_path)
    session.machine.turns_proof.proven = True
    v.coverage.row(row(99.9, e_deg=[0, 0, -14.5, 0, 0, 0]), v.live.session)
    assert session.machine.turns_proof.proven and v.coverage.evidence(v.coverage.epoch(), 0.3) is None
    v.coverage.row(row(99.95, e_deg=[0, 0, -14.5, 0, 0, 0], plate=home_pose().tolist()), v.live.session)
    assert not session.machine.turns_proof.proven


def test_gap_during_recovery_revokes_proof(monkeypatch, tmp_path):
    v, _, session = camera(monkeypatch, tmp_path)
    session.machine.turns_proof.proven = True
    before = session.machine.turns_proof.epoch
    go = Go(None)
    go.recovery_epoch = 1
    session.host.mode = go
    v.coverage.gap()
    assert not session.machine.turns_proof.proven and session.machine.turns_proof.epoch > before


def test_session_cutover_refuses_old_rows_and_accepts_only_a_new_session_exposure(monkeypatch, tmp_path):
    v, now, old = camera(monkeypatch, tmp_path)
    v.coverage.row(row(99.9), old)
    old_epoch = v.coverage.epoch()
    assert v.coverage.evidence(old_epoch, 0.3) is None
    now[0] = 100.1
    new = session_stub(host=host_stub(), machine=resting_machine())
    v.live.session = new
    assert v.coverage.evidence(old_epoch, 0.3) is not None
    epoch = v.coverage.epoch()
    now[0] = 100.2
    v.coverage.row(row(100.15, t_exp=100.05), old)
    assert v.coverage.evidence(epoch, 0.3) is not None
    v.coverage.row(row(100.16, t_exp=100.05), new)
    assert v.coverage.evidence(epoch, 0.3) is not None
    v.coverage.row(row(100.19, t_exp=100.12), new)
    assert v.coverage.evidence(epoch, 0.3) is None


def test_session_switch_during_row_judgement_cannot_accept_that_row(monkeypatch, tmp_path):
    v, now, old = camera(monkeypatch, tmp_path)
    new = session_stub(host=host_stub(), machine=resting_machine())

    class SwitchingResiduals(list):
        def __iter__(self):
            now[0] = 100.01
            v.live.session = new
            return super().__iter__()

    v.coverage.row(row(100.0, t_exp=99.99, e_deg=SwitchingResiduals([0.0] * 6)), old)
    assert v.coverage.evidence(v.coverage.epoch(), 0.3) is not None


def test_row_without_source_cannot_authorize_recovery(monkeypatch, tmp_path):
    v, _, _ = camera(monkeypatch, tmp_path)
    v.coverage.row(row(99.9))
    assert v.coverage.evidence(v.coverage.epoch(), 0.3) is not None


def test_adopted_session_cannot_start_recovery_on_old_session_row(monkeypatch, tmp_path):
    import pytest
    from host.cal import zerogate
    from host.rules import zeros

    v, now, old = camera(monkeypatch, tmp_path)
    live = v.live
    live.vision = v
    old.close = lambda **kwargs: None
    monkeypatch.setattr(live, "hold", lambda *args, **kwargs: None)
    import threading

    monkeypatch.setattr(threading.Thread, "start", lambda self: None)
    v.coverage.row(row(99.9), old)
    machine = resting_machine(zeros_unverified="unverified")
    new = session_stub(host=host_stub(), machine=machine)
    now[0] = 100.1
    live.adopt(new, live.spec)
    zeros.prove_turns_unless_ended(machine, True, zeros.turns_epoch(machine))
    with pytest.raises(ValueError, match="camera"):
        zerogate.arm_home_recovery(live, new, Go(None), "move_home")
    now[0] = 100.2
    v.coverage.row(row(100.15, t_exp=100.05), old)
    with pytest.raises(ValueError, match="camera"):
        zerogate.arm_home_recovery(live, new, Go(None), "move_home")
    v.coverage.row(row(100.19, t_exp=100.12), new)
    go = Go(None)
    zerogate.arm_home_recovery(live, new, go, "move_home")
    assert go.recovery_check is not None
    assert go.recovery_check() is None


def testcamera_pose_is_bound_to_source_and_exposure_across_session_change(monkeypatch, tmp_path):
    import numpy as np

    v, now, old = camera(monkeypatch, tmp_path)
    old.clock.at_monotonic = lambda t: t
    pose = np.arange(6, dtype=float)
    v.camera_pose(pose, 99.9, old)
    np.testing.assert_array_equal(old.host.finder.camera.fresh(99.9), pose)
    new = session_stub(host=host_stub(), machine=resting_machine())
    new.clock.at_monotonic = lambda t: t
    now[0] = 100.1
    v.live.session = new
    v.camera_pose(pose, 100.05, old)
    v.camera_pose(pose, 100.05, new)
    assert new.host.finder.camera.fresh(100.1) is None
    now[0] = 100.2
    v.camera_pose(pose, 100.15, new)
    np.testing.assert_array_equal(new.host.finder.camera.fresh(100.2), pose)


def testcamera_pose_switch_after_identity_check_writes_only_original_host(monkeypatch, tmp_path):
    import numpy as np

    v, now, old = camera(monkeypatch, tmp_path)
    new = session_stub(host=host_stub(), machine=resting_machine())

    def switch(t):
        v.live.session = new
        return t

    old.clock.at_monotonic = switch
    v.camera_pose(np.zeros(6), 99.9, old)
    assert old.host.finder.camera.fresh(99.9) is not None
    assert new.host.finder.camera.fresh(99.9) is None


def test_nonfinite_or_missing_exposure_cannot_authorize_or_seed_pose(monkeypatch, tmp_path):
    import numpy as np

    v, _, session = camera(monkeypatch, tmp_path)
    session.clock.at_monotonic = lambda t: t
    v.coverage.row(row(99.9, t_exp=float("nan")), session)
    assert v.coverage.evidence(v.coverage.epoch(), 0.3) is not None
    v.camera_pose(np.zeros(6), float("nan"), session)
    assert session.host.finder.camera.fresh(100.0) is None
    missing = row(99.95)
    del missing["t_exp"]
    v.coverage.row(missing, session)
    assert v.coverage.evidence(v.coverage.epoch(), 0.3) is not None


def test_a_streamed_row_of_an_older_session_reaches_neither_the_record_nor_the_guard(monkeypatch, tmp_path):
    v, now, old = camera(monkeypatch, tmp_path)
    v.record, v.on = Mock(), True
    now[0] = 100.1
    new = session_stub(host=host_stub(), machine=resting_machine())
    v.live.session = new
    now[0] = 100.2
    v._streamed(row(100.15, _source=old))  # (the first row after the swap: the coverage sees the new session here)
    now[0] = 100.3
    v._streamed(row(100.25, _source=old))
    v.record.assert_not_called()
    v._streamed(row(100.28, _source=new))
    v.record.assert_called_once()
