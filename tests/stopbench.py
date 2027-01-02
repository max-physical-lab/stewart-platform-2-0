"""A served machine with only its edges stood in for, and a Stop at any moment of a command's way through it.

Real: the hub's command path (`RealLive.command`, its queue, `realcmd.run`, the handler), the session, the runner, the machine client and the calibration
file. Stood in for: sp2-daemon (`Daemon` keeps every word it hears and answers as the board would), the certify worker, the camera's stills, the collision
wall and the plant. The time is the test's: a wait of the product runs the runner's step."""

from __future__ import annotations

from collections.abc import Callable
import contextlib
import json
import math
import sys
import threading
import time
from pathlib import Path
from types import SimpleNamespace
from typing import Any, cast

import numpy as np

from core import paths
from hwc.ops import durable
from core.rig import rig_of
from hwc.motor.eventlog import EventLog
from host.calrun import zerocheck
from host.camera.visioncal import VisionCal
from host.link.calmodel import Calib
from hwc.motor.conn import RtRpcRefused
from hwc.motor.daemonbin import Binary
from host.rtclient.machine import RtMachine
from hwc.motor.protocol import FLAG_CLEARABLE, FLAG_LINK_UP, FLAG_TRIM_FROZEN, TapeSample, Telemetry
from host.safety import certify
from host.served import realhold, realscripts, realsession, realwatch, recalwait
from host.served.reallive import RealLive
from host.served.rtrun import RtRunner
from hwc.serve.machine.modes import Hold
from host.session.machsel import MachineSpec
from kin.crank import CrankIK
from space.scene import home_pose
from tests.livestub import LeaseStub
from tests.manualclock import ManualClock
from tests.waiting import holds_within, wait_until
from hwc.motor.linkvocab import MPWR_ON, MPWR_QUERY, NO_TURN
from host.base.machines import QOK_ALL

PAGE, OTHER = 1, 2  # the page whose command is under test, and the page that presses Stop
# How a Stop comes: the power Stop, the same taken in but run only after the command and its jobs are over (its thread waits for a processor, or for the
# Stop ahead of it), and the Stop of a script, which sends the board nothing of its own.
STOPS = {
    "stop": {"type": "power", "action": "stop"},
    "stop, run late": {"type": "power", "action": "stop"},
    "stopScript": {"type": "stopScript"},
}
HOME = np.asarray(home_pose(), float)
CRANKS = tuple(map(float, CrankIK(rig_of()).solve(HOME)))
HOST = str(Path(realhold.__file__).parents[1]) + "/"
# What a calibration says (its revs and journal change with a write that is undone too).
KEPT = ("zero", "turns", "current_ma", "legmap", "sign")
LAST = "behind a start's last check"  # (a moment: what goes in with its mode is put in, and the daemon is told)
# The last check of the Stop count is behind a word that the machine's client is sending here (a slow read between that check and the call is not: #242).
SENDING = {f.__code__ for f in (RtMachine.power, RtMachine.motor_power, RtMachine.origin)}


def acting(cmd: str, p: dict) -> str | None:
    """What a word to the daemon does, when it energizes or moves the machine."""
    if cmd == "power" and p["action"] in ("enable", "clear", "reboot"):
        return f"power {p['action']}"
    if cmd == "mpwr" and p["level"] == MPWR_ON:
        return "power motor on"
    return {"start_trajectory": "a path", "start_recovery": "a path", "pose": "a pose"}.get(cmd)


def moves(did: str | None) -> bool:
    return did in ("a path", "a pose")


class Daemon:
    """sp2-daemon as the hub sees it: each word it took, in order, and the telemetry a board in that state sends. It takes no motion unless the drives are
    on (rtcore rt_loop.rs `driving_allowed`); a motion thaws the trim and a Stop freezes it (rtcore engine/trim.rs). A Stop is seen in the telemetry only
    once the command under test is over: the hub may not lean on that."""

    connected, rx_error = True, None

    def __init__(self, bench: Bench, calib: Calib, state: str) -> None:
        self.bench, self.state, self.supply = bench, state, True
        self.words: list[tuple[str, dict]] = []
        self.turns, self.frozen, self.ticks = list(calib.turns), False, 0

    def rpc(self, cmd: str, params: dict | None = None, timeout_s: float = 0.0) -> str:
        p = params or {}
        self.bench.point(word=(cmd, p))  # (a Stop here reaches the board ahead of this word)
        if moves(acting(cmd, p)):
            if self.state != "on":
                raise RtRpcRefused(f"{cmd}: the drives are {self.state}")
            self.frozen = False
        self.words.append((cmd, p))
        if cmd in ("stop", "stop_confirm"):
            self.state = "stopped" if self.state in ("on", "stopped") else self.state
            self.frozen = True
        elif cmd == "power":
            self.state = "on" if p["action"] == "enable" else "off"
        elif cmd == "mpwr":
            self.supply = self.supply if p["level"] == MPWR_QUERY else p["level"] == MPWR_ON
            return f"on={'true' if self.supply else 'false'} ms=1 dwell_ms=0"
        elif cmd == "origin":
            self.turns = [k if k != NO_TURN else self.turns[i] for i, k in enumerate(p["turns"])]
        elif cmd == "freeze_trim":
            self.frozen = True
        return "ok"

    def begin_rpc(self, cmd: str, params: dict | None = None, timeout_s: float = 2.0) -> Any:
        try:
            said, refused = self.rpc(cmd, params), None
        except RtRpcRefused as e:
            said, refused = "", e

        def wait() -> str:
            if refused is not None:
                raise refused
            return said

        deadline = time.monotonic() + timeout_s
        return SimpleNamespace(wait=wait, answered=lambda: wait() == said, cancel=lambda: None, deadline=deadline)

    def load_trajectory(self, traj_id: int, dt: float, poses: Any, **_: Any) -> None:
        self.rpc("load_trajectory")

    def send_pose_target(self, pose: Any, ttl_s: float | Callable[[], float | None]) -> bool:
        if callable(ttl_s) and ttl_s() is None:
            return False
        with contextlib.suppress(RtRpcRefused):  # (a target is sent without an answer)
            self.rpc("pose")
        return True

    def latest_telemetry(self) -> Telemetry:
        self.bench.point()
        now, flags = self.bench.clock.now(), FLAG_LINK_UP | FLAG_TRIM_FROZEN * self.frozen
        state = "on" if self.state == "stopped" and self.bench.armed else self.state
        drives = ("on" if state in ("on", "stopped") else "off",) * 6
        if state == "fault":
            flags |= FLAG_CLEARABLE
        q = CRANKS
        return Telemetry(
            t_s=now, state=state, board_state=state, mode_kind="Hold", qok=QOK_ALL, flags=flags, drives=drives, pose=tuple(HOME), q_cmd=q,
            q_read=q, theta_s=now, jitter_p50_ms=0.0, jitter_p99_ms=0.0, jitter_max_ms=0.0, ticks=self.ticks, overruns=0, trips=0,
            cfg=self.bench.crc(), t_read=(now,) * 6, board_now_s=now, board_off_s=0.0, link_s=now, relabels=(0,) * 6, fw=1,
        )  # fmt: skip


class _Machine(RtMachine):
    def __init__(self, bench: Bench, calib: Calib, log: EventLog) -> None:
        super().__init__(
            "/dev/null", calib, Binary("env", Path("sp2-daemon"), present=False), clock=bench.clock, log=log
        )
        self._client, self._link_lost, self._link_off = cast(Any, bench.daemon), None, 0.0


class _Runner(RtRunner):
    def turn(self, snap: Telemetry) -> None:
        """One turn of the runner's loop (hwc/serve/machine/runner.py `_loop`) on what the daemon says now."""
        self.on_telemetry(snap)
        self.on_tape(
            [TapeSample(snap.t_s, snap.q_cmd, snap.q_read, 0, 0, snap.qok, snap.t_read, snap.link_s, snap.pose)]
        )
        self.mirror_host()
        self.orders.step()


class _Time(ManualClock):
    """The product's waits run the hub's other loops: nothing else moves this time."""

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
        self.asking = 0  # threads that wait for it, or are about to take it

    def depth(self) -> int:
        return getattr(self.held, "n", 0)

    def acquire(self, blocking: bool = True, timeout: float = -1) -> bool:
        if self.depth() == 0:
            self.bench.point()
        self.asking += 1
        got = self.inner.acquire(blocking, timeout)
        self.asking -= 1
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
        def answer(limit: float = 0.0) -> Any:
            self.bench.point()
            if name == "script_check":
                return {"bad": None, "peak": 1.0, "cap": 200.0, "k": 1.0, "accel": 1.0}
            return _Plan(T=1.0, Tmin=1.0, binding="x", rate=lambda t: 0.0, start=HOME.copy(), end=HOME.copy())

        return SimpleNamespace(answer=answer, cancel=lambda: None, done=lambda: True)

    def cancel(self, f: Any) -> None:
        pass

    def waiting(self, f: Any) -> None:
        return None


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
        s, b = self.live.session, self.live.bench
        b.asked.append("a still")
        b.point()
        read = np.degrees(np.asarray(s.machine.status().q, float) + s.calib.zero_error)
        return {"at": time.time(), "t_exp": time.monotonic(), "ok": True, "trusted": True, "why": None, "rms_px": 0.1, "e_deg": [0.1] * 6, "read_deg": read.tolist(), "plate": HOME.tolist()}  # fmt: skip


class Bench:
    def __init__(self, monkeypatch: Any, calib: Calib, state: str = "on") -> None:
        self.mp = monkeypatch
        self.sites: list[tuple] = []  # the moments met, in order: each the product's own lines on the stack
        self.stop_at: tuple | None = None
        self.armed = False  # the command under test is under way
        self.pressing = self.stopped = False  # the Stop is being sent; it came
        self.how, self.mode, self.then = "stop", None, None  # which of STOPS; the mode, and what was kept, as it came
        self.asked: list[str] = []  # what went to the ball's target and to the stream's wall, and the camera's stills
        self.begun = 0, 0, 0  # how many words, asks and messages to the pages there were at the command
        self.revs = 0, 0  # the calibration file's rev at the command, and at the Stop
        self.since = 0, 0  # how many words and asks there were at the Stop (at the command, until one comes)
        self.sent = False  # the Stop came as a power word was on its way out
        self.passing = False  # it came as a motion's start, or a stream's next target, was on its way out
        self.whole = False  # the Stop came inside the command's own critical section
        self.go = threading.Event()  # a Stop that runs late may run
        self.go.set()
        self.late: list[str] = []  # the modes seen driving once the Stop was done, or that it was not done
        self.stepping, self.meeting = threading.RLock(), threading.Lock()
        self.said: list[dict] = []
        self.done: dict | None = None  # what a run with no Stop left (the table's fixture)
        self.did: list[str] = []  # what it did since the Stop (the table's fixture)
        self.clock = _Time(self)
        self._make_session(calib, state)
        self._make_live()
        self._patch_edges()
        for _ in range(8):
            self.clock.sleep(0.02)

    def _make_session(self, calib: Calib, state: str) -> None:
        self.daemon = Daemon(self, calib, state)
        log = EventLog(None, self.clock)
        plate = SimpleNamespace(geom=lambda name: SimpleNamespace(size=[0.15]))
        plant = SimpleNamespace(home=HOME, signature="sig", rig=rig_of(), ball=None, m=plate)
        twin = SimpleNamespace(
            built=(plant, None), get=lambda: (plant, None), use=lambda ball: None, close=lambda: None
        )
        self.mp.setattr(realsession, "RtRunner", _Runner)
        self.session = realsession.Session(_Machine(self, calib, log), calib, self.clock, log, twin=cast(Any, twin))
        self.lock = _Lock(self, self.session.runner.lock)
        cast(Any, self.session.runner).lock = self.lock
        with self.lock:
            self.session.runner.orders.hold(None)  # (as the runner's start does)
        install = self.session.runner.orders.install
        self.session.runner.orders.install = lambda ready, go_in: install(ready, lambda: (self.point(LAST), go_in())[1])

    def _make_live(self) -> None:
        lease = LeaseStub(holder=PAGE, clock=lambda: 0.0, last=0.0)
        self.live: Any = RealLive(
            self.session, MachineSpec("real", "/dev/null"), rig_of(), self.said.append, lease, 1.0
        )
        self.live.bench, self.live.wall = self, Wall(self)
        run = self.live.run_command
        self.live.run_command = lambda *a: (self.point("taken up"), run(*a))[1]
        self.live.vision = Seen(self.live, rig_of(), worker=SimpleNamespace(close=lambda: None))
        cast(Any, self.live.vision).stream = SimpleNamespace(
            ended=lambda: False, start=lambda: None, stop=lambda: True, tap=None, error=None, counts={}, reads=SimpleNamespace(error=None), tau=0.02, tau_sd=math.nan
        )  # fmt: skip
        self.live.vision.thread.start()
        self.session.machine.zeros_unverified = zerocheck.flags(
            json.loads(paths.calibration_path().read_text()).get("zeros")
        )

    def _patch_edges(self) -> None:
        monkeypatch = self.mp
        monkeypatch.setattr(certify, "planner", lambda signature: Walks(self))
        monkeypatch.setattr(recalwait, "POLL_S", 0.001)  # (it looks at the machine in real time)
        monkeypatch.setattr(realscripts, "VERDICTS", {})
        write = durable.replace_file

        def written(path: Any, *a: Any, **k: Any) -> Any:
            """A durable write of the calibration file, with a moment behind it."""
            got = write(path, *a, **k)
            if Path(path) == paths.calibration_path():
                self.point()
            return got

        monkeypatch.setattr(durable, "replace_file", written)
        start = threading.Thread.start

        def begin(t: threading.Thread) -> None:
            self.point(begins=True)
            if self.pressing and not self.go.is_set():
                run = t.run
                t.run = lambda: (self.go.wait(), run())[1]
            start(t)

        monkeypatch.setattr(threading.Thread, "start", begin)

    def crc(self) -> int:
        return self.session.machine.expect if hasattr(self, "session") else 0

    def step(self) -> None:
        """One turn of the hub's other loops: the daemon's telemetry, the runner, the watchdog."""
        with self.stepping:
            self.daemon.ticks += 1
            cast(Any, self.session.runner).turn(self.daemon.latest_telemetry())
            if hasattr(self, "live"):
                realwatch.watch(self.live)
                mode = self.session.host.mode
                new = mode is not self.mode and not self.whole
                if self.stopped and not isinstance(mode, Hold) and (new or not self.live.stops.pending()):
                    self.late.append(f"{mode.label} drives")

    def close(self) -> None:
        self.live.vision.stop()

    # the Stop

    def point(self, name: str | None = None, word: tuple[str, dict] | None = None, begins: bool = False) -> None:
        """A moment at which a Stop may come (`word`: just ahead of this word to the daemon; `begins`: of a thread the loops start): it comes if this is the one
        asked for."""
        if not self.armed or self.stopped:
            return
        at, sent, f = self._walk(name, word is not None and "action" in word[1])
        passing = self._passing(name, word)
        if begins and f is None:
            return  # (outside the loops a thread is a pool's: whether one begins depends on what ran before)
        if f is not None and name is None and not begins and isinstance(self.session.host.mode, Hold):
            return  # (the loops: they do nothing of the command's until it has installed a mode)
        site = (name,) if name else tuple(at)
        with self.meeting:
            if not site or site in self.sites:
                return
            self.sites.append(site)
        if site == self.stop_at:
            self.sent, self.passing = sent, passing
            self.press()

    def _passing(self, name: str | None, word: tuple[str, dict] | None) -> bool:
        return name == LAST or word is not None and moves(acting(*word))

    def _walk(self, name: str | None, sent: bool) -> tuple[list, bool, Any]:
        """The product frames above point's caller (`sent` when one of them is sending a power word)."""
        at, f = [], sys._getframe(2)
        while name is None and f is not None and f.f_code is not Bench.step.__code__:
            if f.f_code.co_filename.startswith(HOST):
                at.append((f.f_code.co_filename.removeprefix(HOST), f.f_lineno))
            sent |= f.f_code in SENDING
            f = f.f_back
        return at, sent, f

    def press(self) -> None:
        """A Stop from another page, done with as far as this thread lets it: its host side waits for the locks this thread holds."""
        self.mode, before = self.session.host.mode, len(self.daemon.words)
        self.stopped = True
        self.whole = self.lock.depth() > 0 or self.live.swap.locked()
        if self.how == "stop, run late":
            self.go.clear()
        self.pressing = True
        self.live.command(dict(STOPS[self.how]), OTHER)
        self.pressing = False

        def far() -> bool:
            if self.how == "stop" and all(w[0] != "stop_confirm" for w in self.daemon.words[before:]):
                return False  # (the board is told first, whoever holds a lock)
            waits = self.whole and (self.lock.asking > 0 or self.live.swap.locked())
            return waits or not self.go.is_set() or not self.live.stops.pending()

        # said, not raised: the product under test would answer the error itself
        if not holds_within(far, 5, interval=0.001):
            self.late.append("the Stop, not done in 5 s")
        self.since, self.then = (len(self.daemon.words), len(self.asked)), self.kept()
        self.revs = self.revs[0], self.rev()

    # the command

    def first(self, msg: dict) -> None:
        """A command before the one under test."""
        self.live.command(dict(msg), PAGE)
        self.live.run_queued()
        self.rest()

    def send(self, msg: dict, stop_at: tuple | None = None, how: str = "stop") -> None:
        """The page's command, admitted, queued and run as the command thread runs it; `stop_at`: the moment a Stop comes, `how`: which of STOPS."""
        self.how = how
        self.stop_at, self.since, self.before = stop_at, (len(self.daemon.words), len(self.asked)), self.kept()
        self.begun, self.revs = (*self.since, len(self.said)), (self.rev(), self.rev())
        admit, put = self.live.stops.admit, self.live.inbox.put

        def admitted(*a: Any) -> Any:
            self.live.stops.admit = admit
            why, self.armed = admit(*a), True
            self.point("admitted")
            return why

        def stamped(page: Any, m: dict) -> Any:
            self.live.inbox.put = put
            self.point("stamped")
            return put(page, m)

        self.live.stops.admit, self.live.inbox.put = admitted, stamped
        self.live.command(dict(msg), PAGE)
        self.point("queued")
        self.live.run_queued()
        self.rest()

    def rest(self) -> None:
        """Until the jobs the command began, and the Stop, are over; then the loops' next steps."""

        def over() -> bool:
            self.clock.sleep(0.02)
            parks = self.live.idle.worker
            if self.live.recal.running or self.live.vision.busy or (parks is not None and parks.is_alive()):
                return False
            self.go.set()
            return not self.live.stops.pending()

        for armed in (self.armed, False):  # (first the loops' moments with whatever the command's last job has left)
            wait_until(over, 20, "the command's jobs end", interval=0.001)
            self.armed = armed
            for _ in range(3):
                self.clock.sleep(0.02)

    # what it did

    def kept(self) -> dict:
        """What a calibration write leaves: the file, the session's memory, the machine's client and the board."""
        f = paths.calibration_path()
        doc = json.loads(f.read_text()) if f.exists() else {}
        m, c, host = self.session.machine, self.session.calib, self.session.host
        runs = {p.name: p.read_text() for p in sorted(paths.state_dir().glob("runs/*.json"))}
        now = {k: doc.get(k) for k in KEPT} | {
            "session": [c.zero, c.turns, c.current_ma],
            "behind the file": [k for k, w in doc.get("host_writes", {}).items() if w["rev"] > c.rev],
            "host": host.cal,
            "runs": runs,
            "board": [m.expect, self.daemon.turns],
            "doubt": [m.zeros_unverified, m.turns_proof.proven, doc.get("zeros")],
            "held": [m.hold_enable, doc.get("pending")],
        }
        return json.loads(json.dumps(now, default=str))

    def rev(self) -> int:
        """The calibration file's rev: a write that is taken back moves it too."""
        return json.loads(paths.calibration_path().read_text())["rev"]

    def acts(self, done: dict | None = None, again: bool = False) -> list[str]:
        """What moved, energized or wrote since the command was sent, or since the Stop. `done`: what the command keeps when no Stop comes; `again`: its
        power word may still go once it runs, with another Stop said behind it."""
        words, out = self.daemon.words[self.since[0] :], [*dict.fromkeys(self.late)]
        self._asked_after(out)
        self._words_after(out, words, again)
        self._rest_after(out, words, done)
        return out

    def _asked_after(self, out: list[str]) -> None:
        asked = self.asked[self.since[1] :]
        if self.stopped and "a still" in asked:
            asked.remove("a still")  # (a camera job ends with the still it is at)
        if not self.whole or not isinstance(self.session.host.mode, Hold):
            out += asked

    def _words_after(self, out: list[str], words: list, again: bool) -> None:
        # one word that was on its way out as the Stop came may still go, if what ends it comes behind it: a power word's stop, a motion's hold (#2077)
        power, motion = ("stop",) if self.sent or again else (), ("hold", "stop") if self.passing else ()
        for i, (cmd, p) in enumerate(words):
            if (did := acting(cmd, p)) is None:
                continue
            if any(w[0] in (motion if moves(did) else power) for w in words[i:]):
                power = motion = ()
                continue
            out.append(did)

    def _rest_after(self, out: list[str], words: list, done: dict | None) -> None:
        self._origin_after(out, words)
        self._mode_after(out)
        now = self._write_after(out, done)
        self._silent_after(out, now)

    def _origin_after(self, out: list[str], words: list) -> None:
        frames = [sum(w[0] == "origin" for w in ws) for ws in (self.daemon.words[self.begun[0] : self.since[0]], words)]
        # an ORIGIN the Stop found done, or on its way out, is taken back by another
        if frames[1] > frames[0] + 2 * self.sent:
            out.append("an ORIGIN")

    def _mode_after(self, out: list[str]) -> None:
        if not isinstance(self.session.host.mode, Hold):
            out.append(f"the mode {self.session.host.mode.label}")
        refused = any(m["type"] == "refused" and m.get("to") == OTHER for m in self.said)
        if refused and (self.passing or not isinstance(self.mode, Hold | None)):
            out.append("a Stop refused while something drove")

    def _write_after(self, out: list[str], done: dict | None) -> dict:
        if self.stopped and not (self.daemon.frozen and self.session.host.freeze.value):
            out.append("the trim, not frozen")
        now = self.kept()
        if self.stopped and self.rev() > self.revs[1] == self.revs[0] and not self.whole:
            out.append("a write to the file, begun after it")
        # a write the Stop found done, or in its last section, is whole; any other is undone
        if now != self.before and not (now == done and (self.whole or now == self.then)):
            out += [f"a write: {k}" for k in now if now[k] != self.before[k]]
        return now

    def _silent_after(self, out: list[str], now: dict) -> None:
        did = [w for w in self.daemon.words[self.begun[0] :] if acting(*w)] or self.asked[self.begun[1] :]
        if self.stopped and not did and now == self.before:
            if all(m.get("to") == OTHER for m in self.said[self.begun[2] :]):
                out.append("not a word to its page, and it did nothing")
