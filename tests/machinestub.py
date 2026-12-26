"""`MachineStub`: an RtMachine with no daemon, the base of every machine double. A test subclasses it and writes only what it drives. `DaemonStub`: the
daemon's client where a test has one.

Built by RtMachine's own constructor (no daemon starts until `open()`), so a field the product adds is on every double in the same commit (#1179).
The facts an RtMachine reads from its link or its daemon are answered here by a healthy, idle G474 that is off; tests/test_stub_conformance.py
refuses a new link-backed property that is not, and an override that does not take the method's arguments. `send`, `power` and `motor_power`
are not answered: a double that is driven writes them."""

from __future__ import annotations

from collections.abc import Callable
import threading
import time
from types import SimpleNamespace
from typing import Any, cast

import numpy as np

from host.link import wire
from host.base.linkvocab import Status
from host.rtclient.machine import RtMachine


class Answer:
    """The daemon's answer to one order (host/rtclient/conn.py RpcTicket). `error`: what looking at it raises (RtRpcRefused: refused; RtError: it never
    came). `comes`: not there until this is set."""

    def __init__(self, error: Exception | None = None, comes: threading.Event | None = None) -> None:
        self.error, self.comes = error, comes

    def answered(self) -> bool:
        if self.comes is not None and not self.comes.is_set():
            return False
        self.wait()
        return True

    def wait(self) -> str:
        if self.comes is not None:
            assert self.comes.wait(10.0), "the test let no answer come"
        if self.error is not None:
            raise self.error
        return "ok"


class DaemonStub:
    """The daemon's client (host/rtclient/conn.py RtClient) as the host's orders drive it (host/served/orders.py). It takes every order at once, and keeps in
    `sent` what it was sent, in order (`target`: a stream's), and in `params` what came with each. `answers`: command -> what its next ones are answered,
    in turn. `on(cmd)` runs as a command is about to go: what lands at that moment."""

    connected = True

    def __init__(self, on: Callable[[str], Any] = lambda cmd: None, **answers: list[Answer]) -> None:
        self.sent: list[str] = []
        self.params: list[Any] = []
        self.within: dict[str, float] = {}  # s its sender gave each command's answer
        self.on, self.answers = on, answers

    def begin_rpc(self, cmd: str, params: dict[str, Any] | None = None, timeout_s: float = 2.0) -> Answer:
        self._hear(cmd, params)
        self.within[cmd] = timeout_s
        return self.answers[cmd].pop(0) if self.answers.get(cmd) else Answer()

    def rpc(self, cmd: str, params: dict[str, Any] | None = None, timeout_s: float = 2.0) -> str:
        return self.begin_rpc(cmd, params, timeout_s).wait()

    def load_trajectory(self, traj_id: int, dt: float, poses: Any, recovery: bool = False) -> None:
        self.rpc("load_trajectory", {"traj_id": traj_id, "dt": dt, "poses": poses, "recovery": recovery})

    def send_pose_target(
        self, pose: Any, ttl_s: float | Callable[[], float | None], exposure_s: float | None = None
    ) -> bool:
        if callable(ttl_s) and ttl_s() is None:
            return False
        self._hear("target", pose)
        return True

    def _hear(self, cmd: str, params: Any) -> None:
        self.on(cmd)
        self.sent.append(cmd)
        self.params.append(params)

    def of(self, cmd: str) -> list[Any]:
        """What came with each `cmd`, in order."""
        return [p for c, p in zip(self.sent, self.params, strict=True) if c == cmd]


class MachineStub(RtMachine):
    link: Any = None  # no device (RtMachine.link)
    msg: Any = None  # no STATUS message kept
    lost: Any = None
    client: Any = None  # no daemon client
    reader_failed: Any = None  # no daemon to fail
    qok: Any = wire.QOK_ALL
    has_firmware: Any = False
    stats: Any = {}
    expect: Any = 0
    clock: Any = SimpleNamespace(now=time.monotonic, sleep=time.sleep)
    log: Any = SimpleNamespace(add=lambda *a, **k: None)
    jumps: Any = 0
    silent: Any = None
    rx: Any = 0.0
    calib: Any = None
    adoptable: Any = frozenset()
    lock_wait: Any = 0.0

    def __init__(self) -> None:
        super().__init__(cast(Any, None), cast(Any, None), cast(Any, None))
        # RtMachine sets these per instance: the class's answers (None, or the double's own) stand instead
        del self.link, self.log, self.clock

    def status(self) -> Status:
        return Status(np.zeros(6), np.zeros(6), state="off")

    def health(self) -> list:
        return []

    def current_health(self) -> None:
        return None

    def host_silence(self) -> None:
        return None

    def motion_hold(self) -> None:
        return None

    def resume_motion(self, cone=None) -> None:
        pass

    def motor_supply(self) -> None:
        return None  # no switch, as AbsentMachine answers

    def hear(self, meter) -> None:
        pass

    def close(self, stop: bool = True) -> None:
        pass
