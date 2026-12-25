"""A served machine with only its edges stood in for, and a Stop at any moment of a command's way through it.

Real: the hub's command path (`RealLive.command`, its queue, `realcmd.run`, the handler), the session, the runner, the machine client and the calibration
file. Stood in for: sp2-daemon (`Daemon` keeps every word it hears and answers as the board would), the certify worker, the camera's stills, the collision
wall and the plant. The time is the test's: a wait of the product runs the runner's step."""

from __future__ import annotations

import json
import math
import sys
import threading
import time
from collections.abc import Callable
from pathlib import Path
from types import SimpleNamespace
from typing import Any, cast

import numpy as np

from core import paths
from core.rig import rig_of
from host.base.eventlog import EventLog
from host.camera.visioncal import VisionCal
from host.link import wire
from host.link.calmodel import Calib
from host.rtclient.env import Binary
from host.rtclient.machine import RtMachine
from host.rtclient.protocol import FLAG_CLEARABLE, FLAG_LINK_UP, FLAG_TRIM_FROZEN, TapeSample, Telemetry
from host.safety import certify
from host.served import realsession
from host.served.reallive import RealLive
from host.served.rtrun import RtRunner
from host.session.host import Hold
from host.session.machsel import MachineSpec
from space.scene import home_pose
from tests.livestub import LeaseStub
from tests.manualclock import ManualClock
from tests.waiting import wait_until

PAGE, OTHER = 1, 2  # the page whose command is under test, and the page that presses Stop
STOP = {"type": "power", "action": "stop"}
HOME = np.asarray(home_pose(), float)
HOST = str(Path(__file__).resolve().parent.parent / "host") + "/"
KEPT = ("zero", "turns", "zeros", "current_ma", "legmap", "sign")  # what a calibration says (its revs and journal change with a write that is undone too)


def energizes(cmd: str, p: dict) -> bool:
    return (cmd == "power" and p.get("action") != "release") or (cmd == "mpwr" and p.get("level") == wire.MPWR_ON)


class Daemon:
    """sp2-daemon as the hub sees it: each word heard, in order, and the telemetry a board in that state sends."""

    connected, rx_error = True, None

    def __init__(self, bench: Bench, calib: Calib, state: str) -> None:
        self.bench, self.state, self.supply = bench, state, True
        self.words: list[tuple[str, dict]] = []
        self.turns, self.zero, self.frozen, self.ticks = list(calib.turns), np.asarray(calib.zero, float), False, 0

    def rpc(self, cmd: str, params: dict | None = None, timeout_s: float = 0.0) -> str:
        p = params or {}
        self.bench.point()  # (a Stop here reaches the board ahead of this word)
        self.words.append((cmd, p))
        if cmd in ("stop", "stop_confirm"):
            self.state = "stopped" if self.state in ("on", "stopped") else self.state
        elif cmd == "power":
            self.state = "on" if p["action"] == "enable" else "off"
        elif cmd == "mpwr":
            self.supply = self.supply if p["level"] == wire.MPWR_QUERY else p["level"] == wire.MPWR_ON
            return f"on={'true' if self.supply else 'false'} ms=1 dwell_ms=0"
        elif cmd == "origin":
            self.turns = [k if k != wire.NO_TURN else self.turns[i] for i, k in enumerate(p["turns"])]
        elif cmd == "freeze_trim":
            self.frozen = True
        return "ok"

    def begin_rpc(self, cmd: str, params: dict | None = None, timeout_s: float = 2.0) -> Any:
        said = self.rpc(cmd, params)
        return SimpleNamespace(wait=lambda: said, cancel=lambda: None, deadline=time.monotonic() + timeout_s)

    def load_trajectory(self, traj_id: int, dt: float, poses: Any, **_: Any) -> None:
        self.rpc("load_trajectory")

    def send_pose_target(self, pose: Any, ttl_s: float) -> None:
        self.rpc("pose")

    def latest_telemetry(self) -> Telemetry:
        self.bench.point()
        now, flags = self.bench.clock.now(), FLAG_LINK_UP | FLAG_TRIM_FROZEN * self.frozen
        drives = ("on" if self.state in ("on", "stopped", "enabling") else "off",) * 6
        if self.state == "fault":
            flags |= FLAG_CLEARABLE
        q = tuple(float(x) for x in -self.zero)
        return Telemetry(
            t_s=now, state=self.state, board_state=self.state, mode_kind="Hold", qok=wire.QOK_ALL, flags=flags, drives=drives, pose=tuple(HOME), q_cmd=q,
            q_read=q, theta_s=now, jitter_p50_ms=0.0, jitter_p99_ms=0.0, jitter_max_ms=0.0, ticks=self.ticks, overruns=0, trips=0,
            cfg=self.bench.crc(), t_read=(now,) * 6, board_now_s=now, board_off_s=0.0, link_s=now, relabels=(0,) * 6, fw=1,
        )  # fmt: skip


class _Machine(RtMachine):
    def __init__(self, bench: Bench, calib: Calib, log: EventLog) -> None:
        super().__init__("/dev/null", calib, Binary("env", Path("sp2-daemon"), present=False), clock=bench.clock, log=log)
        self._client, self._link_lost = cast(Any, bench.daemon), None


class _Runner(RtRunner):
    def turn(self, snap: Telemetry) -> None:
        """One turn of the runner's loop on what the daemon says now."""
        self.on_telemetry(snap)
        self.on_tape([TapeSample(snap.t_s, snap.q_cmd, snap.q_read, 0, 0, snap.qok, snap.t_read, snap.link_s, snap.pose)])
        self.mirror_host()
        self._sync_cal_if_changed()
        self.forward_mode()


class _Time(ManualClock):
    """The product's waits run the runner's step: nothing else moves this time."""

    def __init__(self, bench: Bench) -> None:
        self.bench = bench
        super().__init__()

    def sleep(self, dt: float) -> None:
        super().sleep(dt)
        self.bench.step()


class _Lock:
    """The runner's lock; each time a thread takes it is a moment a Stop may come just before."""

    def __init__(self, bench: Bench, inner: Any) -> None:
        self.bench, self.inner, self.held = bench, inner, threading.local()

    def depth(self) -> int:
        return getattr(self.held, "n", 0)

    def acquire(self, blocking: bool = True, timeout: float = -1) -> bool:
        if self.depth() == 0:
            self.bench.point()
        got = self.inner.acquire(blocking, timeout)
        self.held.n = self.depth() + bool(got)
        return got

    def release(self) -> None:
        self.held.n = self.depth() - 1
        self.inner.release()

    def __enter__(self) -> bool:
        return self.acquire()

    def __exit__(self, *exc: object) -> None:
        self.release()


class _Plan(SimpleNamespace):
    def __call__(self, t: float) -> np.ndarray:
        return HOME.copy()


class Walks:
    """The certify worker: every way is certified, and it stands at home."""

    def __init__(self, bench: Bench) -> None:
        self.bench = bench

    def call(self, name: str, *args: Any, progress: Any = None) -> Any:
        def answer(limit: float) -> Any:
            self.bench.point()
            if name == "script_check":
                return {"bad": None, "peak": 1.0, "cap": 200.0, "k": 1.0, "accel": 1.0}
            return _Plan(T=1.0, Tmin=1.0, binding="x", rate=lambda t: 0.0, start=HOME.copy(), end=HOME.copy())

        return SimpleNamespace(answer=answer, cancel=lambda: None)

    def cancel(self, f: Any) -> None:
        pass


class Wall:
    """The collision wall: the stream targets it was given."""

    def __init__(self, bench: Bench) -> None:
        self.bench, self.mode = bench, None

    def anchor(self, pose: Any) -> None:
        pass

    def feed(self, mode: Any, target: Any) -> None:
        self.mode = mode
        self.stream(target)

    def stream(self, target: Any) -> None:
        if self.bench.live.session.host.mode is self.mode:
            self.bench.asked.append("a stream target")


class Seen(VisionCal):
    """The vision calibration of a camera that sees the plate at home, its encoders right to 0.1 degree."""

    def one(self) -> dict:
        s = self.live.session
        self.live.bench.point()
        read = np.degrees(np.asarray(s.machine.status().q, float) + s.calib.zero_error)
        return {"at": time.time(), "t_exp": time.monotonic(), "ok": True, "trusted": True, "why": None, "rms_px": 0.1, "e_deg": [0.1] * 6, "read_deg": read.tolist(), "plate": HOME.tolist()}  # fmt: skip


class Bench:
    def __init__(self, monkeypatch: Any, calib: Calib, state: str = "on") -> None:
        self.stop_at: tuple | None = None
        self.sites: list[tuple] = []  # the moments met, in order: each the product's own lines on the stack
        self.heard = 0  # the daemon's words up to the Stop's own
        self.stopped = self.armed = False
        self.asked: list[str] = []
        self.quiet = threading.local()
        self.said: list[dict] = []
        self.clock = _Time(self)
        self.daemon = Daemon(self, calib, state)
        log = EventLog(None, self.clock, raw=False)
        plate = SimpleNamespace(geom=lambda name: SimpleNamespace(size=[0.15]))
        plant = SimpleNamespace(home=HOME, signature="sig", rig=rig_of(), ball=None, m=plate)
        twin = SimpleNamespace(built=(plant, None), get=lambda: (plant, None), use=lambda ball: None, close=lambda: None)
        monkeypatch.setattr(realsession, "RtRunner", _Runner)
        self.session = realsession.Session(_Machine(self, calib, log), calib, self.clock, log, twin=cast(Any, twin))
        self.lock = self.session.runner.lock = _Lock(self, self.session.runner.lock)
        lease = LeaseStub(holder=PAGE, clock=lambda: 0.0, last=0.0)
        self.live: Any = RealLive(self.session, MachineSpec("real", "/dev/null"), rig_of(), self.said.append, lease, 1.0)
        self.live.bench, self.live.wall = self, Wall(self)
        self.live.vision = Seen(self.live, rig_of(), worker=SimpleNamespace(close=lambda: None))
        reads = SimpleNamespace(error=None)
        self.live.vision.stream = SimpleNamespace(ended=lambda: False, start=lambda: None, stop=lambda: True, tap=None, error=None, counts={}, reads=reads)  # fmt: skip
        self.live.vision.thread.start()
        monkeypatch.setattr(certify, "planner", lambda signature: Walks(self))
        for _ in range(8):
            self.clock.sleep(0.02)

    def crc(self) -> int:
        return self.session.machine.expect if hasattr(self, "session") else 0

    def step(self) -> None:
        """One turn of the runner's loop (host/served/rtrun.py), at which no Stop is made to come."""
        before, self.quiet.on = getattr(self.quiet, "on", False), True
        try:
            self.daemon.ticks += 1
            self.session.runner.turn(self.daemon.latest_telemetry())
        finally:
            self.quiet.on = before

    def close(self) -> None:
        self.live.vision.stop()

    # the Stop

    def point(self) -> None:
        """A moment at which a Stop may come: the Stop comes if it is the one asked for."""
        if not self.armed or self.stopped or getattr(self.quiet, "on", False):
            return
        at, f = [], sys._getframe(1)
        while f is not None:
            if f.f_code.co_filename.startswith(HOST):
                at.append((f.f_code.co_filename.removeprefix(HOST), f.f_lineno))
            f = f.f_back
        site = tuple(at)
        if site and site not in self.sites:
            self.sites.append(site)
            if site == self.stop_at:
                self.press()

    def press(self) -> None:
        """A Stop from another page, done with as far as this thread lets it: its host side waits for the locks this thread holds."""
        self.stopped, before = True, len(self.daemon.words)
        self.live.command(dict(STOP), OTHER)
        wait_until(lambda: any(w[0] == "stop_confirm" for w in self.daemon.words[before:]), 5, "the Stop reached the board")
        if self.lock.depth() == 0 and not self.live.swap.locked():
            wait_until(lambda: not self.live.stops.pending(), 5, "the Stop was done")
        self.heard, self.then = len(self.daemon.words), self.kept()

    # the command

    def send(self, msg: dict, stop_at: tuple | str | None = None) -> None:
        """The page's command, admitted, queued and run as the command thread runs it; `stop_at`: the moment a Stop comes ("queued": before it is taken up)."""
        self.before = self.kept()
        self.stop_at = stop_at if isinstance(stop_at, tuple) else None
        self.live.command(dict(msg), PAGE)
        if stop_at == "queued":
            self.press()
        self.armed = True
        self.live.run_queued()
        self.rest()

    def rest(self) -> None:
        """Until the jobs the command began, and the Stop, are over; then the runner's next steps."""

        def over() -> bool:
            self.step()
            return not (self.live.recal.running or self.live.vision.busy or self.live.stops.pending())

        wait_until(over, 20, "the command's jobs end")
        self.armed = False
        for _ in range(3):
            self.clock.sleep(0.02)

    # what it did

    def kept(self) -> str:
        """What a calibration write leaves: the file, the session's memory, the machine's client and the board, in one text."""
        f = paths.calibration_path()
        doc = json.loads(f.read_text()) if f.exists() else {}
        m, c = self.session.machine, self.session.calib
        runs = sorted(p.name for p in paths.state_dir().glob("runs/*.json"))
        return json.dumps([{k: doc.get(k) for k in KEPT}, c.zero, c.turns, c.current_ma, m.zeros_unverified, m.turns_proven, self.daemon.turns, runs], default=str)  # fmt: skip

    def acts(self) -> list[str]:
        """What moved, energized or wrote since the Stop (no Stop: since the command)."""
        out = []
        words = self.daemon.words[self.heard :]
        for cmd, p in words:
            if energizes(cmd, p):
                out.append(f"power {p.get('action', 'motor on')}")
            elif cmd in ("start_trajectory", "start_recovery", "pose"):
                out.append("a motion")
        if not isinstance(self.session.host.mode, Hold):
            out.append(f"the mode {self.session.host.mode.label}")
        if self.live.vision.follow.on:
            out.append("Follow")
        if self.kept() != self.before:
            out.append("a write")
        return out
