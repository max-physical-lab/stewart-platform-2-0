"""The skip monitor (host/calrun/skipmonitor.py), with no camera, no judge child and no machine: when it checks (the landing trigger, θ-based,
once per arrival), what it logs, that a judge that fails is not judged and the watcher lives, and that a decision waits as pending: the monitor
never writes it itself."""

from __future__ import annotations

import json
import threading
import time
from types import SimpleNamespace

import numpy as np

from host.base import stopthread
from host.base.rigdata import REST_DEG
from host.calrun import skipmonitor as sm
from host.camera import visionacquire as va
from host.rules.rigmap import to_target
from host.calrun.skipmonitor import SkipMonitor, due

HOME_TH = np.full(6, REST_DEG)  # θ of pose 0


def th(*v):
    return np.array(v, float)


def test_a_landed_rig_is_due_once_per_arrival():
    landed = th(12.53, 9.21, 15.54, 10.58, 9.84, 10.59)  # the 11-28 sagged rest: released, every θ below 16.5
    assert due("off", landed, False, None)
    assert not due("off", landed, False, ("off", landed))  # the same arrival: not again
    assert due("off", landed, False, ("on", HOME_TH))  # the state changed since the last check: again


def test_a_leg_that_moves_past_leave_rearms_the_check():
    landed = th(12.53, 9.21, 15.54, 10.58, 9.84, 10.59)
    assert not due("off", landed + np.array([1.0, 0, 0, 0, 0, 0]), False, ("off", landed))  # 1° is under LEAVE (2°)
    assert due("off", landed + np.array([3.0, 0, 0, 0, 0, 0]), False, ("off", landed))  # 3° past LEAVE: a new arrival


def test_a_release_up_at_theta_80_is_not_a_landing():
    up = th(79.6, 79.9, 79.8, 79.7, 79.9, 79.8)  # the 11-29 θ80 release: the old watcher's judge died there
    assert not due("off", up, False, None)


def test_a_held_check_at_pose_0_is_due_and_held_away_is_not():
    assert due("on", HOME_TH + 0.3, False, None)
    assert due("stopped", HOME_TH - 0.4, False, None)
    assert not due("on", th(20, 16, 16, 16, 16, 16), False, None)  # held away from pose 0


def test_busy_or_not_at_rest_is_not_due():
    assert not due("on", HOME_TH, True, None)  # a run, a ramp, a script or a board record: the legs are not at rest
    assert not due("on", th(15.0, 16, 16, 16, 16, 16), False, None)  # outside HOME_TOL (0.5°)


def test_theta_is_the_crank_map_inverse():
    theta = lambda q: to_target("crank", np.degrees(q))  # the monitor's expression
    assert np.allclose(theta(np.zeros(6)), REST_DEG)  # calibrated zero is pose 0: θ REST_DEG on every leg
    t = theta(np.radians([3.0, -2.0, 1.0, 0.0, 0.5, -0.5]))
    assert np.allclose(t[0], 16.0 - 3.0) and np.allclose(t[1], 16.0 - 2.0)  # even legs: 16 − q; odd legs: 16 + q


class _Machine:
    def __init__(self, q=None, state="off", fail: str | None = None):
        self.q, self.state, self.fail = np.zeros(6) if q is None else q, state, fail

    def status(self):
        if self.fail:
            raise RuntimeError(self.fail)
        return SimpleNamespace(state=self.state, q=np.asarray(self.q, float), fault="")


def test_a_still_pairs_each_frame_with_the_reads_at_its_exposure(monkeypatch):
    """acquire's crank angles come from the stamped reads at (arrival − tau), not from a poll's sample (ReadFeed stands in here)."""
    asked = []

    class Reads:
        def start(self):
            pass

        def stop(self):
            pass

        def feed_once(self):
            pass

        def at(self, ts):
            asked.extend(np.asarray(ts, float).tolist())
            return np.full((len(ts), 6), 0.1), np.zeros((len(ts), 6))

    ids = list(range(20))
    px = [[10.0 + i, 20.0 + i] for i in ids]
    dets = [{"seq": k, "mono": 1.0 + 0.1 * k, "wall": 0.0, "ids": ids, "px": px} for k in range(1, 9)]
    monkeypatch.setattr(va, "machine_feed", lambda session: Reads())
    monkeypatch.setattr(va.camdfeed, "head", lambda: 0)
    monkeypatch.setattr(va.camdfeed, "detections", lambda since, wait=0.0: {"head": 8, "gap": 0, "dets": dets})
    st = va.acquire(_live(), tau=0.03)
    assert st["frames"] == 8 and np.allclose(st["q"], 0.1)
    assert np.allclose(sorted(asked), sorted(d["mono"] - 0.03 for d in dets))


def _live(q=None, state="off", fail: str | None = None, mode="hold"):
    session = SimpleNamespace(machine=_Machine(q, state, fail), calib=SimpleNamespace(zero_error=np.zeros(6)), mode=mode, applied=SimpleNamespace(geom=None))
    return SimpleNamespace(session=session, crank=None)


class _Call:
    def __init__(self, value=None, error: str | None = None):
        self.value, self.error = value, error

    def result(self):
        if self.error:
            raise RuntimeError(self.error)
        return self.value


class _Worker:
    """Answers `judge` with a fixed verdict (the child's judge, the same keys), or fails the way the FK does (`fail`)."""

    def __init__(self, e_deg, rms_px=0.2, bad=None, fail: str | None = None):
        self.v = {"e_deg": list(e_deg), "rms_px": rms_px, "corners": 40, "bad": [] if bad is None else bad, "q_rad": [0.0] * 6, "mono": 1.0}
        self.fail = fail

    def call(self, name, *args):
        return _Call(error=self.fail) if self.fail else _Call(dict(self.v))

    def close(self):
        pass


STILL = {"q": [0.0] * 6, "ids": list(range(20)), "px": [[0.0, 0.0]] * 20, "mono": 1.0, "frames": 8}
SKIP_LEG2 = [0.0, 0.0, 1.125, 0.0, 0.0, 0.0]  # a whole stage-1 tooth on leg 2


def _monitor(tmp_path, live, worker, apply=False):
    mon = SkipMonitor(live, {}, store_path="calib.json", log_dir=tmp_path, worker=worker)
    mon.acquire = lambda frames=sm.FRAMES: dict(STILL)  # both stills: the same still (not moved between them)
    mon.set(apply=apply)
    return mon


def _rows(tmp_path):
    return [json.loads(ln) for ln in (tmp_path / sm.LOG).read_text().splitlines()]


def test_two_agreeing_stills_are_logged_and_without_apply_nothing_waits(tmp_path):
    mon = _monitor(tmp_path, _live(), _Worker(SKIP_LEG2, bad=[2]), apply=False)
    assert mon.check("off").action == "apply"
    assert mon.last is not None and mon.last["action"] == "apply" and mon.pending is None
    assert _rows(tmp_path)[-1]["legs"] == [2] and _rows(tmp_path)[-1]["verdicts"] == {"id3": "SKIPPED +1 stage-1 tooth"}


def test_with_apply_armed_the_agreeing_skip_waits_as_pending_and_nothing_is_written(tmp_path, monkeypatch):
    mon = _monitor(tmp_path, _live(), _Worker(SKIP_LEG2, bad=[2]), apply=True)
    mon.check("off")
    assert mon.last is not None and mon.last["action"] == "pending"
    assert mon.pending is not None and mon.pending.legs == (2,)
    assert abs(mon.pending.corrections[2] - 1.125) < 1e-9  # the whole-tooth correction (skiprule.correction), not the raw reading
    assert mon.snapshot()["pending"]["legs"] == (2,) and mon.snapshot()["pending"]["corrections"] == {"2": 1.125}


def test_a_new_check_replaces_the_pending_skip(tmp_path):
    mon = _monitor(tmp_path, _live(), _Worker(SKIP_LEG2, bad=[2]), apply=True)
    mon.check("off")
    assert mon.pending is not None
    mon.worker = _Worker([0.0] * 6)  # now every leg is within LIMIT: nothing to pend
    mon.check("off")
    assert mon.pending is None


def test_a_judge_that_fails_is_not_judged_and_is_logged(tmp_path):
    """The 11-29 case: an FK non-convergence killed the old watcher. Here the child's judge raises: the check is `not_judged`, logged."""
    mon = _monitor(tmp_path, _live(), _Worker([0.0] * 6, fail="FK did not converge (θ80 release)"), apply=True)
    d = mon.check("off")
    assert d.action == "not_judged" and "FK did not converge" in d.reason
    assert mon.last is not None and mon.last["action"] == "not_judged" and mon.pending is None
    assert _rows(tmp_path)[-1]["action"] == "not_judged"


def test_camd_down_during_a_still_is_not_judged_either(tmp_path):
    mon = _monitor(tmp_path, _live(), _Worker(SKIP_LEG2, bad=[2]))

    def down(frames=sm.FRAMES):
        raise RuntimeError("camd /frame: 503")

    mon.acquire = down
    assert mon.check("off").action == "not_judged"


def test_the_thread_survives_a_status_that_raises(tmp_path):
    mon = _monitor(tmp_path, _live(fail="status broke"), _Worker(SKIP_LEG2, bad=[2]))
    mon.set(on=True)
    mon.start()
    time.sleep(0.5)
    try:
        assert mon.thread is not None and mon.thread.is_alive()  # the thread survives its own errors
        assert mon.error and "status broke" in mon.error
    finally:
        mon.stop()
        assert mon.thread is not None
        mon.thread.join(2.0)
    assert not mon.thread.is_alive()


def test_verb_arms_on_a_crank_rig_and_refuses_elsewhere(tmp_path):
    live = SimpleNamespace(skip=None)
    try:
        sm.verb(live, {"on": True})
    except ValueError as e:
        assert "crank-level" in str(e)
    else:
        raise AssertionError("a platform rig must refuse calrun.skip.watch")
    live.skip = SkipMonitor(live, {}, log_dir=tmp_path, worker=_Worker([0.0] * 6))
    snap = sm.verb(live, {"on": True, "apply": True})
    assert snap["on"] is True and snap["apply"] is True
    assert sm.verb(live, {"on": False})["apply"] is False


def test_a_proposal_carries_its_evidence(tmp_path, monkeypatch):
    """Every pending skip says how weak the tooth match is: p_chance = 2·tol/tooth (0.80 today), σ and its source, the residual, the rms."""
    mon = _monitor(tmp_path, _live(), _Worker(SKIP_LEG2, bad=[2]), apply=True)
    mon.check("off")
    assert mon.pending is not None and mon.last is not None
    ev = mon.pending.evidence
    assert abs(ev["p_chance"] - 0.8) < 1e-9 and ev["sigma_deg"] == 0.16 and abs(ev["tol_deg"] - 0.45) < 1e-9
    assert "38-still" in ev["sigma_source"] and ev["residual_deg"][2] == 1.125
    assert _rows(tmp_path)[-1]["evidence"]["p_chance"] == 0.8 and mon.last["action"] == "pending"


def test_a_common_mode_is_logged_as_global_error_and_never_proposed(tmp_path, monkeypatch):
    e = [2.36, 3.04, -3.51, -6.49, 8.97, -2.95]
    mon = _monitor(tmp_path, _live(), _Worker(e, bad=[0, 1, 2, 3, 4, 5]), apply=True)
    assert mon.check("off").action == "global_error"
    assert mon.pending is None and mon.last is not None and mon.last["action"] == "global_error"


class _CountingJudge:
    """A judge child that counts its closes (stop() closes only an own one)."""

    def __init__(self):
        self.closed = 0

    def close(self):
        self.closed += 1


def _blocking_monitor(tmp_path, entered, hold, worker):
    """A monitor on, whose thread blocks inside the machine's status() until `hold` is set (`entered` says it is there)."""

    def status():
        entered.set()
        hold.wait(5)
        return None  # (the check then fails on it: the watcher lives)

    live = SimpleNamespace(session=SimpleNamespace(machine=SimpleNamespace(status=status)))
    mon = SkipMonitor(live, {}, store_path="calib.json", log_dir=tmp_path, worker=worker)
    mon.set(on=True)
    return mon


def test_stop_joins_the_thread_before_its_own_judge_closes(tmp_path):
    entered, hold, seen = threading.Event(), threading.Event(), []
    mon = _blocking_monitor(tmp_path, entered, hold, None)  # no worker given: the monitor's own

    class _Own(_CountingJudge):
        def close(self):
            seen.append(mon.thread is not None and mon.thread.is_alive())
            super().close()

    own = _Own()
    mon.worker = own
    mon.start()
    assert entered.wait(5)
    threading.Timer(0.2, hold.set).start()  # the thread leaves status() shortly after the stop asks
    assert mon.stop() is True
    assert seen == [False] and own.closed == 1


def test_a_stop_that_times_out_keeps_its_own_judge_open(tmp_path, monkeypatch):
    monkeypatch.setattr(stopthread, "STOP_S", 0.05)
    entered, hold = threading.Event(), threading.Event()
    own = _CountingJudge()
    mon = _blocking_monitor(tmp_path, entered, hold, None)
    mon.worker = own
    mon.start()
    assert entered.wait(5)
    try:
        assert mon.stop() is False  # the thread is still inside status()
        assert own.closed == 0 and not mon.ended()
    finally:
        hold.set()
        assert mon.thread is not None
        mon.thread.join(5)
    assert mon.stop() is True and own.closed == 1


def test_an_injected_judge_is_not_closed_by_stop(tmp_path):
    judge = _CountingJudge()
    mon = SkipMonitor(SimpleNamespace(), {}, store_path="calib.json", log_dir=tmp_path, worker=judge)
    mon.start()
    mon.stop()
    assert judge.closed == 0
