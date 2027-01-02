"""A camera that breaks while somebody holds it (#1970): the subscription is dead for its holders and gone with the last hold, the mode that drove on it is
levelled and its trial ended by the watchdog (host/served/realwatch.py), so
the next look or run opens a new one. The camd is the fake socket of tests/test_camera_hold.py, which has the subscription's own life; what takes the
place of such a trial: tests/test_camera_replaced.py."""

from __future__ import annotations

import threading
import time
from dataclasses import replace
from queue import SimpleQueue
from types import SimpleNamespace
from typing import Any, cast

import numpy as np
import pytest

from control.estimator import ball_accel
from kin.crank import ZERO
from hwc.serve.machine import runner as runner_module
from hwc.motor.rate import HOST_HZ
from host.safety.trialmeter import Meter, Trial
from host.served import realmodes, realsensor, realwatch
from host.served.realsensor import RealSensor
from hwc.serve.machine.live import WATCH_HZ
from hwc.serve.machine.modes import Hold as HoldMode
from host.session.host import Host
from host.session.modes import LOST, Balance
from tests.ballbench import Bench
from tests.livestub import host_stub, real_live, rt_runner_stub, runner_stub, session_stub, started
from tests.manualclock import ManualClock
from tests.test_camera_hold import WAIT_S, Camd, lazy, ticked, until
from tests.waiting import holds_within
from vision import remote
from vision.camd_uds import HB_S


class Balancing(Balance):
    """A Balance already level, counting its pictures."""

    def __init__(self):
        super().__init__(lambda t, est: np.zeros(6), 0.4, 20.0, cast(Any, None))
        self.levelled = True
        self.seen = 0

    def frame(self, f, host) -> None:
        self.seen += 1

    def pose(self, t, host) -> np.ndarray:
        return np.zeros(6)


def watching(runner, emit=lambda m: None):
    live: Any = real_live(None, emit)
    live.session = session_stub(host=runner.host, runner=runner)
    live.spec = SimpleNamespace(kind="emu")
    runner.host.power = "on"
    return live


def tick(rs: RealSensor, mode: Any) -> tuple[Any, list, Any]:
    """(the runner, its log's rows, one pass of its camera poll): the tick's part of the camera (realsensor.poll_sensor) over a host in `mode`."""
    rows: list = []
    host = host_stub(mode=mode, setpoint=None)
    host.frame = lambda f: host.mode.frame and host.mode.frame(f, host)
    runner = runner_stub(host=host, sensor=rs, log=SimpleNamespace(add=lambda kind, **k: rows.append((kind, k))))
    return runner, rows, lambda: realsensor.poll_sensor(runner, rs)


def test_a_run_that_lost_its_camera_never_sees_it_again_and_the_next_look_opens_a_new_one():
    """#1970, REAL 12-25: camd sent nothing for 0.5 s in a ball trial. The trial ended, and every look and Balance after it was refused until the
    hub was started again, with camd up all along."""
    camd, balance = Camd(), Balancing()
    rs = RealSensor(lazy(camd), cast(Any, None), time.monotonic)
    runner, rows, look = tick(rs, balance)
    run = rs.hold()
    assert until(lambda: look() or balance.seen > 3)
    camd.drop()  # (camd itself is up: it answers the next subscriber)
    live = watching(runner)
    assert until(lambda: look() or rows)
    realwatch.watch(live)
    why = "camd closed the socket"
    assert isinstance(runner.host.mode, HoldMode) and rows == [("camera_fault", {"why": why})]
    seen, end = balance.seen, time.monotonic() + 0.2
    runner.host.mode = (
        balance  # (a mode put in while the run still holds the broken view gets nothing from it and is stopped too)
    )
    realwatch.watch(live)
    while time.monotonic() < end:
        look()
    assert isinstance(runner.host.mode, HoldMode) and len(rows) == 1 and balance.seen == seen
    assert rs.state == "dead" and rs.report()["fault"] == why
    reader = rs.hold(run=False)  # (a look meanwhile is told why, at once, and opens nothing beside the run)
    assert rs.wait_ready() == why
    reader.release()
    assert rs.state == "dead" and camd.opened == 1

    run.release()
    look()
    assert rs.state == "idle" and rs.fault is None and rs.report()["fault"] is None and camd.opened == 1
    for opened, by_run in ((2, False), (3, True)):  # the next look, then the next run
        balance = Balancing()
        hold, runner.host.mode = rs.hold(by_run), balance
        assert until(lambda b=balance: look() or b.seen > 0) and rs.wait_ready() is None and rs.fault is None
        hold.release()
        assert camd.opened == opened and rs.state == "idle"
    assert len(rows) == 1
    rs.close()


def test_a_kept_look_lets_go_of_a_camera_that_broke_under_a_run():
    """A reader's hold outlives its look by LINGER_S: on a broken subscription it would keep the next run and the next look off a new one."""
    camd = Camd()
    rs = RealSensor(lazy(camd), cast(Any, None), time.monotonic)
    _, _, look = tick(rs, HoldMode(ZERO))
    rs.linger(rs.hold(run=False))
    run = rs.hold()
    assert until(lambda: ticked(rs))
    camd.drop()
    assert until(lambda: rs.state == "dead") and rs.poll() == []
    look()
    run.release()
    assert rs.state == "idle"
    again = rs.hold()
    assert until(lambda: ticked(rs)) and camd.opened == 2
    again.release()
    rs.close()


def test_the_loss_stops_the_mode_with_a_second_run_waiting_for_the_camera():
    camd, balance = Camd(), Balancing()
    rs = RealSensor(lazy(camd), cast(Any, None), time.monotonic)
    runner, _, look = tick(rs, balance)
    run, following = rs.hold(), rs.hold()
    assert until(lambda: look() or balance.seen > 3)
    camd.drop()
    assert until(lambda: rs.fault is not None)
    look()
    realwatch.watch(watching(runner))
    assert isinstance(runner.host.mode, HoldMode)
    run.release()
    following.release()
    rs.close()


def test_a_broken_subscription_leaves_the_next_one_no_frame_and_no_spot():
    """The next one has a new detector behind it, and has sent nothing yet: it is opening, not live on what the last one left."""
    camd = Camd(silent=1)
    rs = RealSensor(lazy(camd), cast(Any, None), time.monotonic)
    run = rs.hold()
    assert rs.sensor.wait(3)
    rs.still = cast(Any, object())
    camd.drop()
    assert until(lambda: rs.fault is not None)
    run.release()
    assert rs.sensor.update() == []
    again = rs.hold()
    assert until(lambda: rs.sensor.sock is not None) and camd.opened == 2
    assert rs.state == "opening" and rs.still is None
    again.release()
    rs.close()


def test_a_camera_that_breaks_before_its_first_frame_is_dead_not_opening():
    camd = Camd(silent=0)
    rs = RealSensor(lazy(camd), cast(Any, None), time.monotonic)
    run = rs.hold()
    assert until(lambda: rs.sensor.sock is not None) and rs.state == "opening"
    camd.drop()
    assert until(lambda: rs.fault is not None) and rs.state == "dead"
    run.release()
    assert rs.state == "idle"
    rs.close()


@pytest.mark.parametrize("run", [True, False])
def test_a_camera_that_stops_while_no_mode_drives_on_it_is_in_the_log_once(run):
    """A certification's camera, or a look's (its hold outlives it, and the tick lets go of it): the log has the reason, once for each loss."""
    camd = Camd()
    rs = RealSensor(lazy(camd), cast(Any, None), time.monotonic)
    _, rows, look = tick(rs, HoldMode(ZERO))
    row = ("camera_fault", {"why": "camd closed the socket"})
    for _ in range(2):
        hold = rs.hold(run)
        if not run:
            rs.linger(hold)
        assert until(lambda: look() or rs.state == "live" and rs.told is None) and not rows
        camd.drop()
        assert until(lambda: look() or rows)
        look()
        assert rows == [row] and rs.state == ("dead" if run else "idle")
        rows.clear()
        hold.release()
    rs.close()


def test_a_camd_that_goes_before_a_frame_time_after_time_is_in_the_log_once_and_each_asker_is_told():
    """One that is started again in a loop would fill the log otherwise: the next row comes after a frame."""
    camd = Camd(mute=True)
    rs = RealSensor(lazy(camd), cast(Any, None), time.monotonic)
    _, rows, look = tick(rs, HoldMode(ZERO))
    for _ in range(3):
        hold = rs.hold()
        assert until(lambda: look() or rs.fault is not None)
        look()
        assert rs.wait_ready() == "camd closed the socket"
        hold.release()
    assert camd.opened == 3 and rows == [("camera_fault", {"why": "camd closed the socket"})]
    rs.close()


@pytest.mark.parametrize("run", [True, False])
def test_a_camera_that_is_gone_says_why_at_each_try(run):
    camd = Camd()
    rs = RealSensor(lazy(camd), cast(Any, None), time.monotonic)
    hold = rs.hold(run)
    assert until(lambda: ticked(rs))
    camd.quit()
    assert until(lambda: rs.fault is not None)
    assert rs.wait_ready() == "camd closed the socket"
    hold.release()
    for _ in range(2):
        assert rs.state == "idle" and rs.fault is None
        hold = rs.hold(run)
        assert "FileNotFoundError" in str(rs.wait_ready())
        hold.release()
    rs.close()


@pytest.mark.parametrize("run", [True, False])
def test_a_camera_that_breaks_before_its_first_frame_says_why_at_once(run):
    """camd answers and is gone: the one who waits is told that, not that no frame came within READY_S."""
    camd = Camd(mute=True)
    rs = RealSensor(lazy(camd), cast(Any, None), time.monotonic)
    done = threading.Event()
    ticking = threading.Thread(target=lambda: [rs.poll() or time.sleep(0.001) for _ in iter(done.is_set, True)])
    ticking.start()
    hold, t0 = rs.hold(run), time.monotonic()
    try:
        assert rs.wait_ready() == "camd closed the socket"
        assert time.monotonic() - t0 < realsensor.READY_S / 2
    finally:
        done.set()
        ticking.join()
    hold.release()
    assert rs.state == "idle" and camd.opened == 1
    rs.close()


class UnevenPictures:
    """A held camera. Its next arrival can wake a listener even when the link clock is moved by hand."""

    phase = "live"
    open_error = None
    error: str | None = None

    def __init__(self, clock, frames):
        self.clock, self.frames, self.came = clock, frames, self

    def acquire(self): ...
    def release(self): ...

    def update(self):
        if self.clock.now() >= 35.5 / HOST_HZ:
            self.error = "gone"
        batch = []
        while self.frames and self.frames[0].ready <= self.clock.now():
            batch.append(self.frames.pop(0))
        return batch

    def wait(self, timeout):
        self.clock.sleep(min(timeout, self.frames[0].ready - self.clock.now()) if self.frames else timeout)


def advance_beat(clock, dt, case, i, runner, law):
    period = 1 / HOST_HZ
    if (case, i) == ("restart", 0):
        assert runner.lock.acquire(blocking=False)
        try:
            runner.orders.hold()
            assert runner.machine.client.sent[-1] == "hold"
        finally:
            runner.lock.release()
    clock.sleep(max(dt, 1e-12))  # wall time must advance even for a rounding remainder
    if (case, i) == ("restart", 1):
        clock.sleep(0.3 * period)
        started(runner, law)
    if (case, i) == ("late wake", 0):
        clock.sleep(0.8 * period)
    if (case, i) in (("paused", 3), ("speed up", 0)):
        clock.set_scale(1)


def run_until_camera_breaks(monkeypatch, runner, camera, clock, case, law):
    # Give the test thread the wall wait, including the opportunity to take the machine during it.
    waits: SimpleQueue[float] = SimpleQueue()
    resume = threading.Semaphore(0)
    wait = threading.Event.wait
    live = watching(runner)

    def sleep(event, timeout=None):
        if threading.current_thread() is not runner.thread or timeout is None:
            return wait(event, timeout)
        if camera.fault and not isinstance(runner.host.mode, HoldMode):
            realwatch.watch(live)
        waits.put(timeout)
        if camera.fault:
            return wait(event, timeout)
        assert resume.acquire(timeout=WAIT_S)
        return event.is_set()

    monkeypatch.setattr(threading.Event, "wait", sleep)
    if case == "uneven":
        monkeypatch.setattr(runner_module, "SYNC_HZ", 1 / (10 * WAIT_S))
    if case == "paused":
        clock.pause(True)
    if case == "speed up":
        clock.set_scale(0.0004)
    try:
        with runner.lock:
            runner.start()
            started(runner, law)
        for i in range(60):
            dt = waits.get(timeout=WAIT_S)
            if camera.fault:
                break
            assert 0 < dt <= 0.005
            advance_beat(clock, dt, case, i, runner, law)
            resume.release()
        assert isinstance(runner.host.mode, HoldMode), runner.failed
        assert runner.machine.client.sent[-1] == "hold" and camera.fault == "gone"
        if case == "uneven":
            assert waits.get(timeout=WAIT_S) >= WAIT_S
            at = runner.beat_at
            time.sleep(0.2)
            assert runner.beat_at == at
    finally:
        resume.release()
        runner.stop()


@pytest.mark.parametrize(
    ("case", "beats"),
    [
        ("uneven", [*range(10), *range(12, 37)]),
        ("slow pose", [0, 2.95, *range(4, 37)]),
        ("overload", range(4, 45, 5)),
        ("late wake", [0, 1.8, *range(3, 37)]),
        ("paused", range(37)),
        ("speed up", range(37)),
        ("restart", [0, *np.arange(5.3, 36.5)]),
    ],
)
def test_uneven_pictures_leave_the_balance_stream_on_its_beat_and_a_broken_camera_stops_it(
    monkeypatch, rig_json, case, beats
):
    """Observe order times and which exposures the law has heard, including a pair arriving together and one missing."""
    period = 1 / HOST_HZ
    arrivals = [1.25, 7.2, 15.4, 15.8, 27.3, 32.1]
    exposures = [i / 120 - 0.035 for i in (0, 1, 2, 3, 5, 6)]
    frames = [SimpleNamespace(t=t, ready=k * period) for t, k in zip(exposures, arrivals, strict=True)]
    sent: list[float] = []
    seen: list[float] = []
    clock = ManualClock()

    class Law(Balancing):
        def frame(self, f, host):
            seen.append(f.t)

        def pose(self, t, host):
            if case == "slow pose" and len(sent) == 1:
                clock.sleep(1.95 * period)
            if case == "overload":
                clock.sleep(4 * period)
            return np.array([len(seen), seen[-1] if seen else -1, t, 0, 0, 0])

    camera = RealSensor(UnevenPictures(clock, frames), cast(Any, None), clock)
    host = Host(rig_json)
    runner = rt_runner_stub(host=host, sensor=camera, clock=clock, rate=HOST_HZ)

    def heard(cmd):
        if cmd == "target":
            sent.append(clock.now() / period)
            if case == "uneven":
                clock.sleep((2.25 if len(sent) == 10 else 0.1) * period)

    client = runner.machine.client
    client.on = heard
    run_until_camera_breaks(monkeypatch, runner, camera, clock, case, Law())
    assert sent == pytest.approx(list(beats))
    assert seen == exposures
    for i, (beat, target) in enumerate(zip(sent, client.of("target"), strict=True)):
        cost = 4 if case == "overload" else (1.95 if case == "slow pose" and i == 1 else 0)
        assert target[2] / period == pytest.approx(beat - cost)
        n = sum(k <= beat - cost for k in arrivals)
        assert target[:2] == [n, exposures[n - 1] if n else -1]


def test_a_camd_timeout_tolerates_one_missed_heartbeat_and_reports_a_dead_link_promptly():
    assert remote.DEAD_AFTER_S + 1 / HOST_HZ + 1 / WATCH_HZ <= LOST + 0.1
    assert 2 * HB_S < remote.DEAD_AFTER_S


def blind_trial(rig_json, case, xy=(65.0, 0.0), v=(0.0, 0.0), hold=5000.0, secs=10.0):
    bench = Bench(rig_json, xy=xy, v=v, hold=hold)
    bench.run(0.4)
    h, mode, clock = bench.host, bench.bal, ManualClock(bench.t)
    frame = mode.seen
    assert frame is not None and abs(h.setpoint[3:5]).max() > 1

    def pictures():
        t = clock()
        if case == "broken":
            raise OSError("unplugged")
        if case == "taken off":  # (for 2 s)
            return [replace(frame, t=t, ready=t, xy=None, px=None if t - bench.t < 2.0 else frame.px)]
        if case == "back" and 0.15 <= t - bench.t <= 0.7:
            return [replace(frame, t=t, ready=t, xy=None)]
        if case == "back_late" and t - bench.t >= 0.6:
            return [replace(frame, t=t, ready=t, xy=None)]
        return []

    sensor = RealSensor(SimpleNamespace(update=pictures), bench.cam, clock)
    runner = rt_runner_stub(host=h, clock=clock, sensor=sensor, rate=HOST_HZ)
    h.frame = lambda f: h.mode.frame and h.mode.frame(f, h)
    told: list[dict] = []
    live = watching(runner, told.append)
    started(runner, mode)
    trial = live.trials.trial = Trial("balance", 1.0, bench.t, secs)
    live.trials.mark, live.trials.meter = runner.mark(), Meter(trial, mode.base)
    return bench, live, runner, clock, told


def _interrupt(case, bench, live, runner, h, mode, i):
    """A Stop, or the lease going, while the plate levels: on a non-watch tick, still levelling."""
    if not mode.levelling or not i % (HOST_HZ // WATCH_HZ):
        return
    if case == "stop_late" and h.t - bench.t < 0.55:  # (levelling began at LOST, past the 0.47 s deadline)
        return
    if case not in ("stop", "stop_late", "lease") or live.started_by == 17:  # (the page is gone already)
        return
    assert not mode.levelled
    if case == "lease":
        live.started_by = 17
        realwatch.watch(live)
        assert h.mode is mode, "the plate is put level first, whoever leads"
    else:
        live.hold(stopped=True)
        assert runner.machine.client.sent[-1] == "hold"


def drive_until_hold(bench, live, runner, clock, case):
    """Drive until the watchdog holds; returns when (s from the cut) the plate first levelled."""
    h, mode = bench.host, bench.bal
    levelling_at = None
    for i in range(1, int(3 * HOST_HZ) + 1):
        clock.sleep(1 / HOST_HZ)
        h.t = clock()
        realsensor.poll_sensor(runner, runner.sensor)
        runner.orders.step()
        if i % (HOST_HZ // WATCH_HZ) == 0:
            realwatch.watch(live)
        if mode.levelling and levelling_at is None:
            levelling_at = h.t - bench.t
        if case == "back" and h.t - bench.t <= 0.7:
            assert h.mode is mode and not mode.ending
        _interrupt(case, bench, live, runner, h, mode, i)
        if isinstance(h.mode, HoldMode):
            realwatch.watch(live)
            return levelling_at
    return levelling_at


def check_level_return(case, why, targets, bench):
    if case == "broken":
        assert "unplugged" in why
    else:
        assert "no picture" in why and " s" in why
    assert len(targets) > 1 and np.abs(targets[-1][3:5]).max() < 1.0
    a = [ball_accel(pose, bench.bal.k) for pose in targets]
    assert np.linalg.norm(np.diff(a, axis=0), axis=1).max() * HOST_HZ <= bench.law.w_cap + 1e-7


@pytest.mark.parametrize("case", ["broken", "silent", "back", "stop", "lease", "back_late", "stop_late"])
def test_what_is_sent_after_the_last_picture(rig_json, case):
    """A tilt under a ball off centre. The camera fails, falls silent, or returns briefly."""
    near_centre = case in (
        "back_late",
        "stop_late",
        "stop",
        "lease",
    )  # (return to level takes longer: Stop/lease land inside it)
    bench, live, runner, clock, told = blind_trial(
        rig_json,
        case,
        xy=(10.0, 0.0) if near_centre else (65.0, 0.0),
        secs=0.47 if case == "stop_late" else 10.0,
    )
    levelling_at = drive_until_hold(bench, live, runner, clock, case)
    h, client = bench.host, runner.machine.client
    assert isinstance(h.mode, HoldMode) and h.power == "on" and client.sent[-1] == "hold"
    assert holds_within(lambda: any(m["type"] == "trial" for m in told)), told
    (result,) = [m for m in told if m["type"] == "trial"]
    assert not result["ok"]
    if case in ("stop", "stop_late"):
        assert result["ended"] == "stopped", result
    else:
        check_level_return(case, result["ended"], client.of("target"), bench)
    if case != "back":
        # The estimate is followed to LOST (0.5 s), however far or still the ball: pictures or a Stop after that change nothing.
        assert levelling_at is not None and 0.35 < levelling_at < 0.7, (case, levelling_at)
    runner.orders.step()
    assert client.sent[-1] == "hold"


@pytest.mark.parametrize(
    "xy,v,hold",
    [((65.0, 0.0), (0.0, 0.0), 5000.0), ((30.0, 0.0), (0.0, 0.0), 5000.0), ((30.0, 0.0), (200.0, 0.0), 0.0)],
)
def test_a_blind_balance_follows_the_estimate_to_lost(rig_json, xy, v, hold):
    """Far or near, still or rolling: the estimate is spent at LOST (0.5 s), not earlier."""
    bench, live, runner, clock, told = blind_trial(rig_json, "silent", xy=xy, v=v, hold=hold)
    at = drive_until_hold(bench, live, runner, clock, "silent")
    assert at is not None and 0.4 <= at <= 0.65, at


def test_a_pose_lost_with_the_ball_unseen_is_named_with_both(rig_json):
    """The pose and the ball are both gone: the reason says so, so the operator looks at both, not only at the camera."""
    bench, live, runner, clock, told = blind_trial(rig_json, "silent")
    h = bench.host
    for _ in range(int(0.55 * HOST_HZ)):
        clock.sleep(1 / HOST_HZ)
        h.t = clock()
        realsensor.poll_sensor(runner, runner.sensor)
    h.lost = "the crank angles have no platform pose"
    realwatch.watch(live)
    assert holds_within(lambda: any(m["type"] == "trial" for m in told)), told
    (result,) = [m for m in told if m["type"] == "trial"]
    assert "no picture" in result["ended"] and "no platform pose" in result["ended"] and not result["ok"], result


def test_a_blind_balance_rests_level_against_the_true_vertical(rig_json):
    """The plate leans 2.4 deg: going blind rests it at the estimated level, which is level against gravity, not at 0.
    At 0 the ball would roll off under the lean (296 mm/s², past its drag)."""
    bench = Bench(rig_json, xy=(60.0, 0.0), lean=(237.0, 178.0), drag=113.0)
    bench.run(2.0)
    bench.blind = True
    bench.bal.level_off("blind")
    bench.run(8.0, lambda: bench.bal.levelled)
    bench.run(1.0)
    assert bench.bal.levelled
    assert np.hypot(*bench.v) < 5.0 and np.hypot(*bench.p) < 40.0, (bench.p, bench.v, bench.bal.lean)


def test_a_blind_balance_rests_at_the_tilt_that_held_the_ball(rig_json):
    """The ball rolled on the level plate, so the put-down rested it at its pull (74 mm/s² from the level
    estimate). Going blind there must keep that tilt: at the level estimate the ball rolls away."""
    bench = Bench(rig_json, xy=(30.0, 0.0), lean=(237.0, 178.0))
    bench.run(0.4)
    bench.bal.end()
    bench.run(9.0, lambda: bench.bal.tried and bench.bal.rest is not None)
    assert bench.bal.tried and bench.bal.rest is not None
    state = bench.bal.est.state()
    level = state["level"] / (1 + state["gain"]) if state["ok"] else state["level"]
    assert np.hypot(*(bench.bal.rest - level)) > 30.0, (bench.bal.rest, level)  # (the case separates them)
    rest = bench.bal.rest.copy()
    bench.blind = True
    bench.bal.level_off("blind")
    assert np.allclose(bench.bal.lean, rest)
    bench.run(3.0)
    assert np.hypot(*bench.v) < 5.0 and np.hypot(*bench.p) < 40.0, (bench.p, bench.v)


def test_a_ball_taken_off_and_put_back_is_balanced_again(rig_json):
    """Pictures without a ball for longer than the estimate lives: the plate rests, and the same balance goes on with the ball that is back."""
    bench, live, runner, clock, told = blind_trial(rig_json, "taken off")
    mode = bench.bal
    assert drive_until_hold(bench, live, runner, clock, "taken off") is None
    assert bench.host.mode is mode and not mode.ending and not told
    assert min(np.abs(p[3:5]).max() for p in runner.machine.client.of("target")) < 0.1, "at rest without it"
    assert mode.est.x is not None and clock() - mode.est.seen < LOST


def test_a_second_level_off_does_not_change_the_reason(rig_json):
    bench = Bench(rig_json)
    bench.run(0.4)
    bench.blind = True
    bench.bal.level_off("first reason")
    lean = bench.bal.lean.copy()
    bench.bal.level_off("second reason")
    assert bench.bal.level_reason == "first reason" and np.allclose(bench.bal.lean, lean)


@pytest.mark.parametrize("over", [False, True])
def test_a_trial_that_lost_its_camera_ends_there_and_the_next_one_gets_a_new_camera(monkeypatch, over):
    """A broken view must be released even during the return to level after a timed trial."""
    ends: list[str] = []
    monkeypatch.setattr(realmodes, "finish_trial", lambda live, tr, mt, ended, *a: ends.append(ended))
    camd, balance = Camd(), Balancing()
    rs = RealSensor(lazy(camd), cast(Any, None), time.monotonic)
    runner, rows, look = tick(rs, balance)
    live: Any = real_live(None, lambda m: None)
    live.session = session_stub(host=runner.host, runner=runner, log=runner.log)
    live.spec = SimpleNamespace(kind="real")
    runner.host.power = "on"
    live.trials.trial = SimpleNamespace(over=lambda t: over, mode="balance", record=None)
    live.trials.mark, live.trials.camera = runner.mark(), rs.hold()
    assert until(lambda: look() or balance.seen > 3)
    camd.drop()
    assert until(lambda: look() or rows)
    realwatch.watch(live)
    realwatch.watch(live)
    why = "camd closed the socket"
    said = [("camera_fault", {"why": why}), ("watchdog_hold", {"why": f"the camera stopped: {why}"})]
    assert until(lambda: bool(ends)) and ends == [f"the camera stopped: {why}"] and rows == said
    assert live.trials.trial is None and isinstance(runner.host.mode, HoldMode) and rs.state == "idle"
    seen, following = balance.seen, rs.hold()
    assert until(lambda: ticked(rs)) and camd.opened == 2 and balance.seen == seen
    following.release()
    rs.close()


@pytest.mark.parametrize(
    "mode, camera, ends",
    [
        (Balancing(), "gone", True),
        (HoldMode(ZERO), "gone", False),
        (Balancing(), None, False),
        (Balancing(), "", False),
    ],
)
def test_only_a_balance_ends_for_a_lost_camera(mode, camera, ends):
    sensor = None if camera is None else SimpleNamespace(fault=camera or None, age=lambda now: 0.0)
    runner = runner_stub(host=host_stub(mode=mode), sensor=sensor)
    live = watching(runner)
    realwatch.watch(live)
    assert ("hold" in runner.machine.client.sent) is ends


class Breaks:
    """A held camera whose reader thread finds it gone after the tick has looked at `error` and before its read."""

    def __init__(self) -> None:
        self.error: str | None = None
        self.open_error: str | None = None
        self.phase, self.frames = "live", ["one"]

    def acquire(self) -> None: ...

    def release(self) -> None:
        self.error = None

    def update(self) -> list:
        if self.frames:
            return [self.frames.pop()]
        self.error = "gone"
        raise RuntimeError(self.error)


def test_a_held_camera_that_breaks_during_the_ticks_read_is_whole_for_the_next_run():
    camera = Breaks()
    rs = RealSensor(camera, cast(Any, None), ManualClock())
    run = rs.hold()
    assert rs.poll() == ["one"] and rs.poll() == [] and rs.fault == "gone"
    run.release()
    camera.frames = ["two"]
    assert rs.fault is None and rs.state == "live" and rs.poll() == ["two"]


def _lost(monkeypatch) -> tuple[Any, list[str]]:
    """A level Balance at camera loss, and why its trial ended."""
    ends: list[str] = []
    monkeypatch.setattr(realmodes, "finish_trial", lambda live, tr, mt, ended, *a: ends.append(ended))
    live: Any = real_live(None, lambda m: None)
    rows: list = []
    log = SimpleNamespace(add=lambda kind, **k: rows.append((kind, k)))
    runner = runner_stub(
        host=host_stub(mode=Balancing(), t=1.0, setpoint=None), sensor=SimpleNamespace(fault="gone"), log=log
    )
    runner.host.power = "on"
    live.session = session_stub(host=runner.host, runner=runner, log=log)
    live.spec = SimpleNamespace(kind="real")
    live.trials.trial = SimpleNamespace(over=lambda t: False, mode="balance", record=None)
    live.trials.mark = runner.mark()
    return live, ends


def test_a_guard_trip_is_the_reason_of_a_trial_that_lost_its_camera_in_the_same_pass(monkeypatch):
    live, ends = _lost(monkeypatch)
    runner = live.session.runner
    runner.trips, runner.tripped = runner.trips + 1, "leg 3 too fast"
    realwatch.watch(live)
    assert holds_within(lambda: bool(ends)) and ends == ["guard trip: leg 3 too fast"]


@pytest.mark.parametrize(
    "dropped, why",
    [(["dropped"], "dropped"), ([], "the camera stopped: gone")],
)
def test_what_is_told_once_is_taken_in_the_pass_that_ends_the_trial_and_named_before_the_camera(
    monkeypatch, dropped, why
):
    """Left for a later pass it would end the next run."""
    live, ends = _lost(monkeypatch)
    monkeypatch.setattr(realwatch, "daemon_dropped", lambda *a: dropped.pop() if dropped else None)
    realwatch.watch(live)
    assert holds_within(lambda: bool(ends)) and ends == [why]
    assert not dropped
