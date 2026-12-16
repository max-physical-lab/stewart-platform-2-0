"""host/served/realbuild.attach: one judge child (host/camera/visionwork.py) for Measure and Live, closed by the session's
own shutdown (reallive.RealLive._shutdown) after its users stopped. It closes only when no user's thread runs: a user that did not stop keeps
the judge and the port claim. The child is a recorder here: no camera, no process."""

import threading
import time
from types import SimpleNamespace
from typing import Any, cast

import pytest

from host.base import stopthread
from host.contract import verbs
from host.cal import calib
from host.camera import visionwork, visionzero
from host.served import realbuild, reallive


class _Child:
    """The judge child stand-in: records its close (and what the shutdown saw at that moment)."""

    def __init__(self):
        self.closed, self.on_close = 0, lambda: None

    def call(self, name, *args, **_kwargs):
        return SimpleNamespace(result=lambda: None)

    def close(self):
        self.closed += 1
        self.on_close()


class _Stub:
    def __init__(self, *args, **_kwargs):
        pass

    def start(self):
        pass

    def stop(self):
        pass


class _Session:
    def __init__(self):
        self.closes = []
        self.applied = SimpleNamespace(
            geom=None
        )  # (the served session always has its applied calibration; the warm-up reads it)
        self.log = SimpleNamespace(
            add=lambda *a, **k: None
        )  # (the served session's event log: the readiness push records into it)
        self.host = None  # (no trim to bind)
        self.calib_path, self.geom = (
            None,
            None,
        )  # (the served session's own calibration file and stamp: None reads the environment default, as an emu session)

    def close(self, stop):
        self.closes.append(stop)


HANG_GUARD_S = 30  # s: only a hang ends the wait; the event sets the moment the job starts


def _patch(monkeypatch, tmp_path):
    made = []

    def make(factory, rig, qos=None, idle=None):
        made.append(_Child())
        return made[-1]

    monkeypatch.setattr(visionwork, "Worker", make)
    monkeypatch.setattr(realbuild, "rig_of", lambda: {})
    monkeypatch.setattr(calib, "default_path", lambda: tmp_path / "calibration.json")
    monkeypatch.setattr("host.served.realwall.RealWall", _Stub)
    monkeypatch.setattr("host.cranklevel.rigengine.Engine", _Stub)
    return made


def _live() -> Any:
    return reallive.RealLive(
        cast(Any, _Session()), cast(Any, SimpleNamespace(kind="real")), {}, lambda m: None, None, 1.0
    )


def _attached(monkeypatch, tmp_path, rig_kind) -> tuple[Any, _Child]:
    made = _patch(monkeypatch, tmp_path)
    live = _live()
    realbuild.attach(live, rig_kind, str(tmp_path))
    return live, made[0]


@pytest.mark.parametrize("rig_kind", [verbs.PLATFORM, verbs.CRANK])
def test_shutdown_closes_the_shared_judge_last_and_once(monkeypatch, tmp_path, rig_kind):
    live, judge = _attached(monkeypatch, tmp_path, rig_kind)
    users = [live.vision]
    for u in users:
        u.start()  # (their threads run: the shutdown must end them before the judge closes)
    alive_at_close = []
    judge.on_close = lambda: alive_at_close.append([u.thread.is_alive() for u in users])
    live.shutdown()
    assert judge.closed == 1 and alive_at_close == [[False] * len(users)]
    assert live.port.pending_stop == []


def test_a_user_that_does_not_stop_keeps_the_judge_and_the_port_claim(monkeypatch, tmp_path):
    monkeypatch.setattr(stopthread, "STOP_S", 0.05)
    entered, hold = threading.Event(), threading.Event()

    def calibrate(
        vc, *a, **k
    ):  # the vision thread is inside a job (a re-zero's stills take seconds) until the test lets it go
        entered.set()
        hold.wait(5)
        return {"ok": True, "msg": "held"}

    monkeypatch.setattr(visionzero, "calibrate", calibrate)
    live, judge = _attached(monkeypatch, tmp_path, verbs.PLATFORM)
    released = []
    monkeypatch.setattr(live, "release_claim", lambda token: released.append(token))
    live.port.serial_token = "tok"
    live.vision.start()
    live.vision.calibrate()
    assert entered.wait(HANG_GUARD_S), (
        f"the vision thread never entered the job (alive: {live.vision.thread.is_alive()})"
    )  # (a hang guard: the wait ends on the event)
    try:
        live.shutdown()
        assert live.port.pending_stop == ["VisionCal", "_Judge"]
        assert judge.closed == 0 and released == [] and live.port.serial_token == "tok"
    finally:
        hold.set()
        live.vision.thread.join(5)
    deadline = (
        time.monotonic() + HANG_GUARD_S
    )  # the user has ended: the shutdown's reaper closes the judge and lets the port go (#399)
    while not (released and judge.closed) and time.monotonic() < deadline:
        time.sleep(0.05)
    assert judge.closed == 1 and released == ["tok"] and live.port.pending_stop == []


def test_a_companion_that_raises_does_not_skip_the_others(monkeypatch, tmp_path):
    live, judge = _attached(monkeypatch, tmp_path, verbs.PLATFORM)

    class _Boom(_Stub):
        def stop(self):
            raise RuntimeError("boom")

    live.companions.insert(0, _Boom())
    live.shutdown()
    assert judge.closed == 1
    assert live.port.pending_stop == ["_Boom (RuntimeError: boom)"]


def test_a_failed_attach_closes_the_judge_it_made(monkeypatch, tmp_path):
    made = _patch(monkeypatch, tmp_path)

    class _NoEngine:
        def __init__(self, *args, **_kwargs):
            raise RuntimeError("no engine")

    monkeypatch.setattr("host.cranklevel.rigengine.Engine", _NoEngine)
    with pytest.raises(RuntimeError, match="no engine"):
        realbuild.attach(_live(), verbs.CRANK, str(tmp_path))
    assert len(made) == 1 and made[0].closed == 1
