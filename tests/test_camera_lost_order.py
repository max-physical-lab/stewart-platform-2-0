"""What the watchdog says when more than the camera ended a trial (host/served/realhold.py `_cut_short`, `watch`), and a camera that breaks while the tick
is reading it (host/served/realsensor.py `poll`). No camera and no machine."""

from types import SimpleNamespace
from typing import Any, cast

from host.served import realhold, realmodes
from host.served.realsensor import RealSensor
from host.session.host import Hold
from tests.livestub import host_stub, real_live, runner_stub, session_stub
from tests.manualclock import ManualClock
from tests.waiting import holds_within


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


def _lost(monkeypatch) -> Any:
    """A served machine whose trial stands in the hold of its lost camera."""
    ends: list[str] = []
    monkeypatch.setattr(realmodes, "finish_trial", lambda live, tr, mt, ended, *a: ends.append(ended))
    live: Any = real_live(None, lambda m: None)
    rows: list = []
    log = SimpleNamespace(add=lambda kind, **k: rows.append((kind, k)))
    runner = runner_stub(
        host=host_stub(mode=Hold(), t=1.0, setpoint=None), sensor=SimpleNamespace(fault="gone"), log=log
    )
    runner.host.power = "on"
    live.session = session_stub(host=runner.host, runner=runner, log=log)
    live.spec = SimpleNamespace(kind="real")
    live.trials.trial = SimpleNamespace(over=lambda t: False, stage="s", mode="balance", record=None)
    live.trials.mark, live.trials.sig = runner.mark(), "sig"
    return SimpleNamespace(live=live, runner=runner, ends=ends)


def test_a_guard_trip_is_the_reason_of_a_trial_that_lost_its_camera_in_the_same_pass(monkeypatch):
    got = _lost(monkeypatch)
    got.runner.trips, got.runner.tripped = got.runner.trips + 1, "leg 3 too fast"
    realhold.watch(got.live)
    assert holds_within(lambda: bool(got.ends)) and got.ends == ["guard trip: leg 3 too fast"]


def test_what_is_told_once_is_taken_in_the_pass_that_ends_the_trial_and_named_before_the_camera(monkeypatch):
    """Left for a later pass it would end the next run."""
    got = _lost(monkeypatch)
    dropped, late = ["dropped"], ["late"]
    monkeypatch.setattr(realhold, "daemon_dropped", lambda *a: dropped.pop() if dropped else None)
    got.runner.command_age = SimpleNamespace(take=lambda mode: late.pop() if late else None)
    s = got.live.session
    assert realhold._cut_short(got.live, s, s.host.mode) == "dropped" and not dropped and not late
    late.append("late")
    assert realhold._cut_short(got.live, s, s.host.mode) == "late"
    assert realhold._cut_short(got.live, s, s.host.mode) == "the camera stopped: gone"
