"""The live session: the simulated machine and its host against the wall clock.

One session per server (host/server.py), shared by every open control page.
A thread runs host + SimMachine + camera (host/runner.py) in chunks: each
~4 ms of wall time advances the simulated clock by that time × `timescale`
(at most MAX_CHUNK at once, so commands stay responsive, and at most half a
frame's wall of advancing, so frames keep coming on a slow computer); if
this computer cannot keep up, simulated time runs slower (rt < 1) instead
of skipping steps. Commands from the pages are applied between chunks, on the session
thread (a bad one is answered with an error and changes nothing else; a
way out of a rest outside the motion space takes seconds to certify: with
`background` (the server) off this thread, the host ticking meanwhile, else
inline, the simulated clock and the frames waiting: host/certify.py);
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
from collections import deque
from dataclasses import replace

import numpy as np

from balance.ball import BALLS
from balance.control import Balancer, ControlSpec, pivot
from balance.plant import Plant
from balance.scenarios import lag
from balance.sensor import Sensor
from space.scene import stamp

from .host import Hold, Host
from .machine import SimMachine, calibrate, machine_clocks
from .modes import Balance
from .motion import Motion
from .plan import RPM_MAX, plan_path
from . import certify, clock, commands, report, world
from .gate import Gate, admit
from .runner import Runner
from .usb import Link
from .safety import BetweenWalls, Safety

RATE = 800.0  # Hz, host ticks
MODES = ("idle", "stream", "move", "script", "balance")
MAX_K = 4.0  # fastest timescale
SPEC = ControlSpec()  # the balancer's
# what _build replaces
SESSION = ("ball", "plant", "host", "sensor", "runner", "lag", "mode", "target_by", "rt", "rt_sim", "rt_wall",
           "rt_max", "rt_adv", "rt_over", "rt_chunks", "rt_emit", "resynced", "spec", "entering", "held", "throw")
LANDING = 1.5  # s an unpowered machine is left to fall onto its stops before it boots


class Live:
    rate, spec, max_k = RATE, SPEC, MAX_K

    def __init__(self, rig: dict, emit, ball: str = "golf", powered: bool = False, seed=None,
                 background: bool = False):
        """`seed`: the machine (its magnets, clocks), its USB link and the world's hand, drawn from it;
        `background`: ways out certified off the session thread (host/certify.py)."""
        self.rig, self._out, self.ball = rig, emit, ball  # rig: the server's read (host/snapshot.py's); the machine plans on its plant's own
        self.inbox: queue.Queue = queue.Queue()
        self.k = 1.0
        self.cost = None  # this computer's wall s per simulated s of advancing (host/clock.py chunk), kept
        self.gate = Gate()  # shut while no page watches (host/server.py) or the user paused: the thread parks
        self.still: dict | None = None  # the frame the session parked on, paused (host/clock.py): a page joining sees it
        self.keep = None  # where it is kept across a server restart (host/snapshot.py; the server's), or not
        self.fatal = False  # died (host/clock.py): nothing of it is kept
        self.taken = 0  # commands taken while paused
        self.rng = np.random.default_rng(seed)
        self.motion: Motion | None = None
        self.safety: Safety | None = None  # the motion space (twin/space.py, in this process): built once
        self.built = None  # the build products (space/scene.py stamp) the kept models below are of
        self.landed = {}  # per ball: the state an unpowered machine falls to
        self.throws = 0  # throws and drops let go so far: the next one's id
        self.abs0 = self.rng.uniform(0, 2 * np.pi, 6)  # the machine's: each drive's magnet at pose 0 (0x35)
        self.cal = None  # its factory calibration: measured on its first cold build, kept (host/machine.py calibrate)
        self.certifier = certify.Certifier(background, self.gate)
        self.later: deque = deque()  # commands waiting for a way out being certified (host/certify.py)
        self._stop = threading.Event()
        self.thread = threading.Thread(target=clock.run, args=(self,), name="live", daemon=True)
        self._build(ball, powered)  # here, not on the thread: hello() needs it

    # ---- the pages' side ----
    def start(self) -> None:
        self.thread.start()

    def stop(self) -> None:
        """Stop the session thread and wait for it: past this, no plant of this
        session steps (a timeout here once left a stopped session simulating
        on). A chunk or a rebuild in flight finishes first: seconds; with an
        inline certifier (background=False: tests, recordings) a way out being
        walked too (4–16 s), the server's runs in the background."""
        self._stop.set()
        self.certifier.cancel("the session stopped")  # before a parked walk wakes: it stops at once
        self.gate.close()  # a parked thread (and walk) wakes to see it
        if self.thread.is_alive():
            self.thread.join()
        self.certifier.close()
        if self.safety is not None:
            self.safety.wall.close()  # the wall's child process (host/wallgate.py)

    def command(self, msg, page=None) -> None:
        """A command from `page` (its answers go to it alone): Pause and Resume act at once, and
        while paused only some are taken (host/gate.py admit)."""
        if admit(self, msg, page):
            self.inbox.put((page, msg))
            if self.gate.paused:
                self.taken += 1  # what is kept is no longer it (host/snapshot.py keep)
                self.gate.poke()  # the parked thread applies it now, and keeps it (host/clock.py park)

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
        self.certifier.cancel("the machine was rebuilt")  # a restart (host/clock.py): its way out is moot
        clocks, tim = machine_clocks(self.rng)  # each drive's and the G474's own
        built = stamp()  # before the plant reads stewart.xml: a build that lands meanwhile is the next one's
        same = built == self.built  # else a rebuilt machine: its fall, calibration and motion models anew
        landed, cal, motion = (self.landed, self.cal, self.motion) if same else ({}, None, None)
        if powered:
            p = Plant(ball, clocks=clocks, abs0=self.abs0)
            machine = SimMachine(p, speed=RPM_MAX, tim=tim)
        else:  # the factory calibration knows the landing pose (controller-g474.md §6 step 3)
            p = Plant(ball, clocks=clocks, powered=False, abs0=self.abs0)
            at_zero = calibrate(p, np.zeros(p.n)) if cal is None else None  # the factory's 0x35 at pose 0
            if ball in landed:  # the same fall again: where it ended (deterministic)
                p.restore(*landed[ball])
            else:
                p.advance(LANDING)
                landed = {**landed, ball: p.snapshot()}
            if at_zero is not None:  # the factory: this machine's first fall, read off its encoders, kept
                cal = replace(at_zero, land=p.cranks()[0] - p.q0)
            machine = SimMachine(p, speed=RPM_MAX, cal=cal, tim=tim)
        host = Host(p.rig, RATE)
        sensor = Sensor(p)
        link = Link(np.random.default_rng(self.rng.integers(2**63)), (tim[0], p.t + tim[1]), machine.status())
        runner = Runner(host, machine, sensor, link=link)  # the PC's tick and USB as on the real machine
        motion = motion or Motion(p.rig, RATE)  # its models take a second: kept while the build is
        tau = lag(ball)  # fitted once per ball and build (~1 s; balance/scenarios.py)
        if self.safety is None or self.safety.space.srv.signature != p.signature:  # npm run space since: anew
            old, self.safety = self.safety, Safety(p.signature, background=self.certifier.background)  # refuses a plant built for another space
            if old is not None:  # only once the new one stands (a failure keeps the old session whole)
                old.close()
        self.certifier.prepare(p.signature)  # its worker builds meanwhile (host/certify.py)
        self.ball, self.plant, self.host, self.sensor, self.runner, self.motion, self.lag = (
            ball, p, host, sensor, runner, motion, tau)
        self.built, self.landed, self.cal = built, landed, cal
        self.spec = replace(SPEC, tilt_max=min(SPEC.tilt_max, p.tilt_cap))  # the cap certified at home
        motion.plan = None
        motion.filter.reset(np.zeros(6))
        self.mode, self.target_by, self.resynced = "idle", None, 0
        self.entering = self.held = None  # a stream's way into the space, and its waiting target
        self.throw = None  # the last throw or drop (host/pitch.py describe, with its id): this plant's
        self.rt, self.rt_sim, self.rt_wall = self.k, 0.0, 0.0
        self.rt_max = None  # not measured yet
        self.rt_adv = self.rt_over = self.rt_emit = 0.0
        self.rt_chunks = 0

    def _set_mode(self, mode: str, page=None) -> None:
        """The host in `mode`; all or nothing (built before anything changes). Stream from
        outside the space and Balance go home first: certified like a move (_certified)."""
        if mode not in MODES:
            raise ValueError(f"mode {mode!r}: one of {MODES}")
        h, p = self.host, self.plant
        state = self.runner.machine.status().state  # now, not as of the last tick
        if mode != "idle" and h.lost:
            raise ValueError(f"not while the pose is unknown: {h.lost}")
        if mode != "idle" and state != "on":
            raise ValueError(f"the machine is {state}: Enable it first")
        if mode == "stream" and h.mode is self.motion and self.motion.plan is not None:  # a move under way
            self._enter(mode)  # it carries on; the stream starts at its end (_power)
            self.entering = self.motion.plan.end
            return
        if mode == "stream":
            try:
                self.safety.start(commands.rest(self))  # where the host comes to rest (a stream's filter: its target)
            except BetweenWalls:  # in the space, past the fast wall: a move inward, not a way out home
                raise
            except ValueError:  # motion's plan and filter advance only while it is the host's mode
                if h.mode is self.motion and (self.motion.plan is not None or self.motion.filter.moving()):
                    raise ValueError("still moving outside the motion space: Stream once it has settled") from None
                self._certified(page, "mode", {"mode": mode}, p.home, lambda pts: self._enter(mode, pts, way_in=True))
                return
        if mode == "balance":  # it balances about home: the way there certified like a move
            self._certified(page, "mode", {"mode": mode}, p.home, lambda pts: self._enter(mode, pts))
            return
        self._enter(mode)

    def _enter(self, mode: str, points=None, way_in: bool = False) -> None:
        """The host in `mode`, its way there certified (`points`: home's, a way out's
        waypoints between); `way_in`: a stream from outside the space, the way out to
        home first (its targets held until it is in: _power)."""
        h, p = self.host, self.plant
        home = [h.setpoint, *(points[1:] if points is not None else [p.home])]
        entry = plan_path(self.motion.planner, RATE, home, 0.5) if way_in else None  # before any change
        if mode in ("stream", "move"):
            new = self.motion
        elif mode == "balance":
            policy = Balancer(p.ball.k, pivot(p), self.spec)
            there = plan_path(self.motion.planner, RATE, home, 0.5), self.runner.next
            new = Balance(policy, p.ball.k, p.ball.radius * 1e3, self.sensor.cam, lag=self.lag, log=False,
                          base=p.home, approach=there)
        else:
            new = Hold(h.setpoint)
        if mode != "stream":
            self.safety.leave()  # a stream's replies on the way, its limit: dropped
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

    def _still(self) -> bool:
        """The host's setpoint stays where it is until a command moves it: holding, or Motion at rest."""
        m = self.host.mode
        return isinstance(m, Hold) or m is self.motion and self.motion.plan is None and not self.motion.filter.moving()

    def _certified(self, page, re: str, about: dict, target, then) -> None:
        """The straight move from the host's setpoint to `target` certified (host/safety.py),
        then `then(waypoints)`. With a background certifier, a way out (the host resting outside
        the space, holding still) is walked in the worker process, `then` once it is in (host/certify.py)."""
        start = self.host.setpoint.copy()
        if self.certifier.background and self._still() and self.safety.outside(start):
            self.certifier.run(self, page, re, about, start, target, then)  # a way out: on the worker
            return
        then(self.safety.move(start, target))  # inside the space, or moving (a balance, a script): from this instant

    def _sim(self, msg: dict, page=None) -> None:
        p, act = self.plant, msg["action"]
        if act == "preview":  # a throw's predicted flight, to the asking page; nothing changes
            self.emit({"type": "preview", "to": page, "throw": world.preview(p, msg)})
            return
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
        if (info := world.ball(p, self.runner, self.rng, act, msg)) is not None:
            self.throws += 1
            self.throw = {"id": self.throws, "t": p.t, "kind": self.ball, **info}
            self.emit({"type": "throw", "throw": self.throw})

    def _apply(self, msg: dict, page=None) -> None:
        """One command from `page` (raises: refused, nothing changed): host/commands.py."""
        commands.apply(self, msg, page)

    def _commands(self) -> None:
        """Every queued command, in order; those needing the motion space wait for a way out
        being certified (host/certify.py). Their own time is not simulated (host/clock.py).
        Then what the gate certified meanwhile (host/wallgate.py)."""
        certify.commands(self)
        commands.walked(self)

    def _run_command(self, page, msg) -> None:
        commands.run(self, page, msg)

    def _power(self) -> None:
        """The mode follows the machine's power: none while it is not on, and
        after it comes on the host holds where it stands (host/host.py)."""
        h = self.host
        if h.resynced != self.resynced or (h.power != "on" and self.mode != "idle"):
            self.resynced = h.resynced
            self.certifier.cancel("the machine's power")  # it holds no more where the way out starts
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
                pose = None if self.held is None else self.safety.stream(self.held)
                if pose is not None:  # else it comes back through the gate (commands.walked)
                    self.motion.stream(pose)
            self.entering = self.held = None

    def _frame(self) -> dict:
        """The frame now (host/report.py), rt and rt_max updated (host/clock.py rates)."""
        clock.rates(self)
        return report.frame(self)
