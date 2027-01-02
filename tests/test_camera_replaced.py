"""The camera of a trial that takes another's place (#1955, #1970): the served machine's own start and the end of the run before it
(host/served/realmodes.py `start`, host/served/realhold.py `make_way`; host/served/realwatch.py `watch`) over a real lazy subscription to a fake camd, with the hub's tick
(host/served/realsensor.py `poll_sensor`) and its watchdog running meanwhile. The subscription alone: tests/test_camera_hold.py; one that breaks:
tests/test_camera_lost.py; what ends when a run is replaced: tests/test_run_replaced.py."""

from __future__ import annotations

import threading
import time
from types import SimpleNamespace
from typing import Any, cast

import pytest

from host.served import realmodes, realsensor, realwatch
from host.served.realmodes import Request
from host.served.realsensor import RealSensor
from host.session import automodes, modegate
from host.session.host import Host
from hwc.serve.machine.modes import Hold
from host.session.modegate import Snapshot
from tests.test_camera_hold import Camd, lazy, until
from tests.test_camera_lost import Balancing
from tests.test_run_replaced import Served

WHY = "camd closed the socket"
SETTLE_S = 0.2  # s: long enough for a late release to have closed the camera (camd sends a frame every 10 ms)


class Hub(Served):
    """`Served` with a camera: `camd` the server, `rs` the session's sensor over it. A thread is the hub's tick and its watchdog."""

    def __init__(self, monkeypatch, tmp_path):
        super().__init__(monkeypatch, tmp_path)
        s = self.live.session
        self.camd = Camd()
        self.rs = s.runner.sensor = RealSensor(lazy(self.camd), cast(Any, None), time.monotonic)
        s.runner.host, s.runner.log = s.host, s.log
        # (the stand-in's moves nothing; a recording taps the instance's)
        monkeypatch.setattr(type(s.host), "frame", Host.frame)
        monkeypatch.setattr(
            modegate,
            "snapshot",
            lambda live: Snapshot(kind="emu", camera=self.rs.state, camera_why=self.rs.fault),
        )
        self.done, self.passes = threading.Event(), 0
        self.thread = threading.Thread(target=self._ticks, daemon=True)
        self.thread.start()

    def _ticks(self) -> None:
        runner = self.live.session.runner
        while not self.done.wait(0.002):
            with runner.lock:
                realsensor.poll_sensor(runner, self.rs)
            realwatch.watch(self.live)
            self.passes += 1

    def close(self) -> None:
        self.done.set()
        self.thread.join()
        self.rs.close()
        assert not [m for m in self.said if "watchdog" in str(m.get("message"))]

    def balance(self, name: str) -> Balancing:
        """Trial `name` started as a page starts it: the readiness's word on the camera, then the start. Its mode, which counts its frames."""

        def plan(snap, msg):
            if why := [m["why"] for m in modegate.missing(snap, "balance") if m["code"] == "camera"]:
                raise ValueError(why[0])
            return Request("balance", 60.0, 0.25, name, "home")

        mode = Balancing()
        self.patch.setattr(realmodes, "plan", plan)
        self.patch.setattr(automodes, "build", lambda ctx, kind, way: mode)
        realmodes.start(self.live, 1, {"type": "mode", "mode": "balance"})
        assert self.live.trials.trial.record == name and self.live.session.host.mode is mode
        return mode

    def sees(self, mode: Balancing) -> bool:
        """Frames reach `mode`, and go on reaching it."""
        n = mode.seen
        return until(lambda: mode.seen > n + 3) and self.rs.state == "live"

    def broke(self) -> None:
        """camd drops its subscriber (camd itself is up: it answers the next one), and the tick and the watchdog have seen it."""
        self.camd.drop()
        assert until(lambda: isinstance(self.live.session.host.mode, Hold)), "what drove on the frames is stopped"
        n = self.passes
        assert until(lambda: self.passes > n + 1)


@pytest.fixture
def hub(monkeypatch, tmp_path):
    h = Hub(monkeypatch, tmp_path)
    yield h
    h.close()


def _ended(hub: Hub, run: str) -> list[str]:
    return [what for name, what, _ in hub.ends if name == run]


def test_a_trial_that_replaces_one_whose_camera_broke_gets_a_camera_the_old_ones_end_leaves_open(hub):
    one = hub.balance("one")
    first = hub.live.trials.camera
    assert hub.sees(one)
    hub.broke()

    two = hub.balance("two")
    assert hub.sees(two), f"the new trial's camera: {hub.rs.state}, {hub.rs.fault}"
    assert _ended(hub, "one") == ["verdict", "tape"] and not _ended(hub, "two")
    first.release()  # (an end that comes late)
    time.sleep(SETTLE_S)
    assert hub.sees(two) and hub.rs.fault is None and (hub.camd.opened, hub.camd.left) == (2, 1)

    hub.live.hold()
    assert hub.rs.state == "idle" and until(lambda: hub.camd.left == 2), "the last trial's end closes it"


def test_a_trial_that_replaces_one_whose_camera_is_well_goes_on_with_the_same_one(hub):
    """Not closed and opened between them: that costs camd two changes of its profile, seconds without a frame."""
    assert hub.sees(hub.balance("one"))
    first = hub.live.trials.camera
    two = hub.balance("two")
    assert _ended(hub, "one") == ["verdict", "tape"]
    first.release()
    time.sleep(SETTLE_S)
    assert hub.sees(two) and hub.rs.fault is None and (hub.camd.opened, hub.camd.left) == (1, 0)
    hub.live.hold()
    assert hub.rs.state == "idle" and until(lambda: hub.camd.left == 1)


def test_a_camera_that_breaks_while_the_next_trial_is_certified_costs_that_start_and_no_later_one(hub, monkeypatch):
    """The new start holds the camera of the trial it is to replace when that one breaks: refused, and told why."""
    one = hub.balance("one")
    assert hub.sees(one)

    def lost(f=None):
        hub.broke()
        return SimpleNamespace(T=1.0, t=0.0)

    with monkeypatch.context() as m:
        m.setattr(hub.live.session, "way_home", lost)
        with pytest.raises(ValueError, match=f"camera: {WHY}: the trial is not run$"):
            hub.balance("two")
    three = hub.balance("three")
    assert hub.sees(three) and hub.rs.fault is None and (hub.camd.opened, hub.camd.left) == (2, 1)
    assert _ended(hub, "one") == ["verdict", "tape"]
