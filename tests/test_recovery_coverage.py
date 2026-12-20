"""Recovery's camera evidence must survive no gaps and expire from camera time."""

from unittest.mock import Mock

from host.camera import visioncal
from host.camera.visionstream import VisionStream
from host.rules.zeros import RECOVERY_EVIDENCE_MAX_S
from host.served.realmove import Go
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
    return {"mono": at, "ok": True, "trusted": True, "e_deg": [0.0] * 6, **changes}


def test_deadline_inherits_frame_time_and_expires(monkeypatch, tmp_path):
    v, now, _ = camera(monkeypatch, tmp_path)
    v.coverage_row(row(99.9))
    epoch = v.recovery_epoch()
    assert v.recovery_deadline(epoch, 0.3) == 100.2
    now[0] = 100.21
    assert v.recovery_deadline(epoch, 0.3) is None


def test_gap_and_queued_old_frame_cannot_restore_old_epoch(monkeypatch, tmp_path):
    v, now, _ = camera(monkeypatch, tmp_path)
    v.coverage_row(row(99.9))
    epoch = v.recovery_epoch()
    assert v.recovery_evidence(epoch, 0.3) is None
    v.coverage_gap()
    v.coverage_row(row(99.95))
    now[0] = 100.1
    v.coverage_row(row(100.05))
    assert v.recovery_evidence(epoch, 0.3) is not None


def test_untrusted_row_never_renews_and_existing_deadline_still_expires(monkeypatch, tmp_path):
    v, now, _ = camera(monkeypatch, tmp_path)
    v.coverage_row(row(99.9))
    epoch = v.recovery_epoch()
    assert v.recovery_evidence(epoch, 0.3) is None
    deadline = v.recovery_deadline(epoch, 0.3)
    v.coverage_row(row(100.0, trusted=False, why="judge was uncertain"))
    assert v.recovery_epoch() == epoch and v.recovery_deadline(epoch, 0.3) == deadline
    now[0] = 100.21
    why = v.recovery_evidence(epoch, 0.3)
    assert why is not None and "judge was uncertain" in why
    assert v.recovery_deadline(epoch, 0.3) is None
    v.coverage_row(row(100.2))
    assert v.recovery_evidence(epoch, 0.3) is not None


def test_unusable_frame_then_good_frame_renews_before_deadline(monkeypatch, tmp_path):
    v, now, _ = camera(monkeypatch, tmp_path)
    v.coverage_row(row(99.9))
    epoch = v.recovery_epoch()
    assert v.recovery_evidence(epoch, 0.3) is None
    v.coverage_row(row(100.0, ok=False, e_deg=None, why="no encoder pair"))
    now[0] = 100.1
    v.coverage_row(row(100.05))
    assert v.recovery_epoch() == epoch
    assert v.recovery_deadline(epoch, 0.3) == 100.35


def test_one_missing_frame_keeps_only_the_original_authorization_until_a_good_frame(monkeypatch, tmp_path):
    v, now, _ = camera(monkeypatch, tmp_path)
    v.coverage_row(row(100.0))
    epoch = v.recovery_epoch()
    now[0] = 100.1
    v.coverage_row(row(100.1, ok=False, e_deg=None, why="too few corners"))
    now[0] = 100.202
    assert v.recovery_evidence(epoch, RECOVERY_EVIDENCE_MAX_S) is None
    assert v.recovery_deadline(epoch, RECOVERY_EVIDENCE_MAX_S) == 100.3
    v.coverage_row(row(100.1997))
    assert v.recovery_deadline(epoch, RECOVERY_EVIDENCE_MAX_S) == 100.4997
    now[0] = 100.5
    assert v.recovery_evidence(epoch, RECOVERY_EVIDENCE_MAX_S) is not None
    v.coverage_row(row(100.49))
    assert v.recovery_evidence(epoch, RECOVERY_EVIDENCE_MAX_S) is not None


def test_out_of_order_untrusted_frame_revokes_immediately(monkeypatch, tmp_path):
    v, _, _ = camera(monkeypatch, tmp_path)
    v.coverage_row(row(99.9))
    epoch = v.recovery_epoch()
    v.coverage_row(row(99.8, trusted=False))
    why = v.recovery_evidence(epoch, 0.3)
    assert why is not None and "out of order" in why


def test_unset_deadline_never_authorizes(monkeypatch, tmp_path):
    v, _, _ = camera(monkeypatch, tmp_path)
    v.coverage_row(row(99.9))
    assert v.recovery_evidence(v.recovery_epoch(), None) is not None


def test_adverse_row_revokes_proof_on_first_look(monkeypatch, tmp_path):
    v, _, session = camera(monkeypatch, tmp_path)
    session.machine.turns_proven = True
    before = session.machine.turns_epoch
    v.coverage_row(row(99.9))
    epoch = v.recovery_epoch()
    v.coverage_row(row(99.95, e_deg=[visioncal.zerocheck.SAFE_DEG, 0, 0, 0, 0, 0]))
    assert not session.machine.turns_proven and session.machine.turns_epoch > before
    assert v.recovery_evidence(epoch, 0.2) is not None


def test_gap_during_recovery_revokes_proof(monkeypatch, tmp_path):
    v, _, session = camera(monkeypatch, tmp_path)
    session.machine.turns_proven = True
    before = session.machine.turns_epoch
    go = Go(None)
    go.recovery_epoch = 1
    session.host.mode = go
    v.coverage_gap()
    assert not session.machine.turns_proven and session.machine.turns_epoch > before
