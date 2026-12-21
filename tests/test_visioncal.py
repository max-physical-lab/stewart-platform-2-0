"""host/camera/visioncal.py: one measurement is one row, never an exception: judged (per leg true − read, its rms, rms_px, trusted), or why not (no
board model, the board not detected, the plate moved, camd down). Live measures on its own thread; a measure() asks for one; the verb answers
the snapshot (the rows after `since`). camd and the judge child are faked (no camera, no mujoco here)."""

import json
import math
import threading
import time
from contextlib import contextmanager
from types import SimpleNamespace

import numpy as np
import pytest

from host.base import stopthread
from host.served import realturn
from host.calrun import calhandlers, zerocheck
from host.camera import visioncal, visionwork, visionzero
from host.cal.calstore import CalStore
from host.camera.visioncal import VisionCal
from host.link import wire
from host.rules.applied import TAU_NOMINAL
from space.scene import home_pose
from tests.livestub import host_stub, live_stub, resting_machine, session_stub


def _live() -> SimpleNamespace:
    """The served live as VisionCal reads it: applied_geom takes session.applied.geom (None: the store's board model judges)."""
    return live_stub(session=session_stub(host=host_stub(), applied=SimpleNamespace(geom=None)))


def _tripping(monkeypatch, store, **fields) -> tuple:
    """(live, its holds): a served session whose stream trips leg 2 (36°) while something drives (the camera's word stands, no gravity window;
    host/calrun/slipguard.py)."""
    monkeypatch.setattr(visioncal, "VisionStream", FakeStream)
    monkeypatch.setattr(FakeStream, "E", (0.1, 0.0, 36.0, 0.2, 0.0, 0.0))
    machine = resting_machine(zeros_unverified=None, zeros_injected=None)
    session = session_stub(
        applied=SimpleNamespace(geom=None),
        machine=machine,
        calib_path=str(store),
        geom=None,
        host=host_stub(mode=None),
        **fields,
    )
    held: list = []
    return live_stub(session=session, hold=held.append), held


class Judge:
    def __init__(self, e=(0.1, -0.2, 0.0, 0.3, 0.0, -0.1), rms_px=0.6):
        self.e, self.rms_px, self.calls = e, rms_px, 0

    def call(self, name, still, geom=None):
        self.calls += 1
        return SimpleNamespace(
            result=lambda: {
                "e_deg": list(self.e),
                "rms_px": self.rms_px,
                "corners": len(still["ids"]),
                "bad": [],
                "q_rad": still["q"],
                "mono": still["mono"],
            }
        )

    def close(self):
        pass


@pytest.fixture
def store(tmp_path):
    p = tmp_path / "calibration.json"
    p.write_text(json.dumps({"version": 1, "rev": 1, "board": {"model": {"cam": [0] * 6}}}))
    assert CalStore(p).read()["board"]["model"]  # (the store reads it back)
    return p


STILL = {"q": [0.1] * 6, "ids": list(range(40)), "px": [[0, 0]] * 40, "mono": 1.0, "frames": 8}


def test_a_judged_row(tmp_path, store, monkeypatch):
    monkeypatch.setattr(visioncal, "acquire", lambda live, **kw: STILL)
    vc = VisionCal(_live(), {}, store_path=str(store), log_dir=tmp_path, worker=Judge())
    r = vc.one()
    assert r["ok"] and r["why"] is None and r["corners"] == 40 and r["trusted"] and r["rms_px"] == 0.6
    assert r["rms_deg"] == pytest.approx(float(np.sqrt(np.mean(np.square([0.1, -0.2, 0, 0.3, 0, -0.1])))), abs=1e-4)


@pytest.mark.parametrize(
    "still, why",
    [
        ({"seen": False, "corners": 0, "paired": 0}, "neither the board nor the plate's stickers detected"),
        (
            {"seen": True, "corners": 0, "sticker_corners": 8, "paired": 40},
            "too few corners for a still (peak 0 board corners, 8 sticker corners; need 12 from one target). "
            "Check lighting and visibility.",
        ),
        (
            {"seen": True, "corners": 0, "sticker_corners": 36, "paired": 41},
            "no stable sequence of paired frames (peak 0 board corners, 36 sticker corners). "
            "Retry with the plate still and the same corners visible.",
        ),
        ({"seen": True, "corners": 76, "paired": 0}, visioncal.no_still({"seen": True, "paired": 0})),
    ],
)
def test_no_still_says_why(tmp_path, store, monkeypatch, still, why):
    monkeypatch.setattr(visioncal, "acquire", lambda live, **kw: still)
    r = VisionCal(_live(), {}, store_path=str(store), log_dir=tmp_path, worker=Judge()).one()
    assert not r["ok"] and r["why"] == why and r["corners"] == still["corners"]
    assert r["sticker_corners"] == still.get("sticker_corners", 0)


def test_no_board_model_and_camd_down(tmp_path, store, monkeypatch):
    bare = tmp_path / "bare.json"
    bare.write_text(json.dumps({"version": 1, "rev": 1}))
    r = VisionCal(_live(), {}, store_path=str(bare), log_dir=tmp_path, worker=Judge()).one()
    assert not r["ok"] and "no vision model" in r["why"]

    def down(live, **kw):
        raise RuntimeError("camd /frame: 502")

    monkeypatch.setattr(visioncal, "acquire", down)
    r = VisionCal(_live(), {}, store_path=str(store), log_dir=tmp_path, worker=Judge()).one()
    assert not r["ok"] and r["why"] == "RuntimeError: camd /frame: 502"


def test_untrusted_still(tmp_path, store, monkeypatch):
    monkeypatch.setattr(visioncal, "acquire", lambda live, **kw: STILL)
    r = VisionCal(_live(), {}, store_path=str(store), log_dir=tmp_path, worker=Judge(rms_px=5.0)).one()
    assert r["ok"] and not r["trusted"]


def until(cond, s=5.0):
    t = time.monotonic() + s
    while not cond():
        assert time.monotonic() < t
        time.sleep(0.01)


class FakeStream:
    """host/camera/visionstream.py's stand-in: a row every 20 ms while started (its own thread), as the stream would emit."""

    instances: list = []
    E = (0.0,) * 6  # each row's e_deg

    def __init__(self, *, on_row, **kw):
        self.on_row, self.stopped, self.error, self.counts = on_row, False, None, {"rows": 0}
        self.reads = SimpleNamespace(
            error=None
        )  # (the real VisionStream always has its reads: the verb reports their error)
        self._stop = threading.Event()
        FakeStream.instances.append(self)

    def start(self):
        def run():
            while not self._stop.wait(0.02):
                self.on_row(
                    {
                        "at": time.time(),
                        "mono": time.monotonic(),
                        "ok": True,
                        "e_deg": list(FakeStream.E),
                        "trusted": True,
                        "rms_px": 0.3,
                    }
                )

        threading.Thread(target=run, daemon=True).start()

    def stop(self):  # (the real stream's stop(): True once its thread has ended)
        self._stop.set()
        self.stopped = True
        return True

    def ended(self):
        return self.stopped


def test_live_streams_rows_and_the_verb(tmp_path, store, monkeypatch):
    monkeypatch.setattr(visioncal, "acquire", lambda live, **kw: STILL)
    monkeypatch.setattr(visioncal, "VisionStream", FakeStream)
    j = Judge()
    vc = VisionCal(_live(), {}, store_path=str(store), log_dir=tmp_path, worker=j)
    live = live_stub(vision=vc)
    vc.start()
    try:
        assert (
            not vc.on and vc.stream is not None
        )  # the stream from the start (the slip guard reads its rows, #374); Live off keeps none
        time.sleep(0.1)
        assert len(vc.rows) == 0
        snap = visioncal.verb(live, {"type": "cal", "action": "vision.measure"})
        assert snap["live"] is False
        until(lambda: len(vc.rows) == 1 and not vc.busy)
        time.sleep(0.3)
        assert len(vc.rows) == 1  # Off: one measurement per ask
        visioncal.verb(live, {"type": "cal", "action": "vision.live", "on": True})
        until(lambda: len(vc.rows) >= 4)
        since = vc.rows[1]["at"]
        visioncal.verb(live, {"type": "cal", "action": "vision.live", "on": False})
        n = len(vc.rows)
        time.sleep(0.1)
        assert (
            len(vc.rows) == n and not FakeStream.instances[-1].stopped and vc.stream is not None
        )  # (the guard's stream runs on, nothing kept)
        snap = visioncal.verb(live, {"type": "cal", "action": "vision", "since": since})
        assert snap["live"] is False and all(r["at"] > since for r in snap["rows"]) and snap["last"] == vc.rows[-1]
    finally:
        vc.stop()
    logged = [json.loads(x) for x in (tmp_path / visioncal.LOG).read_text().splitlines()]
    assert len(logged) >= len(vc.rows) - 1 and logged[0]["ok"]


def test_a_machine_without_one_refuses():
    with pytest.raises(ValueError, match="no vision calibration"):
        visioncal.verb(SimpleNamespace(vision=None), {"type": "cal", "action": "vision"})


def test_the_hub_opens_on_the_stores_camera_latency_and_says_when_none_is_measured(tmp_path, store):
    """τ is the camera's and the machine's, not the hub process's: the lamp's measurement (the one writer) is the next hub's."""
    unmeasured = VisionCal(_live(), {}, store_path=str(store), log_dir=tmp_path)
    assert unmeasured.tau[0] == TAU_NOMINAL and math.isnan(unmeasured.tau[1])
    doc = json.loads(store.read_text())
    store.write_text(json.dumps(doc | {"latency": {"tau_use": 0.0593, "sd": 0.002, "method": "lamp"}}))
    assert VisionCal(_live(), {}, store_path=str(store), log_dir=tmp_path).tau == (0.0593, 0.002)


class _CountingJudge(Judge):
    def __init__(self):
        super().__init__()
        self.closed = 0

    def close(self):
        self.closed += 1


class _SlowWake(threading.Event):
    """set() wakes the waiter and then holds the caller: a waiter that reads state the caller sets after set() sees it unset."""

    def set(self):
        super().set()
        time.sleep(0.2)


def test_calibrate_arms_the_issuer_and_epoch_before_the_thread_is_woken(store, tmp_path, monkeypatch):
    """Round 19 #222: the job reads who asked and the Stop count when it wakes; both are set before the wake, never after."""
    seen = []

    def calibrate(vc, issuer=None, epoch=None):
        seen.append((issuer, epoch))
        return {"ok": True, "msg": "seen"}

    monkeypatch.setattr(visionzero, "calibrate", calibrate)
    monkeypatch.setattr(zerocheck, "run", lambda vc: {"ok": True, "msg": "no zeros to check"})
    with monkeypatch.context() as slow:  # (only the constructor's wake event is slow; the thread's own waits are not)
        slow.setattr(visioncal.threading, "Event", _SlowWake)
        vc = VisionCal(_live(), {}, store_path=str(store), log_dir=tmp_path, worker=_CountingJudge())
    vc.start()
    vc.calibrate("page-who", "client-7", epoch=7)
    deadline = time.monotonic() + 5
    while not seen and time.monotonic() < deadline:
        time.sleep(0.01)
    vc.stop()
    assert seen == [(("page-who", "client-7"), 7)]


@pytest.mark.parametrize(
    "out, proof",
    [
        (
            {"ok": False, "msg": "the two stills disagree"},
            None,
        ),  # (#1183: a failed Calibrate trusted the zeros and cleared the slip guard's refusal)
        ({"ok": True, "msg": "re-zeroed", "by": "board", "near": True}, None),  # (trusted by its own commit)
        (
            {"ok": True, "msg": "re-zeroed", "by": "stickers", "near": True},
            None,
        ),  # (#1030: near home the stickers judge as the board does)
        (
            {"ok": True, "msg": "whole turns written", "by": "board", "near": False},
            "check",
        ),  # (#1208/#1690: away from home, whole turns only: the check judges, and proves the turns)
    ],
)
def test_a_calibrate_proves_the_zeros_only_when_it_passed_near_home(store, tmp_path, monkeypatch, out, proof):
    """What a Calibrate proves (#1690): one near home that passed is the zeros' proof, trusted by the apply's own commit (no still after it);
    one away from home decides whole turns only, so the zero check runs and proves the turns (the fraction pending near home); one that did not
    pass leaves them as they were and runs no check."""
    seen = []
    monkeypatch.setattr(visionzero, "calibrate", lambda vc, issuer=None, epoch=None: out)
    monkeypatch.setattr(zerocheck, "run", lambda vc: seen.append("check") or {"ok": True, "msg": "turns proven"})
    vc = VisionCal(_live(), {}, store_path=str(store), log_dir=tmp_path, worker=_CountingJudge())
    vc.start()
    try:
        vc.calibrate()
        deadline = time.monotonic() + 5
        while vc.check is None and time.monotonic() < deadline:
            time.sleep(0.01)
    finally:
        vc.stop()
    assert (
        vc.check is not None
        and vc.check["ok"] is (proof is not None or out["ok"])
        and seen == ([] if proof is None else [proof])
    )


def test_a_check_that_raises_is_reported_in_the_check_result(store, tmp_path, monkeypatch):
    """#1690 round 3: _proof runs the zero check after an off-home calibrate. A non-ValueError escaping zerocheck.run (a malformed row past
    plate_of's ValueError catch) must land in the check result the snapshot serves — ok=False, the failure named (rule 13) — not vanish
    with check=None beside an ok calibrate result."""
    monkeypatch.setattr(
        visionzero,
        "calibrate",
        lambda vc, issuer=None, epoch=None: {"ok": True, "msg": "whole turns written", "by": "board", "near": False},
    )

    def boom(_vc):
        raise RuntimeError("plate exploded (test)")

    monkeypatch.setattr(zerocheck, "run", boom)
    vc = VisionCal(_live(), {}, store_path=str(store), log_dir=tmp_path, worker=_CountingJudge())
    vc.start()
    try:
        vc.calibrate()
        deadline = time.monotonic() + 5
        while vc.check is None and time.monotonic() < deadline:
            time.sleep(0.01)
    finally:
        vc.stop()
    assert (
        vc.result is not None and vc.result["ok"] is True
    )  # (the calibrate passed; the failure is the check's, reported there)
    assert vc.check is not None and vc.check["ok"] is False
    assert "RuntimeError" in vc.check["msg"] and "plate exploded (test)" in vc.check["msg"]


def test_stop_joins_the_thread_before_its_own_judge_closes(store, tmp_path, monkeypatch):
    entered, hold, seen = threading.Event(), threading.Event(), []

    def calibrate(vc, issuer=None, epoch=None):  # the thread is inside a job until the test lets it go
        entered.set()
        hold.wait(5)
        return {"ok": True, "msg": "held"}

    monkeypatch.setattr(visionzero, "calibrate", calibrate)
    monkeypatch.setattr(
        zerocheck, "run", lambda vc: {"ok": True, "msg": "no zeros to check"}
    )  # (the job's own check: not under test here)
    vc = VisionCal(_live(), {}, store_path=str(store), log_dir=tmp_path)  # no worker given: its own

    class _Own(_CountingJudge):
        def close(self):
            seen.append(vc.thread.is_alive())
            super().close()

    own = _Own()
    monkeypatch.setattr(
        visionwork, "Worker", lambda spec, rig, idle=None: own
    )  # (the judge the VisionCal builds for itself, and so closes)
    vc.start()
    vc.calibrate()
    assert entered.wait(5)
    threading.Timer(0.2, hold.set).start()
    assert vc.stop() is True
    assert seen == [False] and own.closed == 1


def test_a_stop_that_times_out_keeps_the_stream_and_the_judge_open(store, tmp_path, monkeypatch):
    monkeypatch.setattr(stopthread, "STOP_S", 0.05)
    entered, hold = threading.Event(), threading.Event()

    def calibrate(vc, issuer=None, epoch=None):
        entered.set()
        hold.wait(5)
        return {"ok": True, "msg": "held"}

    monkeypatch.setattr(visionzero, "calibrate", calibrate)
    monkeypatch.setattr(zerocheck, "run", lambda vc: {"ok": True, "msg": "no zeros to check"})
    own = _CountingJudge()
    monkeypatch.setattr(visionwork, "Worker", lambda spec, rig, idle=None: own)
    vc = VisionCal(_live(), {}, store_path=str(store), log_dir=tmp_path)
    vc.start()
    vc.calibrate()
    assert entered.wait(5)
    try:
        assert vc.stop() is False
        assert own.closed == 0 and not vc.ended()
    finally:
        hold.set()
        vc.thread.join(5)
    assert vc.stop() is True and own.closed == 1


def test_an_injected_judge_is_not_closed_by_stop(store, tmp_path):
    judge = _CountingJudge()
    vc = VisionCal(_live(), {}, store_path=str(store), log_dir=tmp_path, worker=judge)
    vc.start()
    vc.stop()
    assert judge.closed == 0


def test_a_stop_during_the_stills_writes_no_re_zero(store, tmp_path, monkeypatch):
    still = {
        "e_deg": [5.0, 0.0, 0.0, 0.0, 0.0, 0.0],
        "read_deg": [0.0] * 6,
        "ok": True,
        "trusted": True,
        "plate": home_pose().tolist(),
    }  # (near home)
    monkeypatch.setattr(visionzero, "trusted_still", lambda vc, label: dict(still))
    zeros = []
    monkeypatch.setattr(visionzero.calwrites, "zero_from_truth", lambda *a, **k: zeros.append(a))
    machine = SimpleNamespace(
        status=lambda: SimpleNamespace(q=[0.0] * 6)
    )  # (every leg reads: no wait before the stills)
    calib = SimpleNamespace(rev=1, legmap=(0, 1, 2, 3, 4, 5), sign=(1,) * 6, turns=(0,) * 6, zero=(0.0,) * 6)
    session = session_stub(
        calib=calib, turns=realturn.Turns(), machine=machine, host=host_stub(), clock=SimpleNamespace(now=lambda: 0.0)
    )
    live = live_stub(session=session, stops=None)  # (no Stop admission)
    vc = VisionCal(live, {}, store_path=str(store), log_dir=tmp_path, worker=Judge())
    assert vc.stop() is True  # (the thread never ran: the stop flag is set)
    out = visionzero.calibrate(vc)
    assert out["ok"] is False and "nothing was written" in out["msg"] and zeros == []


def test_live_off_still_guards_a_slipped_leg_holds_turns_follow_off_and_logs_only_the_trip(
    tmp_path, store, monkeypatch
):
    """#374 review: the page's Live off must not turn the slip guard off (B3), nor may the always-on stream fill the log (B4: 430 B a row,
    10.6 rows/s); a trip turns Follow off, which would trim the loose crank back (B2)."""
    live, held = _tripping(monkeypatch, store)
    vc = VisionCal(live, {}, store_path=str(store), log_dir=tmp_path, worker=Judge())
    vc.follow.on = True
    vc.start()
    try:
        until(lambda: held and not vc.follow.on)  # (the stream thread holds, then turns Follow off: waited for both)
        assert (
            "legs [2]" in held[0] and "legs [2] slipped" in live.session.machine.zeros_unverified and not vc.follow.on
        )  # (held first, #1120)
        assert len(vc.rows) == 0 and vc.snapshot()["slip"]["legs"] == [2]
        time.sleep(0.1)
        logged = [json.loads(x) for x in (tmp_path / visioncal.LOG).read_text().splitlines()]
        assert len(held) == 1 and len(logged) == 1 and logged[0]["e_deg"][2] == 36.0  # (the trip's row only)
    finally:
        vc.stop()


def test_after_a_trip_a_failed_sticker_calibrate_leaves_enable_refused(tmp_path, monkeypatch):
    """#1183 end to end: the slip guard trips (a leg held, the zeros refused); a Calibrate on the stickers that does not pass (its stills disagree)
    must not trust the zeros nor clear the trip's refusal: Enable stays refused (the old code trusted them after any Calibrate)."""
    from host.machine.machine import zeros_refusal
    from tests.calfixtures import write_cal_file

    store = write_cal_file(
        tmp_path, monkeypatch
    )  # (a whole calibration: the trip's marker and a trust are real writes to it)
    monkeypatch.setattr(
        visionzero,
        "calibrate",
        lambda vc, issuer=None, epoch=None: {"ok": False, "msg": "the two stills disagree by 3.10°", "by": "stickers"},
    )
    live, held = _tripping(monkeypatch, store, calib=SimpleNamespace(rev=-1))
    vc, machine = VisionCal(live, {}, store_path=str(store), log_dir=tmp_path, worker=Judge()), live.session.machine
    vc.start()
    try:
        until(lambda: held and machine.zeros_unverified is not None)
        FakeStream.E = (0.0,) * 6  # (the stream reads healthy again: nothing trips while the Calibrate runs)
        refusal = machine.zeros_unverified
        vc.calibrate()
        until(lambda: vc.check is not None)
    finally:
        vc.stop()
    assert (
        (vc.check or {}).get("ok") is False
        and machine.zeros_unverified == refusal
        and zeros_refusal(refusal, machine.zeros_injected)
    )
    assert CalStore(store).read().get("zeros", {}).get("state") != "trusted"


def test_with_live_on_a_trip_row_is_logged_once_and_live_after_stop_makes_no_stream(tmp_path, store, monkeypatch):
    """#374 review r2/r3: the trip's row is kept once when Live keeps rows anyway; Live off or on after the session's stop() builds nothing
    (a stream started then would outlive the session it judges)."""
    live, held = _tripping(monkeypatch, store)
    vc = VisionCal(live, {}, store_path=str(store), log_dir=tmp_path, worker=Judge())
    vc.set_live(True)
    until(lambda: held)
    vc.set_live(False)
    logged = [json.loads(x) for x in (tmp_path / visioncal.LOG).read_text().splitlines()]
    assert len({r["at"] for r in logged}) == len(logged)  # (no row twice)
    assert vc.stop() and vc.stream is None
    vc.set_live(False)
    assert vc.stream is None
    vc.set_live(True)
    assert vc.stream is None


def test_a_job_that_raises_leaves_the_thread_running(tmp_path, store, monkeypatch):
    """#430: an exception no job catches ended the thread, and every later zero check was never run (Enable refused until a restart)."""
    ran = []

    def check(vc):
        ran.append(1)
        if len(ran) == 1:
            raise RecursionError("a bug in the check")
        return {"ok": True}

    monkeypatch.setattr(zerocheck, "run", check)
    vc = VisionCal(_live(), {}, store_path=str(store), log_dir=tmp_path, worker=Judge())
    vc.thread.start()  # (the thread alone: no stream, no warm-up)
    try:
        vc.check_zeros(0)
        until(lambda: len(ran) == 1 and not vc.busy)
        assert vc.check is not None and not vc.check["ok"] and "a bug in the check" in vc.check["msg"]
        vc.check_zeros(0)
        until(lambda: len(ran) == 2 and vc.check is not None)
        assert vc.thread.is_alive() and vc.snapshot()["check"]["ok"] is True  # (the outcome is kept: #432)
    finally:
        vc.stop()


@pytest.mark.parametrize("outcome", ["completed", "capture_failed", "manual_change", "profile_busy"])
def test_calibration_lights_the_plate_and_restores_its_setting(tmp_path, store, monkeypatch, outcome):
    writes, profiles = [], []
    level = 150

    def lamp(value):
        nonlocal level
        if value != wire.LIGHT_QUERY:
            writes.append(value)
            level = value
        return wire.LightState(level)

    def capture(*_args):
        assert level == wire.LIGHT_LEVEL_MAX
        assert profiles == ["calibration"]
        if outcome == "manual_change":
            visioncal.light.set_level(live.session.machine, 0.4)
        if outcome == "capture_failed":
            raise ValueError("no still")
        return {"ok": False, "msg": "fixture finished without writing zeros"}

    def profile(action, *, name):
        assert action == "profile"
        profiles.append(name)
        return {"ok": outcome != "profile_busy", "msg": "camera is busy"}

    monkeypatch.setattr(visioncal.camdctl, "camd_control", profile)
    monkeypatch.setattr(visionzero, "calibrate", capture)
    live = live_stub(session=session_stub(machine=resting_machine(light=lamp), host=host_stub()))
    vc = VisionCal(live, {}, store_path=str(store), log_dir=tmp_path, worker=Judge(), calibration_light=True)
    vc.calibrate()
    vc.thread.start()
    try:
        until(lambda: not vc.busy)
        assert writes == [wire.LIGHT_LEVEL_MAX, 400 if outcome == "manual_change" else 150]
        assert profiles == (["calibration"] if outcome == "profile_busy" else ["calibration", "board"])
        assert vc.result is not None and not vc.result["ok"]
        if outcome == "capture_failed":
            assert "no still" in vc.result["msg"]
        if outcome == "profile_busy":
            assert "camera is busy" in vc.result["msg"]
    finally:
        vc.stop()


@pytest.mark.parametrize("ending", ["home", "proof_lost", "session_swap", "shutdown"])
def test_recovery_lighting_follows_the_whole_turn_proof(tmp_path, store, monkeypatch, ending):
    history = []
    machine = resting_machine(admits_turns_proven=True, zeros_unverified="camera must check the zeros")
    session = session_stub(machine=machine, host=host_stub())
    live = live_stub(session=session)

    @contextmanager
    def lamp(seen_machine):
        assert seen_machine is machine
        history.append("bright")
        yield
        history.append("restore lamp")

    @contextmanager
    def profile():
        history.append("calibration exposure")
        yield
        history.append("restore exposure")

    def check(_vc):
        if not machine.turns_proven:
            machine.prove_turns(True, machine.turns_epoch)
            return {"ok": False, "msg": "whole turns confirmed, return to Home"}
        machine.end_turns_proven()
        return {"ok": True, "msg": "Home verified"}

    monkeypatch.setattr(visioncal.light, "for_calibration", lamp)
    monkeypatch.setattr(visioncal.camdctl, "calibration_profile", profile)
    monkeypatch.setattr(zerocheck, "run", check)
    vc = VisionCal(live, {}, store_path=str(store), log_dir=tmp_path, worker=Judge(), calibration_light=True)
    vc.check_zeros(0)
    vc.thread.start()
    try:
        until(lambda: not vc.busy)
        assert machine.turns_proven and history == ["bright", "calibration exposure"]
        if ending == "home":
            vc.check_zeros(0)
            until(lambda: not vc.busy)
        elif ending == "proof_lost":
            machine.end_turns_proven()
        elif ending == "session_swap":
            live.session = session_stub(host=host_stub())
        if ending != "shutdown":
            until(lambda: len(history) == 4)
    finally:
        vc.stop()
    assert history == ["bright", "calibration exposure", "restore exposure", "restore lamp"]


def test_vision_check_reserves_the_job_without_moving_or_rezeroing(tmp_path, store, monkeypatch):
    """#1132, #1238: the accepted check owns the slot before the thread wakes. No previous pass leaks."""
    replies, jobs = [], []
    live = live_stub(_out=replies.append, session=session_stub(machine=resting_machine(), host=host_stub()))
    msg = {"type": "calrun", "action": "vision.check", "id": "check-1"}
    ask = calhandlers.REAL["calrun.vision.check"]
    with pytest.raises(ValueError, match="no camera"):
        ask(live, "page", msg)
    live.vision = vc = VisionCal(live, {}, store_path=str(store), log_dir=tmp_path, worker=Judge())
    vc.check = {"ok": True}
    monkeypatch.setattr(zerocheck, "run", lambda vc: jobs.append("check") or {"ok": False, "msg": "not near home"})
    ask(live, "page", msg)
    assert replies[0]["id"] == "check-1" and replies[0]["data"]["busy"] and replies[0]["data"]["check"] is None
    assert vc.busy
    with pytest.raises(ValueError, match="busy"):
        vc.calibrate()
    vc.thread.start()
    try:
        until(lambda: not vc.busy)
        assert jobs == ["check"] and vc.result is None
        assert vc.check is not None and not vc.check["ok"] and vc.check["msg"] == "not near home"
    finally:
        vc.stop()
    with pytest.raises(ValueError, match="stopping"):
        ask(live, "page", msg)
