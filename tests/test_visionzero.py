"""host/camera/visionzero.py: Calibrate from the camera. Two trusted stills whose camera cranks agree give the camera's crank for all six legs; the
apply writes all six legs through calwrites.zero_from_truth (the one re-zero), and nothing is gated by the encoders: each leg's residual is recorded
with the zero. The camera-quality gate (#1690): stills near home write the fraction and trust the zeros in the same commit; stills away from home
(the park pose, the rest pose, no plate pose at all) write whole turns only (keep_fraction, camera=False) and leave the zeros doubted, the fraction
pending near home. Stills that disagree, a still that is not trusted, or a leg that never reads, apply nothing. The stills and the re-zero are faked
(no camera, no machine here)."""

from types import SimpleNamespace

import itertools
import threading
import time

import numpy as np
import pytest

from core.rig import rig_of
from host.base import rigdata
from host.calrun import trusted
from host.camera import visionzero
from host.served import realturn
from kin.crank import CrankIK
from space.scene import home_pose
from tests.livestub import live_stub, session_stub

HOME = home_pose().tolist()
# the unpowered rest (z 134.8, #1208): not near home
REST = (np.array(rigdata.PARK_POSE) + [-0.3, -0.1, -0.2, 0.0, 0.1, 0.0]).tolist()


class OwnLock:
    """A re-entrant lock that knows whether the calling thread holds it (round 19 #218: the re-zero is written under the runner's lock)."""

    def __init__(self):
        self._l, self._owner = threading.RLock(), None

    def __enter__(self):
        self._l.acquire()
        self._owner = threading.get_ident()
        return self

    def __exit__(self, *exc):
        self._owner = None
        self._l.release()

    def owned(self) -> bool:
        return self._owner == threading.get_ident()


def fake_row(e, read=(10.0, -10.0, 10.0, -10.0, 10.0, -10.0), ok=True, trusted=True, rms_px=0.5, plate=None, at=None):
    """A judged still: `e` is the camera minus the encoder (deg), `read` the encoder's crank (deg), `plate` its pose (mm, deg) or None,
    `at` its time (wall s: the write's still-age budget reads it)."""
    return {
        "at": time.time() if at is None else at,
        "ok": ok,
        "trusted": trusted,
        "e_deg": list(e),
        "read_deg": list(read),
        "rms_px": rms_px,
        "why": None if ok else "board not detected",
        "target": "board",
        "plate": plate,
    }


class Fake:
    def __init__(self, rows, calib_path):
        self.rows, self.steps, self.recorded = list(rows), [], []
        self.reads = [np.zeros(6)]  # the looks' reads in turn (the last one stays): all finite, no leg waits
        machine = SimpleNamespace(
            zeros_unverified="zeros doubted (test)",
            status=lambda: SimpleNamespace(q=self.reads.pop(0) if len(self.reads) > 1 else self.reads[0]),
        )
        now = itertools.count()
        clock = SimpleNamespace(now=lambda: float(next(now)), sleep=lambda s: None)
        calib = SimpleNamespace(rev=7, legmap=(0, 1, 2, 3, 4, 5), sign=(1,) * 6, turns=(0,) * 6, zero=(0.0,) * 6)
        session = session_stub(
            calib=calib, calib_path=str(calib_path), geom=None, turns=realturn.Turns(), machine=machine, clock=clock
        )
        session.runner.lock = OwnLock()
        self.live = live_stub(session=session, stops=None)  # (no Stop admission: no Stop can void it)

    def one(self):
        return self.rows.pop(0)

    def record(self, row):
        self.recorded.append(row)

    def step(self, step, k, n):
        self.steps.append(step)

    def stopping(self):
        return False  # (no stop came: the job writes)


def apply_calls(monkeypatch, rev: int = 8, turns=None):
    """The re-zero, faked: each call's (legs, truth, expect_rev, origin, keep_fraction, camera, still_read_deg); returns the list."""
    calls: list = []

    def fake(
        s,
        legs,
        truth,
        expect_rev,
        lock_timeout,
        origin=None,
        stops=None,
        epoch=None,
        keep_fraction=False,
        camera=True,
        still_read_deg=None,
        still_at=None,
    ):
        calls.append((list(legs), list(truth), expect_rev, origin, keep_fraction, camera, still_read_deg))
        return {"rev": rev, "turns": turns or {4: 1}}

    monkeypatch.setattr(visionzero.calwrites, "zero_from_truth", fake)
    return calls


def test_every_leg_is_written_to_the_camera_crank_whatever_the_encoder_reads(monkeypatch, tmp_path):
    """(a) A camera apply near home with an encoder 20° off relabels the leg: the truth is the camera's crank (read + e), and the apply writes it
    with the fraction (camera=True: trusted by the same commit)."""
    e = (0.1, -0.2, 0.0, 1.2, 20.0, -3.2)  # leg 4: the camera sees the leg 20° from where the encoder reads it
    calls = apply_calls(monkeypatch)
    vc = Fake([fake_row(e, plate=HOME)] * 3, tmp_path / "calib.json")
    r = visionzero.calibrate(vc)
    ((legs, truth, rev, origin, keep_fraction, camera, still_read),) = calls
    assert legs == list(range(6)) and rev == 7 and not keep_fraction and camera
    assert still_read == pytest.approx(
        [10.0, -10.0, 10.0, -10.0, 10.0, -10.0]
    )  # (the stills' paired reads, for the write-time match)
    assert truth[4] == pytest.approx(30.0) and truth[5] == pytest.approx(-13.2)
    assert r["ok"] and r["legs"] == list(range(6)) and r["rev"] == 8 and r["near"] is True
    assert "zeros trusted" in r["msg"]
    assert vc.steps == ["still 1 of 2", "still 2 of 2", "apply"], "no verify still gates the apply"


def test_small_residuals_are_written_too_and_recorded_with_the_zero(monkeypatch, tmp_path):
    """No |e| threshold gates the write near home; the residual (camera minus encoder) per leg goes into the zero's record."""
    e = (0.1, -0.2, 0.0, 0.3, -0.4, 0.05)
    calls = apply_calls(monkeypatch)
    r = visionzero.calibrate(Fake([fake_row(e, plate=HOME)] * 2, tmp_path / "calib.json"))
    ((legs, truth, _, origin, keep_fraction, camera, still_read),) = calls
    assert legs == list(range(6)) and not keep_fraction and camera
    assert origin["residual_deg"] == [0.1, -0.2, 0.0, 0.3, -0.4, 0.05] and origin["source"] == "vision"
    assert origin["judged_by"] == "board" and r["residual_deg"] == origin["residual_deg"]


@pytest.mark.parametrize("target", ["board", "stickers"])
def test_stills_at_the_park_pose_write_whole_turns_only(monkeypatch, tmp_path, target):
    """#1690: stills at the park/rest pose (z 134.8, #1208) are where the camera's crank carries degrees of pose-dependent error, so the apply
    writes whole turns only (keep_fraction, camera=False: the encoder keeps its fraction, the zeros stay doubted), on either target. A whole
    turn is 22.5°, so the error cannot pick the wrong one."""
    off = (22.6, 0.3, -22.4, 3.0, 22.5, 0.1)
    calls = apply_calls(monkeypatch)
    at = {"target": target, "plate": REST}
    vc = Fake([{**fake_row(off), **at}, {**fake_row(off), **at}], tmp_path / "calib.json")
    r = visionzero.calibrate(vc)
    ((legs, truth, _, origin, keep_fraction, camera, still_read),) = calls
    assert legs == list(range(6)) and origin["judged_by"] == target
    assert keep_fraction is True and camera is False
    assert r["ok"] and r["by"] == target and r["near"] is False
    assert "fraction is pending near home" in r["msg"] and "zeros stay doubted" in r["msg"]


def test_encoders_at_home_with_the_camera_elsewhere_take_the_cameras_fraction_and_stay_doubted(monkeypatch, tmp_path):
    """A plate moved home on wrong fractions stands off home, where whole turns alone would send it back to the same pose for ever."""
    calls = apply_calls(monkeypatch)
    at_home = np.degrees(CrankIK(rig_of()).solve(home_pose()))
    rows = [fake_row((10.0,) * 6, read=at_home, plate=REST)] * 2
    r = visionzero.calibrate(Fake(rows, tmp_path / "calib.json"))
    ((_, truth, _, _, keep_fraction, camera, _),) = calls
    assert not keep_fraction and camera is False and truth == pytest.approx((at_home + 10.0).tolist())
    assert r["ok"] and r["near"] is False


def test_encoders_at_home_and_no_plate_pose_write_whole_turns_only(monkeypatch, tmp_path):
    """No plate pose says nothing of where the camera stands: its fraction may carry the park pose's error."""
    calls = apply_calls(monkeypatch)
    at_home = np.degrees(CrankIK(rig_of()).solve(home_pose()))
    visionzero.calibrate(Fake([fake_row((10.0,) * 6, read=at_home)] * 2, tmp_path / "calib.json"))
    ((_, _, _, _, keep_fraction, camera, _),) = calls
    assert keep_fraction is True and camera is False


def test_an_off_home_apply_that_keeps_a_trusted_verdict_says_so(monkeypatch, tmp_path):
    """#1690 round 3: away from home the apply writes whole turns only, but when the write keeps the zeros and whole turns already there
    (rezero's kept case) the machine stays trusted — the message must say what the commit left (the flags), not what `near` alone implies:
    'zeros stay doubted' beside a trusted machine contradicted the check's own 'no zeros to check' in the same snapshot."""

    def fake(s, legs, truth, rev, timeout, origin=None, stops=None, epoch=None, **kw):
        s.machine.zeros_unverified = None  # (the write kept the verdict: same zeros, same turns)
        return {"rev": 8, "turns": {4: 1}}

    monkeypatch.setattr(visionzero.calwrites, "zero_from_truth", fake)
    r = visionzero.calibrate(Fake([fake_row((0.0,) * 6, plate=REST)] * 2, tmp_path / "calib.json"))
    assert r["ok"] and r["near"] is False and r.get("trusted") is True
    assert "zeros stay trusted" in r["msg"] and "zeros stay doubted" not in r["msg"]


def test_a_still_with_no_plate_pose_is_not_near_home(monkeypatch, tmp_path):
    """A still the judge could not place (no `plate`) cannot show it is near home: whole turns only, the fraction pending."""
    calls = apply_calls(monkeypatch)
    r = visionzero.calibrate(Fake([fake_row((0.0, 0.0, 0.0, 3.0, 0.0, 0.0))] * 2, tmp_path / "calib.json"))
    ((_, _, _, _, keep_fraction, camera, _),) = calls
    assert keep_fraction is True and camera is False and r["ok"] and r["near"] is False


def test_stills_whose_camera_cranks_disagree_apply_nothing(monkeypatch, tmp_path):
    """Two stills agree camera against camera: the encoder's reads may differ (the offset is the instant's), the camera cranks may not."""
    monkeypatch.setattr(visionzero.calwrites, "zero_from_truth", lambda *a, **k: pytest.fail("nothing may be applied"))
    same_read = (10.0, -10.0, 10.0, -10.0, 10.0, -10.0)
    a = fake_row((0, 0, 0, 0, 0, 0), read=same_read)
    b = fake_row((0, 0, 0, 0, -1.2, 0), read=same_read)  # the camera crank of leg 4 differs by 1.2° (> AGREE)
    r = visionzero.calibrate(Fake([a, b], tmp_path / "calib.json"))
    assert not r["ok"] and "camera cranks disagree" in r["msg"] and "measure again" in r["msg"]


def test_a_still_with_no_finite_camera_crank_is_refused_and_nothing_is_applied(monkeypatch, tmp_path):
    """#1671: a NaN camera crank (read + e) makes the stills' difference NaN, which compares False against AGREE and used to reach the
    apply: it refuses here, naming the leg, whether the NaN is in the residual or the read."""
    calls = apply_calls(monkeypatch)
    nan = float("nan")
    cases = [
        (fake_row((0.0, 0.0, nan, 0.0, 0.0, 0.0)), fake_row((0.0,) * 6), 2),
        (fake_row((0.0,) * 6), fake_row((0.0,) * 6, read=(10.0, -10.0, 10.0, -10.0, nan, -10.0)), 4),
    ]
    for a, b, leg in cases:
        r = visionzero.calibrate(Fake([a, b], tmp_path / "calib.json"))
        assert not r["ok"] and f"leg(s) [{leg}]" in r["msg"] and "measure again" in r["msg"]
    assert calls == []


def test_an_encoder_disagreement_alone_is_not_a_gate(monkeypatch, tmp_path):
    """The two stills' encoder reads differ by 5° (the plate's encoder reads moved), but their camera cranks agree: the apply goes ahead."""
    calls = apply_calls(monkeypatch)
    a = fake_row((0.0,) * 6, read=(10.0, -10.0, 10.0, -10.0, 10.0, -10.0))
    b = fake_row((0.0,) * 6, read=(15.0, -10.0, 10.0, -10.0, 10.0, -10.0))
    b["e_deg"] = [-5.0, 0, 0, 0, 0, 0]  # the same camera crank (read + e) as still a
    r = visionzero.calibrate(Fake([a, b], tmp_path / "calib.json"))
    assert r["ok"] and len(calls) == 1


def test_a_still_the_camera_does_not_trust_is_refused_and_nothing_is_applied(monkeypatch, tmp_path):
    """(d) A bad still (rms px over the trust limit) is still refused: the camera's own quality is the gate."""
    monkeypatch.setattr(visionzero.calwrites, "zero_from_truth", lambda *a, **k: pytest.fail("nothing may be applied"))
    bad = fake_row((0.0,) * 6, trusted=False, rms_px=9.0)
    r = visionzero.calibrate(Fake([bad] * trusted.TRIES, tmp_path / "calib.json"))
    assert not r["ok"] and "no trusted still" in r["msg"]


def test_no_still_at_all_applies_nothing(monkeypatch, tmp_path):
    monkeypatch.setattr(visionzero.calwrites, "zero_from_truth", lambda *a, **k: pytest.fail("nothing may be applied"))
    bad = fake_row((0,) * 6, ok=False)
    r = visionzero.calibrate(Fake([bad] * trusted.TRIES, tmp_path / "calib.json"))
    assert not r["ok"] and "no trusted still" in r["msg"]


def _writes_between_stills(vc, **change):
    """The calibration as another writer leaves it between the two stills (`change`: the fields it rewrote)."""
    take = vc.one

    def one():
        row = take()
        if len(vc.rows) == 1:  # (the second still: one row is left)
            vc.live.session.calib.__dict__.update(change)
        return row

    vc.one = one


def test_a_marker_write_between_the_stills_does_not_void_them_but_a_new_zero_does(monkeypatch, tmp_path):
    e = (0.1, -0.2, 0.0, 0.3, -21.7, -1.2)
    calls = apply_calls(monkeypatch, rev=9)
    vc = Fake([fake_row(e), fake_row(e)], tmp_path / "calib.json")
    _writes_between_stills(vc, rev=8)  # (the slip guard's zeros marker: the file's rev moves, the frame does not)
    assert visionzero.calibrate(vc)["ok"] and calls[0][2] == 8
    vc = Fake([fake_row(e), fake_row(e)], tmp_path / "calib.json")
    _writes_between_stills(vc, rev=8, turns=(1, 0, 0, 0, 0, 0))
    r = visionzero.calibrate(vc)
    assert not r["ok"] and "measure again" in r["msg"] and len(calls) == 1


def test_the_re_zero_stage_runs_without_the_runner_lock(monkeypatch, tmp_path):
    """The stills and the re-zero's stage run without the runner's lock (#230: the lock is taken only for the O(1) Stop check and publish)."""
    owned = []

    def fake(s, legs, truth, rev, lock_timeout, origin=None, stops=None, epoch=None, **_kw):
        owned.append(s.runner.lock.owned())
        return {"rev": 8, "turns": {4: 1}}

    monkeypatch.setattr(visionzero.calwrites, "zero_from_truth", fake)
    e = (0.1, -0.2, 0.0, 0.3, -21.7, -1.2)
    visionzero.calibrate(Fake([fake_row(e), fake_row(e)], tmp_path / "calib.json"))
    assert owned == [False], "the re-zero's stage held the runner's lock (#230)"


def test_it_waits_for_a_leg_with_no_read_then_confirms_the_legs_its_verify_still_agrees_with(monkeypatch, tmp_path):
    """A leg with no read (a camera-relabelled leg not yet read back) makes a still impossible: the job waits for the reads, then confirms the legs
    the camera apply now writes."""
    apply_calls(monkeypatch)
    e = (0.1, -9.7, 0.0, 0.3, 0.2, -0.1)
    vc = Fake([fake_row(e), fake_row(e)], tmp_path / "calib.json")
    turns = vc.live.session.turns
    turns.unconfirmed[1] = "leg 1: no fresh camera pose"
    unread = np.array([0.0, np.nan, 0.0, 0.0, 0.0, 0.0])
    vc.reads = [unread, unread, np.zeros(6)]
    r = visionzero.calibrate(vc)
    assert r["ok"] and 1 in turns.verified and not turns.unconfirmed


def test_a_leg_that_never_reads_refuses_the_job_naming_why(tmp_path):
    vc = Fake([], tmp_path / "calib.json")
    vc.reads = [np.array([0.0, np.nan, 0.0, 0.0, 0.0, 0.0])]
    vc.live.session.turns.refused[1] = "leg 1: no fresh trusted camera pose"
    r = visionzero.calibrate(vc)
    assert not r["ok"] and "[1]" in r["msg"] and "no fresh trusted camera pose" in r["msg"]


def test_the_apply_carries_the_oldest_stills_time_to_the_write(monkeypatch, tmp_path):
    """#1690 round 3: the write-match bound assumes the stills reach the write within the latency budget ((0.25 − 0.05)° at the held creep
    0.026°/s, rezero.STILL_WRITE_MAX_S ≈ 7.7 s; the refusal itself is the write's, host/calrun/rezero.py). The apply therefore hands the
    write the oldest still's time — the age is measured there, never silently passed: this test pins that the time arrives at all."""
    seen: list = []

    def fake(s, legs, truth, rev, timeout, origin=None, stops=None, epoch=None, **kw):
        seen.append(kw.get("still_at"))
        return {"rev": 8, "turns": {4: 1}}

    monkeypatch.setattr(visionzero.calwrites, "zero_from_truth", fake)
    old = time.time() - 100.0
    vc = Fake(
        [fake_row((0.0,) * 6, plate=HOME, at=old), fake_row((0.0,) * 6, plate=HOME)],
        tmp_path / "calib.json",
    )
    r = visionzero.calibrate(vc)
    assert r["ok"] and seen == [pytest.approx(old)]  # (the oldest still ages the write, not the newest)


def test_a_frame_rewritten_between_the_stills_is_refused(monkeypatch, tmp_path):
    """The read-to-angle frame (legmap, sign, turns, zero) is the truth's basis: a change of it voids the stills."""
    monkeypatch.setattr(visionzero.calwrites, "zero_from_truth", lambda *a, **k: pytest.fail("nothing may be applied"))
    e = (0.1, -0.2, 0.0, 0.3, -21.7, -1.2)
    vc = Fake([fake_row(e), fake_row(e)], tmp_path / "calib.json")
    _writes_between_stills(vc, zero=(0.5,) + (0.0,) * 5)
    r = visionzero.calibrate(vc)
    assert not r["ok"] and "zero or turns were rewritten" in r["msg"]
