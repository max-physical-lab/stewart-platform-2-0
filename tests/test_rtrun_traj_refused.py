"""#1416 (#1346 R2): a trajectory the daemon refuses is said, once, with the daemon's words, and the motion is abandoned as a refused resume
is (rtrun.py `_resume`): the host holds where it stands, labelled idle. Before, the refusal was dropped with no log line and the mode stayed,
so the runner's loop (SYNC_HZ) built and sent the same trajectory again on every pass, each refused."""

from __future__ import annotations

import time
from types import SimpleNamespace
from typing import Any, cast

import numpy as np

from host.rtclient.conn import RtRpcRefused
from host.served.rtrun import RtRunner
from host.session.host import Hold
from tests.livestub import host_stub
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
