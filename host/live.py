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

import threading
from collections import deque
from dataclasses import replace

import numpy as np

from balance.ball import BALLS
from balance.control import ControlSpec
from balance.plant import Plant
from balance.scenarios import lag
from balance.sensor import Sensor
from hwc.serve.gate import Gate
from hwc.serve.inbox import Inbox
from space.scene import stamp

from .host import Hold, Host
from .machine import calibrate, machine_clocks, wired
from balance.whatif import set_j0
from .motion import Motion
from .plan import plan_path
from . import automodes, certify, clock, commands, modectx, progress, rallylive, report, returner
from .policy import POLICY, admit, refusal
from .livestate import Built, camera_sensor
from .runner import Runner
from .rate import RATE  # Hz, the host's ticks (host/rate.py)
from .safety import Safety

from .modereg import MODES  # the one registry of modes (host/modereg.py), published by hello
MAX_K = 4.0  # fastest timescale
SPEC = ControlSpec()  # the balancer's
KF = modectx.KF  # its filter's (host/modectx.py)
LANDING = 1.5  # s an unpowered machine is left to fall onto its stops before it boots


class Live(Built):
    rate, spec, max_k = RATE, SPEC, MAX_K
    kf, lease = KF, None  # the Balance filter's; the hub's lease (host/server.py _with_lease; host/snapshot.py EXTERNAL: not state)
    belief = "lagged"  # the host's plate-pose belief (host/host.py BELIEFS); host/limits.py --belief sets it for a ladder

    def __init__(self, rig: dict, emit, ball: str = "golf", powered: bool = False, seed=None,
                 background: bool = False, fit: dict | None = None):
        """`seed`: the machine (its magnets, clocks), its USB link and the world's hand, drawn from it;
        `background`: ways out certified off the session thread (host/certify.py)."""
        self.rig, self._out, self.ball = rig, emit, ball  # rig: the server's read (host/snapshot.py's); the machine plans on its plant's own
        self.fit = fit  # the calibrated plant's servo fit (host/shadow/plantver.py), None: the nominal plant
        self.inbox = Inbox(POLICY)  # the pages' commands: Stop and Release ahead, a page's stream target coalesced
        self.k = 1.0
        self.cost = None  # this computer's wall s per simulated s of advancing (host/clock.py chunk), kept
        self.gate = Gate()  # shut while no page watches (host/server.py) or the user paused: the thread parks
        self.still: dict | None = None  # the frame the session parked on, paused (host/clock.py): a page joining sees it
        self.keep = None
        self.fatal = False  # died (host/clock.py): nothing of it is kept
        self.taken = 0  # commands taken while paused
        self.rng = np.random.default_rng(seed)
        self.built = None  # the build products (space/scene.py stamp) the kept models below are of
        self.landed = {}  # per ball: the state an unpowered machine falls to
        self.throws = 0  # throws and drops let go so far: the next one's id
        self.return_aim, self.rally_aim = dict(returner.AIM), dict(rallylive.AIM)  # Return's target, Rally's wall (host/commands.py)
        self.abs0 = self.rng.uniform(0, 2 * np.pi, 6)  # the machine's: each drive's magnet at pose 0 (0x35)
        self.cal = None  # its factory calibration: measured on its first cold build, kept (host/machine.py calibrate)
        self.certifier = certify.Certifier(background, self.gate)
        self.later: deque = deque()  # commands waiting for a way out being certified (host/certify.py)
        self._stop = threading.Event()
        self.thread = clock.thread(self)  # holds it weakly: a Thread with `self` in its args is a cycle only gc breaks
        self._build(ball, powered)  # here, not on the thread: hello() needs it

    # ---- the pages' side ----
    def start(self) -> None:
        self.thread.start()

    def stop(self) -> None:
        """Stop the session thread and wait for it: past this, no plant of this session steps (a timeout here once left
        a stopped session simulating on). A chunk or a rebuild in flight finishes first: seconds; with an
        inline certifier (background=False: tests, recordings) a way out being walked too (4–16 s), the server's runs in the background."""
        self._stop.set()
        self.certifier.cancel("the session stopped")  # before a parked walk wakes: it stops at once
        self.gate.close()  # a parked thread (and walk) wakes to see it
        if self.thread.is_alive():
            self.thread.join()
        self.certifier.close()
        getattr(self.sensor, "stop", lambda: None)()  # a real camera's thread (vision/sensor.py); the simulated one has none
        if self.safety is not None:
            self.safety.wall.close()  # the wall's child process (host/wallgate.py)

    def command(self, msg, page=None) -> bool:
        """A command from `page` (its answers go to it alone): Pause and Resume act at once, and while paused
        only some are taken (host/policy.py admit). Whether taken (queued or acted): the lease's (hwc.serve.lease)."""
        if (verdict := admit(self, msg, page)) is True:
            dropped = self.inbox.put(page, msg)  # a flood's, what a Stop made moot: said (hwc.serve.inbox)
            for p, m, why in dropped:
                self._out(refusal(m, why, p))
            if self.gate.paused and all(m is not msg for _, m, _ in dropped):
                self.taken += 1  # what is kept is no longer it (host/snapshot.py keep)
                self.gate.poke()  # the parked thread applies it now, and keeps it (host/clock.py park)
        return bool(verdict)

    def emit(self, msg: dict) -> None:
        if not self._stop.is_set():  # a stopped session says nothing more
            self._out(msg)

    def hello(self) -> dict:
        return report.hello(self)

    def advance_to(self, t: float) -> None:
        """Simulated time to `t` and the mode following the power, as the session loop does a chunk (host/clock.py)."""
        self.runner.advance(t)
        self._power()

    # ---- the session thread ----
    def _build(self, ball: str, powered: bool) -> None:
        """A new machine with `ball`, idle; all or nothing (host/commands.py rebuild: a mode too). Powered:
        booted, on at pose 0; else just powered up: off, lying on its stops where it fell."""
        if (old := self._commit(self._machine(ball, powered))) is not None:
            old.close()

    def _plant(self, ball: str, **kw) -> Plant:
        """The sim hub's plant: nominal, or with the calibration's servo fit and inertia (05 P2.10; host/shadow/plantver.py)."""
        if self.fit is None:
            return Plant(ball, **kw)
        p = Plant(ball, servo=self.fit["servo"], **kw)
        if self.fit["j0"] is not None:
            set_j0(p, self.fit["j0"])
        return p

    def _machine(self, ball: str, powered: bool) -> dict:
        """What _build sets, set on nothing yet (the random stream drawn in its order; put back on a failure)."""
        if ball not in BALLS:
            raise ValueError(f"ball {ball!r}: one of {list(BALLS)}")
        drawn = self.rng.bit_generator.state
        try:
            return self._assemble(ball, powered)
        except BaseException:
            self.rng.bit_generator.state = drawn
            raise

    def _assemble(self, ball: str, powered: bool) -> dict:
        clocks, tim = machine_clocks(self.rng)  # each drive's and the G474's own
        built = stamp()  # before the plant reads stewart.xml: a build that lands meanwhile is the next one's
        same = built == self.built  # else a rebuilt machine: its fall, calibration and motion models anew
        landed, cal, motion = (self.landed, self.cal, self.motion) if same else ({}, None, None)
        progress.step("plant")  # told to the pages waiting for the session (hwc.serve.warming)
        if powered:
            p = self._plant(ball, clocks=clocks, abs0=self.abs0)
            fw = {}
        else:  # the factory calibration knows the landing pose (controller-g474.md §6 step 3)
            p = self._plant(ball, clocks=clocks, powered=False, abs0=self.abs0)
            at_zero = calibrate(p, np.zeros(p.n)) if cal is None else None  # the factory's 0x35 at pose 0
            if ball in landed:  # the same fall again: where it ended (deterministic)
                p.restore(*landed[ball])
            else:
                progress.step("falling onto the stops")
                p.advance(LANDING)
                landed = {**landed, ball: p.snapshot()}
            if at_zero is not None:  # the factory: this machine's first fall, read off its encoders, kept
                cal = replace(at_zero, land=p.cranks()[0] - p.q0)
            fw = {"cal": cal}
        machine, link = wired(p, tim, self.rng, **fw)  # the PC's tick and USB as on the real machine
        host = Host(p.rig, RATE, type(self).belief)
        sensor = Sensor.drawn(p, self.rng) if self.camera == "sim" else camera_sensor(self, p)  # its own clock and noise (a real camera: vision/cli.py)
        runner = Runner(host, machine, sensor, link=link)
        progress.step("motion models")
        motion = motion or Motion(p.rig, RATE)  # its models take a second: kept while the build is
        progress.step("ball delay fit")
        tau = lag(ball)  # fitted once per ball and build on this machine (~5 s CPU; balance/scenarios.py)
        progress.step("motion space")
        cap = SPEC.tilt_max if p.tilt_cap is None else p.tilt_cap  # (None: a ball of the caller's own, not Live's)
        safety: Safety | None = getattr(self, "safety", None)  # the motion space (twin/space.py, in this process): built once
        if safety is None or safety.srv.signature != p.signature:  # npm run space since: anew
            safety = Safety(p.signature, background=self.certifier.background)  # refuses a plant built for another space
        # spec: the balancer's tilt under the cap certified at home; entering, held: a stream's way into the space
        # and its waiting target; throw: this plant's last throw or drop (host/pitch.py describe); rt_max: not yet
        return dict(ball=ball, plant=p, host=host, sensor=sensor, runner=runner, motion=motion, lag=tau, safety=safety,
                    built=built, landed=landed, cal=cal, spec=replace(SPEC, tilt_max=min(SPEC.tilt_max, cap)),
                    mode="idle", target_by=None, resynced=0, entering=None, held=None, throw=None,
                    rt=self.k, rt_sim=0.0, rt_wall=0.0, rt_max=None, rt_adv=0.0, rt_over=0.0, rt_emit=0.0, rt_chunks=0)

    def _commit(self, new: dict) -> Safety | None:
        """The machine `new` (_machine) the session's, idle: a way out pending is moot; the
        Safety of a motion space it replaced is returned, open (closed once nothing goes back to it)."""
        self.certifier.cancel("the machine was rebuilt")  # a restart (host/clock.py), a new ball
        old: Safety | None = getattr(self, "safety", None)
        self.__dict__.update(new)
        self.motion.plan = None
        self.motion.filter.reset(np.zeros(6))
        self.certifier.prepare(self.plant.signature)  # its worker builds meanwhile (host/certify.py)
        return old if old is not None and old is not self.safety else None

    def _set_mode(self, mode: str, page=None) -> None:
        """The host in `mode`; all or nothing (built before anything changes). Balance goes home
        first, Stream from outside the space only into it (the first point in it on its way out:
        a sag past a stream's limit moves ~nothing): certified like a move (_certified)."""
        if mode not in MODES:
            raise ValueError(f"mode {mode!r}: one of {tuple(MODES)}")
        h, p = self.host, self.plant
        state = self.runner.machine.status().state  # now, not as of the last tick
        if mode != "idle" and h.lost:
            raise ValueError(f"not while the pose is unknown: {h.lost}")
        if mode != "idle" and state != "on":
            raise ValueError(f"the machine is {state}: Enable it first")
        if mode == self.mode and self.entering is not None:  # already on its way in: its held target kept
            return
        if mode == "stream" and h.mode is self.motion and self.motion.plan is not None:  # a move under way
            self._enter(mode)  # it carries on; the stream starts at its end (_power)
            self.entering = self.motion.plan.end
            return
        if mode == "stream":
            try:
                self.safety.start(commands.rest(self))  # where the host comes to rest (a stream's filter: its target)
            except ValueError:  # motion's plan and filter advance only while it is the host's mode
                if h.mode is self.motion and (self.motion.plan is not None or self.motion.filter.moving()):
                    raise ValueError("still moving outside the motion space: Stream once it has settled") from None
                self._certified(page, "mode", {"mode": mode}, p.home, lambda pts: self._enter(mode, pts, way_in=True),
                                enter=True)
                return
        if MODES[mode].homing:  # about home: the way there certified like a move
            self._certified(page, "mode", {"mode": mode}, p.home, lambda pts: self._enter(mode, pts))
            return
        self._enter(mode)

    def _enter(self, mode: str, points=None, way_in: bool = False) -> None:
        """The host in `mode`, its way there certified (`points`: home's, a way out's
        waypoints between); `way_in`: a stream from outside the space, the way into it
        first (`points` end there; its targets held until it is in: _power)."""
        h, p = self.host, self.plant
        home = [h.setpoint, *(points[1:] if points is not None else [p.home])]
        entry = plan_path(self.motion.planner, RATE, home, 0.5) if way_in else None  # before any change
        if mode in ("stream", "move"):
            new = self.motion
        elif MODES[mode].homing:  # home first, then the mode (host/automodes.py)
            new = automodes.build(modectx.from_live(self), mode, plan_path(self.motion.planner, RATE, home, 0.5))
        else:
            new = Hold(h.setpoint)
        if mode != "stream":
            self.safety.leave()  # a stream's replies on the way, its limit: dropped
        if new is self.motion and h.mode is not self.motion:  # between stream and move it carries on
            self.motion.plan = None
            self.motion.filter.reset(h.setpoint)
            self.target_by = None
        p.wrench[:] = 0
        automodes.wall(modectx.from_live(self), mode)
        self.mode, h.mode = mode, new
        self.entering = self.held = None
        if entry is not None:  # streamed targets wait (held) until the move is in (_power)
            self.motion.plan, self.motion.t0 = entry, self.runner.next
            self.motion.t, self.entering = self.runner.next, entry.end

    def _still(self) -> bool:
        """The host's setpoint stays where it is until a command moves it: holding, or Motion at rest."""
        m = self.host.mode
        return isinstance(m, Hold) or m is self.motion and self.motion.plan is None and not self.motion.filter.moving()

    def _certified(self, page, re: str, about: dict, target, then, enter: bool = False) -> None:
        """The straight move from the host's setpoint to `target` certified (host/safety.py),
        then `then(waypoints)` (`enter`: from outside, only into the space). With a background
        certifier a way out (the host resting outside the space) is walked in the worker process,
        `then` once it is in (host/certify.py); never on this thread (seconds with no frames, Stop
        behind it): from a setpoint still moving outside (a way out under way) it is refused until in."""
        start = self.host.setpoint.copy()
        if self.certifier.background and self.safety.outside(start):
            if not self._still():
                raise ValueError("still on the way into the motion space: try again once it is in")
            self.certifier.run(self, re, about, start, target, then, enter)  # a way out: on the worker
            return
        then(self.safety.move(start, target, enter=enter))  # inside the space, or inline (tests, recordings)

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
        """The mode follows the machine's power; a stream's way in, arrived (host/commands.py power)."""
        commands.power(self)

    def _frame(self) -> dict:
        """The frame now (host/report.py), rt and rt_max updated (host/clock.py rates)."""
        clock.rates(self)
        return report.frame(self)
