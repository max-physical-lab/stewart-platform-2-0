"""#1416 (#1346 R2): a trajectory the daemon refuses is said, once, with the daemon's words, and the motion is abandoned as a refused resume
is (rtrun.py `_resume`): the host holds where it stands, labelled idle. Before, the refusal was dropped with no log line and the mode stayed,
so the runner's loop (SYNC_HZ) built and sent the same trajectory again on every pass, each refused."""

from __future__ import annotations

import time
from types import SimpleNamespace
from typing import Any, cast

import numpy as np

from host.rtclient.conn import RtError, RtRpcRefused
from host.served import realmove
from host.served.rtrun import RtRunner
from host.session.host import Hold
from tests.livestub import host_stub, session_stub
from tests.machinestub import MachineStub
from tests.manualclock import ManualClock

WHY = "trajectory refused: the machine is not on"


class _Client:
    """The daemon's IPC client as RtRunner uses it, refusing every trajectory load."""

    connected = True

    def __init__(self) -> None:
        self.loads = 0

    def rpc(self, name: str, *args: Any, **kw: Any) -> str:
        return "ok"

    def load_trajectory(self, traj_id: int, dt: float, poses: Any, timeout_s: float = 5.0) -> str:
        self.loads += 1
        raise RtRpcRefused(WHY)

    def send_pose_target(self, pose: Any, ttl_s: float) -> None:
        return None


class _Machine(MachineStub):
    def __init__(self) -> None:
        super().__init__()
        self.client = _Client()


class _Log:
    def __init__(self) -> None:
        self.rows: list[tuple[str, dict]] = []

    def add(self, kind: str, **fields: Any) -> None:
        self.rows.append((kind, fields))


class _Plan:
    T = 0.5

    def __call__(self, t: float) -> np.ndarray:
        return np.zeros(6)


def test_a_refused_trajectory_is_logged_once_with_its_reason_and_the_motion_is_abandoned_not_sent_again():
    machine, log = _Machine(), _Log()
    move = SimpleNamespace(plan=_Plan(), t0=None)
    host = host_stub(power="on", mode=move)
    runner = RtRunner(host, cast(Any, machine), ManualClock(), rate=400.0, log=log)
    runner.start()
    try:
        deadline = time.monotonic() + 5.0
        while machine.client.loads == 0 and time.monotonic() < deadline:
            time.sleep(0.005)
        time.sleep(0.3)  # 60 passes of the loop at SYNC_HZ: a mode left in place is sent again on each
    finally:
        runner.stop()
    assert machine.client.loads == 1, f"the refused trajectory was sent {machine.client.loads} times"
    refused = [f for k, f in log.rows if k == "trajectory_refused"]
    assert refused == [{"why": WHY}], log.rows
    assert isinstance(host.mode, Hold) and host.mode.label == "idle", host.mode


class _ConeMachine(MachineStub):
    """Keeps what each new motion was said to be certified for, and the targets sent."""

    def __init__(self) -> None:
        super().__init__()
        self.cones: list[Any] = []
        self.client = SimpleNamespace(connected=True, send_pose_target=lambda pose, ttl: None)

    def resume_motion(self, cone=None) -> None:
        self.cones.append(cone)


def test_a_stream_names_the_cone_it_is_certified_for_once_and_one_without_names_none():
    machine, cone = _ConeMachine(), object()
    balance = SimpleNamespace(pose=lambda t, host: np.zeros(6), cone=cone)
    jog = SimpleNamespace(pose=lambda t, host: np.zeros(6))
    host = host_stub(power="on", mode=balance)
    runner = RtRunner(host, cast(Any, machine), ManualClock(), rate=400.0, log=_Log())
    for mode in (balance, balance, jog, jog, balance):
        host.mode = mode
        runner.forward_mode()
    assert machine.cones == [cone, None, cone]


def test_a_go_whose_trajectory_the_daemon_refused_ended_dropped_with_the_reason_never_short():
    """It never ran, so where the plate stands is not where a move stopped short."""
    machine, clock = _Machine(), ManualClock()
    go = realmove.Go(_Plan())
    host = host_stub(power="on", mode=go)
    runner = RtRunner(host, cast(Any, machine), clock, rate=400.0, log=_Log())
    _run_until(runner, lambda: host.mode is not go)
    verdict = realmove.ended(session_stub(host=host, runner=runner), go)
    assert (verdict["outcome"], verdict.get("why")) == ("dropped", f"trajectory_refused: {WHY}")


TIMEOUT = "IPC RPC 'load_trajectory' (id=7) timed out after 5.00 s"
RESUME_TIMEOUT = "IPC RPC 'resume_motion' (id=3) timed out after 1.00 s"


class _UnansweredClient(_Client):
    """A daemon that does not answer the trajectory load in time."""

    def load_trajectory(self, traj_id: int, dt: float, poses: Any, timeout_s: float = 5.0) -> str:
        self.loads += 1
        raise RtError(TIMEOUT)


class _UnansweredResumeMachine(MachineStub):
    """A daemon that does not answer the resume in time: no trajectory is ever sent."""

    def __init__(self) -> None:
        super().__init__()
        self.client = _Client()
        self.resumes = 0

    def resume_motion(self, cone=None) -> None:
        self.resumes += 1
        raise RtError(RESUME_TIMEOUT)


def _run_until(runner: RtRunner, done: Any) -> None:
    runner.start()
    try:
        deadline = time.monotonic() + 5.0
        while not done() and time.monotonic() < deadline:
            time.sleep(0.005)
        ticks = runner.ticks
        deadline = time.monotonic() + 5.0
        while runner.ticks < ticks + 40 and time.monotonic() < deadline:
            time.sleep(0.005)
    finally:
        runner.stop()


def test_an_unanswered_trajectory_load_is_logged_once_and_the_loop_keeps_running():
    machine, log = _Machine(), _Log()
    machine.client = _UnansweredClient()
    move = SimpleNamespace(plan=_Plan(), t0=None)
    host = host_stub(power="on", mode=move)
    runner = RtRunner(host, cast(Any, machine), ManualClock(), rate=400.0, log=log)
    _run_until(runner, lambda: machine.client.loads > 0)
    assert machine.client.loads == 1, f"the unanswered trajectory was sent {machine.client.loads} times"
    unanswered = [f for k, f in log.rows if k == "trajectory_unanswered"]
    assert unanswered == [{"why": TIMEOUT}], log.rows
    assert isinstance(host.mode, Hold) and host.mode.label == "idle", host.mode


def test_an_unanswered_resume_abandons_the_motion_without_sending_it_and_the_loop_keeps_running():
    machine, log = _UnansweredResumeMachine(), _Log()
    move = SimpleNamespace(plan=_Plan(), t0=None)
    host = host_stub(power="on", mode=move)
    runner = RtRunner(host, cast(Any, machine), ManualClock(), rate=400.0, log=log)
    _run_until(runner, lambda: machine.resumes > 0)
    assert machine.resumes == 1, f"the unanswered resume was sent {machine.resumes} times"
    assert machine.client.loads == 0, "a motion whose resume went unanswered was still sent"
    unanswered = [f for k, f in log.rows if k == "motion_unanswered"]
    assert unanswered == [{"why": RESUME_TIMEOUT}], log.rows
    assert isinstance(host.mode, Hold) and host.mode.label == "idle", host.mode
