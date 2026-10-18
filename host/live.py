"""The live session: the simulated machine and its host against the wall clock.

One session per server (host/server.py), shared by every open control page.
A thread runs host + SimMachine + camera (host/runner.py) in chunks: each
~4 ms of wall time advances the simulated clock by that time × `timescale`
(at most MAX_CHUNK at once, so commands stay responsive, and at most half a
frame's wall of advancing, so frames keep coming on a slow computer); if
this computer cannot keep up, simulated time runs slower (rt < 1) instead
of skipping steps. Commands from the pages are applied between chunks, on the session
thread (a bad one is answered with an error and changes nothing else; a
move certified as a way out of a rest outside the motion space takes
seconds, the simulated clock and the frames waiting: host/safety.py);
frames (~60 Hz) go out through `emit`. The machine powers up cold: off,
lying on its stops (host/firmware.py); a failing step or frame rebuilds it
as it was (on at pose 0, or cold), an error; failing again within RETRY s of
simulated time stops the session (fatal). The wall-clock loop: host/clock.py.

The protocol (commands, replies, hello, frames) is host/report.py's.
"""

from __future__ import annotations

import copy
import math
import queue
import threading
from dataclasses import replace

import numpy as np

from balance.ball import BALLS
from balance.control import Balancer, ControlSpec, pivot
from balance.plant import Plant
from balance.scenarios import lag
from balance.sensor import Sensor

from .host import Hold, Host
from .machine import SimMachine, calibrate, machine_clocks
from .modes import Balance
from .motion import Motion, as_pose
from .plan import RPM_MAX, plan_move
from . import clock, report, world
from .runner import Runner
from .usb import Link
from .safety import Safety
from .scripts import SCRIPTS, ScriptRun

RATE = 800.0  # Hz, host ticks
MODES = ("idle", "stream", "move", "script", "balance")
MAX_K = 4.0  # fastest timescale
SPEC = ControlSpec()  # the balancer's
# what _build replaces
SESSION = ("ball", "plant", "host", "sensor", "runner", "lag", "mode", "target_by", "rt", "rt_sim", "rt_wall",
           "rt_max", "rt_adv", "rt_over", "rt_chunks", "rt_emit", "resynced", "spec", "entering", "held")
LANDING = 1.5  # s an unpowered machine is left to fall onto its stops before it boots


class Live:
    rate, spec, max_k = RATE, SPEC, MAX_K

    def __init__(self, rig: dict, emit, ball: str = "golf", powered: bool = False, seed=None):
        """`seed`: the machine (its magnets, clocks), its USB link and the world's hand, drawn from it."""
        self.rig, self._out, self.ball = rig, emit, ball
        self.inbox: queue.Queue = queue.Queue()
        self.k = 1.0
        self.cost = None  # this computer's wall s per simulated s of advancing (host/clock.py chunk), kept
        self.paused = False  # no page watching (host/server.py): simulated time stands still
        self.rng = np.random.default_rng(seed)
        self.motion: Motion | None = None
        self.safety: Safety | None = None  # the motion space (twin/space.py, in this process): built once
        self.lags, self.landed = {}, {}  # per ball: the fitted lag; the state an unpowered machine falls to
        self.abs0 = self.rng.uniform(0, 2 * np.pi, 6)  # the machine's: each drive's magnet at pose 0 (0x35)
        self.cal = None  # its factory calibration: measured on its first cold build, kept (host/machine.py calibrate)
        self._stop = threading.Event()
        self.thread = threading.Thread(target=clock.run, args=(self,), name="live", daemon=True)
        self._build(ball, powered)  # here, not on the thread: hello() needs it

    # ---- the pages' side ----
    def start(self) -> None:
        self.thread.start()

    def stop(self) -> None:
        self._stop.set()
        self.thread.join(timeout=2)

    def command(self, msg, page=None) -> None:
        """A command from `page` (its answers go to it alone)."""
        self.inbox.put((page, msg))

    def emit(self, msg: dict) -> None:
        if not self._stop.is_set():  # a stopped session says nothing more
            self._out(msg)

    def hello(self) -> dict:
        return report.hello(self)

    # ---- the session thread ----
    def _build(self, ball: str, powered: bool) -> None:
        """A new machine with `ball`, idle; all or nothing (a failure keeps the old one). Powered:
        booted, on at pose 0; else just powered up: off, lying on its stops where it fell."""
        if ball not in BALLS:
            raise ValueError(f"ball {ball!r}: one of {list(BALLS)}")
        clocks, tim = machine_clocks(self.rng)  # each drive's and the G474's own
        if powered:
            p = Plant(ball, clocks=clocks, abs0=self.abs0)
            machine = SimMachine(p, speed=RPM_MAX, tim=tim)
        else:  # the factory calibration knows the landing pose (controller-g474.md §6 step 3)
            p = Plant(ball, clocks=clocks, powered=False, abs0=self.abs0)
            at_zero = calibrate(p, np.zeros(p.n)) if self.cal is None else None  # the factory's 0x35 at pose 0
            if ball in self.landed:  # the same fall again: where it ended (deterministic)
                p.restore(*self.landed[ball])
            else:
                p.advance(LANDING)
                self.landed[ball] = p.snapshot()
            if at_zero is not None:  # the factory: this machine's first fall, read off its encoders, kept
                self.cal = replace(at_zero, land=p.cranks()[0] - p.q0)
            machine = SimMachine(p, speed=RPM_MAX, cal=self.cal, tim=tim)
        host = Host(p.rig, RATE)
        sensor = Sensor(p)
        link = Link(np.random.default_rng(self.rng.integers(2**63)), (tim[0], p.t + tim[1]), machine.status())
        runner = Runner(host, machine, sensor, link=link)  # the PC's tick and USB as on the real machine
        motion = self.motion or Motion(self.rig, RATE)  # its models take a second: kept
        if self.safety is None or self.safety.space.srv.signature != p.signature:  # npm run space since: anew
            old, self.safety = self.safety, Safety(p.signature)  # refuses a plant built for another space
            if old is not None:  # only once the new one stands (a failure keeps the old session whole)
                old.close()
        tau = self.lags[ball] = self.lags.get(ball) or lag(ball)  # fitted once per ball (~1 s)
        self.ball, self.plant, self.host, self.sensor, self.runner, self.motion, self.lag = (
            ball, p, host, sensor, runner, motion, tau)
        self.spec = replace(SPEC, tilt_max=min(SPEC.tilt_max, p.tilt_cap))  # the cap certified at home
        motion.plan = None
        motion.filter.reset(np.zeros(6))
        self.mode, self.target_by, self.resynced = "idle", None, 0
        self.entering = self.held = None  # a stream's way into the space, and its waiting target
        self.rt, self.rt_sim, self.rt_wall = self.k, 0.0, 0.0
        self.rt_max = None  # not measured yet
        self.rt_adv = self.rt_over = self.rt_emit = 0.0
        self.rt_chunks = 0

    def _set_mode(self, mode: str) -> None:
        """The host in `mode`; all or nothing (built before anything changes)."""
        if mode not in MODES:
            raise ValueError(f"mode {mode!r}: one of {MODES}")
        h, p = self.host, self.plant
        state = self.runner.machine.status().state  # now, not as of the last tick
        if mode != "idle" and h.lost:
            raise ValueError(f"not while the pose is unknown: {h.lost}")
        if mode != "idle" and state != "on":
            raise ValueError(f"the machine is {state}: Enable it first")
        entry = None  # a stream from outside the space: the way out to home first (certified as a move)
        if mode == "stream":
            try:
                self.safety.start(h.setpoint)  # certified from where the host is (a move cut short: mid-way)
            except ValueError:  # motion's plan and filter advance only while it is the host's mode
                if h.mode is self.motion and (self.motion.plan is not None or self.motion.filter.moving()):
                    raise ValueError("still moving outside the motion space: Stream once it has settled") from None
                self.safety.move(h.setpoint, p.home)
                entry = plan_move(self.motion.planner, RATE, h.setpoint, p.home, 0.5)  # before anything changes
        if mode in ("stream", "move"):
            new = self.motion
        elif mode == "balance":
            policy = Balancer(p.ball.k, pivot(p), self.spec)
            self.safety.move(h.setpoint, p.home)  # it balances about home: the way there certified like a move
            there = plan_move(self.motion.planner, RATE, h.setpoint, p.home, 0.5), self.runner.next
            new = Balance(policy, p.ball.k, p.ball.radius * 1e3, self.sensor.cam, lag=self.lag, log=False,
                          base=p.home, approach=there)
        else:
            new = Hold(h.setpoint)
        if mode != "stream":
            self.safety.limit = None  # a stream's
        if new is self.motion and h.mode is not self.motion:  # between stream and move it carries on
            self.motion.plan = None
            self.motion.filter.reset(h.setpoint)
            self.target_by = None
        p.wrench[:] = 0
        self.mode, h.mode = mode, new
        self.entering = self.held = None
        if entry is not None:  # streamed targets wait (held) until the move is in (_power)
            self.motion.plan, self.motion.t0 = entry, self.runner.next
            self.motion.t, self.entering = self.runner.next, entry.end

    def _sim(self, msg: dict) -> None:
        p, act = self.plant, msg["action"]
        if act == "timescale":
            k = float(msg["k"])
            if not (math.isfinite(k) and 0 < k <= MAX_K):
                raise ValueError(f"timescale {msg['k']!r}: want 0 < k ≤ {MAX_K}")
            self.k = self.rt = k  # rt: until frames say otherwise, keeping up
            self.rt_sim = self.rt_wall = self.rt_adv = self.rt_over = self.rt_chunks = 0  # a window at one k
            return
        if act in ("reset", "kind"):  # all or nothing: the old machine back if its mode fails on the new one
            m = self.motion
            saved = {k: getattr(self, k) for k in SESSION}, m.plan, copy.copy(m.filter)  # reset() rebinds its arrays
            try:
                on = act == "kind" and self.host.power == "on"  # a new ball, the machine as it was; reset: power-cycled
                self._build(msg["kind"] if act == "kind" else self.ball, on)
                self._set_mode(saved[0]["mode"] if on else "idle")
            except Exception:
                self.__dict__.update(saved[0])
                m.plan, m.filter = saved[1], saved[2]
                raise
            return
        world.ball(p, self.runner, self.rng, act, msg)

    def _apply(self, msg: dict, page=None) -> None:
        if not isinstance(msg, dict):
            raise ValueError(f"a command is a JSON object, not {type(msg).__name__}")
        kind, h = msg["type"], self.host
        if kind == "mode":
            self._set_mode(msg["mode"])
        elif kind == "stream":
            if self.mode != "stream":
                raise ValueError("stream: switch to Stream first")
            if self.entering is not None:  # on the way into the space: the latest target waits
                self.held, self.target_by = as_pose(msg["pose"]), page
                return
            if self.motion.plan is not None:  # a move still running under the stream: certified from where it is
                self.safety.start(h.setpoint)
            self.motion.stream(self.safety.stream(as_pose(msg["pose"])))  # as far as the space lets it
            self.target_by = page
        elif kind == "move":
            if self.mode != "move":
                raise ValueError("Go: switch to Move first")
            speed = float(msg["speed"])
            if not 0 < speed <= 1:
                raise ValueError(f"speed {msg['speed']!r}: want 0 < speed ≤ 1 (of the fastest move)")
            target = as_pose(msg["target"])
            if self.motion.plan is None and not self.motion.filter.moving():
                self.safety.move(h.setpoint, target)  # refused out of the space (moving: refused below)
            plan = self.motion.move(h.setpoint, target, speed)
            self.target_by = page
            self.emit({"type": "planned", "to": page, "T": plan.T, "Tmin": plan.Tmin, "binding": plan.binding})
        elif kind == "script":
            if self.mode != "script":
                raise ValueError("Run: switch to Script first")
            if msg["name"] not in SCRIPTS:
                raise ValueError(f"script {msg['name']!r}: one of {list(SCRIPTS)}")
            self.safety.move(h.setpoint, self.plant.home)  # the line home first: certified like a move
            home = plan_move(self.motion.planner, RATE, h.setpoint, self.plant.home, 0.5)
            self.plant.wrench[:] = 0  # a push of the script this one replaces ends with it
            run = h.mode = ScriptRun(msg["name"], home, self.runner.next)
            if run.script.push:
                world.script_push(self.runner, run, lambda: self.host.mode is run)
        elif kind == "stopScript":
            if not isinstance(h.mode, ScriptRun):
                raise ValueError("Stop: no script is running")
            self.plant.wrench[:] = 0
            h.mode = Hold(h.setpoint)
        elif kind == "power":
            if msg.get("action") == "enable" and h.lost:
                raise ValueError(f"not while the pose is unknown: {h.lost}")
            self.runner.machine.power(msg["action"])
        elif kind == "sim":
            self._sim(msg)
        else:
            raise ValueError(f"unknown command {kind!r}")

    def _commands(self) -> None:
        """Every queued command, in order (their own time is not simulated: host/clock.py)."""
        while not self.inbox.empty():
            page, msg = self.inbox.get()
            re = msg.get("type") if isinstance(msg, dict) else None
            try:
                self._apply(msg, page)
            except (ValueError, KeyError, TypeError) as e:
                self.emit({"type": "refused", "to": page, "re": re, "message": f"{e}"})
            except Exception as e:  # noqa: BLE001 — refused, reported; the session goes on
                self.emit({"type": "refused", "to": page, "re": re, "message": f"failed: {type(e).__name__}: {e}"})

    def _power(self) -> None:
        """The mode follows the machine's power: none while it is not on, and
        after it comes on the host holds where it stands (host/host.py)."""
        h = self.host
        if h.resynced != self.resynced or (h.power != "on" and self.mode != "idle"):
            self.resynced = h.resynced
            if self.mode != "idle":
                self.plant.wrench[:] = 0
                self.mode, self.target_by, self.entering, self.held = "idle", None, None, None
                if h.power != "on":
                    h.mode = Hold(h.setpoint)
        if self.entering is not None and self.motion.plan is None:  # a stream's way in has arrived
            try:
                self.safety.start(h.setpoint)
            except (ValueError, RuntimeError) as e:  # refused where it arrived: hold there, no rebuild
                self.mode, self.target_by, h.mode = "idle", None, Hold(h.setpoint)
                self.emit({"type": "error", "message": f"stream: {e}"})
            else:
                if self.held is not None:
                    self.motion.stream(self.safety.stream(self.held))
            self.entering = self.held = None

    def _frame(self) -> dict:
        """The frame now (host/report.py), rt and rt_max updated (host/clock.py rates)."""
        clock.rates(self)
        return report.frame(self)
