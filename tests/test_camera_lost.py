"""A camera that breaks while somebody holds it (#1970): the subscription is dead for its holders and gone with the last hold, the mode that drove on it is
stopped by the tick (host/served/realsensor.py `poll_sensor`), and its trial is ended by the watchdog (host/served/realhold.py `camera_lost`, `watch`), so
the next look or run opens a new one. The camd is the fake socket of tests/test_camera_hold.py, which has the subscription's own life; what takes the
place of such a trial: tests/test_camera_replaced.py."""

from __future__ import annotations

import threading
import time
from types import SimpleNamespace
from typing import Any, cast

import numpy as np
import pytest

from host.served import realhold, realmodes, realsensor, rtrun
from host.served.realsensor import RealSensor
from host.served.reallive import WATCH_HZ
from host.session.host import Hold as HoldMode
from host.session.modes import LOST
from tests.livestub import host_stub, real_live, rt_runner_stub, runner_stub, session_stub
from tests.manualclock import ManualClock
from tests.test_camera_hold import WAIT_S, Camd, lazy, ticked, until
from tests.waiting import holds_within
from vision import remote
from vision.camd_uds import HB_S


class Balancing:
    """A mode that drives on the camera's frames, keeping them."""

    label = "balance"

    def __init__(self):
        self.seen = 0

    def frame(self, f, host) -> None:
        self.seen += 1

    def pose(self, t, host) -> np.ndarray:
        return np.zeros(6)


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
    assert until(lambda: look() or runner.host.mode is not balance), "the mode that drove on the frames is stopped"
    why = "camd closed the socket"
    assert isinstance(runner.host.mode, HoldMode) and rows == [("camera_fault", {"why": why})]
    seen, end = balance.seen, time.monotonic() + 0.2
    runner.host.mode = (
        balance  # (a mode put in while the run still holds the broken view gets nothing from it and is stopped too)
    )
    while time.monotonic() < end:
        look()
    assert isinstance(runner.host.mode, HoldMode) and len(rows) == 2 and balance.seen == seen
    assert rs.state == "dead" and rs.report()["fault"] == why
    reader = rs.hold(run=False)  # (a look meanwhile is told why, at once, and opens nothing beside the run)
    assert rs.wait_ready() == why
    reader.release()
    assert rs.state == "dead" and camd.opened == 1

    run.release()
    look()
    assert rs.state == "idle" and rs.fault is None and rs.report()["fault"] is None and camd.opened == 1
    for opened, by_run in ((2, False), (3, True)):  # the next look, then the next run
        hold, runner.host.mode, balance.seen = rs.hold(by_run), balance, 0
        assert until(lambda: look() or balance.seen > 0) and rs.wait_ready() is None and rs.fault is None
        hold.release()
        assert camd.opened == opened and rs.state == "idle"
    assert len(rows) == 2
    rs.close()


def test_a_kept_look_lets_go_of_a_camera_that_broke_under_a_run():
    """A reader's hold outlives its look by LINGER_S: on a broken subscription it would keep the next run and the next look off a new one."""
    camd = Camd()
    rs = RealSensor(lazy(camd), cast(Any, None), time.monotonic)
    _, _, look = tick(rs, HoldMode())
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
    _, rows, look = tick(rs, HoldMode())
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
    _, rows, look = tick(rs, HoldMode())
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


def test_a_frame_starts_the_loops_next_pass_and_a_camera_that_broke_does_not_keep_it_turning(monkeypatch):
    """The hub's own loop, which would sleep for the whole test were it not for the frames."""
    monkeypatch.setattr(rtrun, "FRAME_S", 10 * WAIT_S)
    camd, balance, passes = Camd(), Balancing(), []
    rs = RealSensor(lazy(camd), cast(Any, None), time.monotonic)
    host = host_stub(mode=balance, setpoint=None)
    host.frame = lambda f: host.mode.frame and host.mode.frame(f, host)
    runner = rt_runner_stub(host=host, sensor=rs)
    poll = rs.poll
    monkeypatch.setattr(rs, "poll", lambda: passes.append(1) or poll())
    hold = rs.hold()
    runner.start()
    try:
        host.mode = balance
        assert until(lambda: balance.seen > 20)
        assert balance.seen <= len(passes) + 5, "the frames were read in lumps, not each as it came"
        monkeypatch.setattr(rtrun, "FRAME_S", 0.001)
        monkeypatch.setattr(rtrun, "SYNC_HZ", 1 / (10 * WAIT_S))
        seen = balance.seen
        assert until(lambda: balance.seen > seen + 1)  # (its longest sleep is over)
        camd.drop()
        assert until(lambda: isinstance(host.mode, HoldMode))  # (the pass that found it broken)
        at = len(passes)
        time.sleep(0.2)
        assert len(passes) == at
    finally:
        hold.release()
        runner.stop()
        rs.close()


def test_a_silent_camera_ends_its_trial_within_the_life_of_the_filters_estimate():
    """The law steers on the estimate alone from camd's last line on: the client's timeout, a pass of the tick that reads it and one of the watchdog that
    ends the trial. One heartbeat lost is not a dead camd."""
    assert remote.DEAD_AFTER_S + rtrun.FRAME_S + 1 / WATCH_HZ <= LOST + 0.1
    assert 2 * HB_S < remote.DEAD_AFTER_S


@pytest.mark.parametrize("over", [False, True])
def test_a_trial_that_lost_its_camera_ends_there_and_the_next_one_gets_a_new_camera(monkeypatch, over):
    """The tick stops the Balance at the loss; the watchdog then ends its trial as at a guard trip, not at its last second: held on, the broken view
    kept every look and Balance out until then. Lost with its time up (`over`: it put the ball down), it ends the same way, and once."""
    ends: list[str] = []
    monkeypatch.setattr(realmodes, "finish_trial", lambda live, tr, mt, ended, *a: ends.append(ended))
    camd, balance = Camd(), Balancing()
    rs = RealSensor(lazy(camd), cast(Any, None), time.monotonic)
    runner, rows, look = tick(rs, balance)
    live: Any = real_live(None, lambda m: None)
    live.session = session_stub(host=runner.host, runner=runner, log=runner.log)
    live.spec = SimpleNamespace(kind="real")
    runner.host.power = "on"
    live.trials.trial = SimpleNamespace(over=lambda t: over, stage="s", mode="balance", record=None)
    live.trials.mark, live.trials.sig, live.trials.camera = runner.mark(), "sig", rs.hold()
    assert until(lambda: look() or balance.seen > 3)
    camd.drop()
    assert until(lambda: look() or runner.host.mode is not balance)
    realhold.watch(live)
    realhold.watch(live)
    why = "camd closed the socket"
    said = [("camera_fault", {"why": why}), ("watchdog_hold", {"why": f"the camera stopped: {why}"})]
    assert until(lambda: bool(ends)) and ends == [f"the camera stopped: {why}"] and rows == said
    assert live.trials.trial is None and isinstance(runner.host.mode, HoldMode) and rs.state == "idle"
    seen, following = balance.seen, rs.hold()
    assert until(lambda: ticked(rs)) and camd.opened == 2 and balance.seen == seen
    following.release()
    rs.close()


@pytest.mark.parametrize(
    "but, ends",
    [
        ({}, True),
        ({"trial": None}, False),  # (a camera that broke under a look)
        (
            {"over": True},
            True,
        ),  # its time was up and the ball not put down yet: the plate stands where the camera left it
        ({"camera": None}, False),  # a machine without one
        ({"fault": None}, False),  # held for something else
        ({"mode": Balancing()}, False),  # the tick has not stopped it yet: it does, and says so, first
    ],
)
def test_only_a_trial_stopped_for_its_lost_camera_ends_for_it(but, ends):
    has = {"trial": 1, "over": False, "camera": 1, "fault": "gone", "mode": HoldMode(), **but}
    live: Any = real_live(None, lambda m: None)
    live.trials.trial = has["trial"] and SimpleNamespace(over=lambda t: has["over"])
    camera = has["camera"] and SimpleNamespace(fault=has["fault"])
    s = session_stub(host=host_stub(mode=has["mode"], t=1.0), runner=runner_stub(sensor=camera))
    assert realhold.camera_lost(live, s) == ("the camera stopped: gone" if ends else None)


class Breaks:
    """A held camera whose reader thread finds it gone after the tick has looked at `error` and before its read."""

    def __init__(self) -> None:
        self.error: str | None = None
        self.open_error: str | None = None
        self.phase, self.frames, self.came = "live", ["one"], threading.Event()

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
    """(a served machine whose trial stands in the hold of its lost camera, why its trials ended)"""
    ends: list[str] = []
    monkeypatch.setattr(realmodes, "finish_trial", lambda live, tr, mt, ended, *a: ends.append(ended))
    live: Any = real_live(None, lambda m: None)
    rows: list = []
    log = SimpleNamespace(add=lambda kind, **k: rows.append((kind, k)))
    runner = runner_stub(
        host=host_stub(mode=HoldMode(), t=1.0, setpoint=None), sensor=SimpleNamespace(fault="gone"), log=log
    )
    runner.host.power = "on"
    live.session = session_stub(host=runner.host, runner=runner, log=log)
    live.spec = SimpleNamespace(kind="real")
    live.trials.trial = SimpleNamespace(over=lambda t: False, stage="s", mode="balance", record=None)
    live.trials.mark, live.trials.sig = runner.mark(), "sig"
    return live, ends


def test_a_guard_trip_is_the_reason_of_a_trial_that_lost_its_camera_in_the_same_pass(monkeypatch):
    live, ends = _lost(monkeypatch)
    runner = live.session.runner
    runner.trips, runner.tripped = runner.trips + 1, "leg 3 too fast"
    realhold.watch(live)
    assert holds_within(lambda: bool(ends)) and ends == ["guard trip: leg 3 too fast"]


@pytest.mark.parametrize(
    "dropped, late, why",
    [(["dropped"], ["late"], "dropped"), ([], ["late"], "late"), ([], [], "the camera stopped: gone")],
)
def test_what_is_told_once_is_taken_in_the_pass_that_ends_the_trial_and_named_before_the_camera(
    monkeypatch, dropped, late, why
):
    """Left for a later pass it would end the next run."""
    live, ends = _lost(monkeypatch)
    monkeypatch.setattr(realhold, "daemon_dropped", lambda *a: dropped.pop() if dropped else None)
    live.session.runner.command_age = SimpleNamespace(take=lambda mode: late.pop() if late else None)
    realhold.watch(live)
    assert holds_within(lambda: bool(ends)) and ends == [why]
    assert not dropped and not late
