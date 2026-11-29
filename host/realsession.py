"""The host driving a real (or emulated) machine, headless: the bring-up session.

The same Host as the live session's (host/host.py), on the wall clock (host/realrun.py), over host/realmachine.py.
It is the real-link counterpart of host/live.py for what bring-up needs before the pages do: connect (the
calibration refused if absent: host/machsel.py), power (enable, release, stop, clear), hold, a certified way home and
Balance, a status report, the event log. The pages' session (host/live.py) stays the simulator's; the real machine
has no ball or camera here (the camera pipeline is its own), so Balance levels the plate about home.

Safety: the host never releases a platform that is tilted, or whose pose it does not know (`release` is refused beyond
RELEASE_TILT deg of roll or pitch off level, and when the link is lost, the encoders have no pose or their reads are old:
lessons-from-1.0 D; `force` overrides, for the operator who has a hand on the plate). There is no "landing pose" to check
the height against yet (the blocks the plate rests on are the user's open call: docs/bringup.md §1.1): z is not guarded. Enable is
refused while the pose is unknown (host/commands.py's rule); a way to home is certified in the motion space
(host/safety.py) before it is driven; a crashed tick loop stops the drives (host/realrun.py).
The bring-up console is retired (P1.8): the served machine's commands are host/realcmd.py's, and the session closes through `close()`:
the tick loop stops, the drives are told `stop` (braked and holding), the port is let go.
"""

from __future__ import annotations

import os
from typing import TYPE_CHECKING

import numpy as np

from . import calsign, machsel, paths, rezero, wire
from .absent import AbsentMachine
from .applied import Applied
from .calib import IDENTITY
from .calstore import CalStore
from .host import Hold, Host
from .lastpose import Keeper
from .linkio import Clock, EventLog
from .rate import RATE
from .ready import await_ready
from .realrun import RealRunner
from .realtwin import home_plan, rig_of, twin_of  # (host/realtwin.py; reallive, certify and realrecord import rig_of / home_plan from here)

if TYPE_CHECKING:
    from .emulator import EmuProcess

READS_MAX_AGE = 0.25  # s: encoder reads older than this are not a pose to judge a release by
READY_TIMEOUT = 15.0  # link s: what Session.open waits for the machine and its clock fit (host/ready.py)
RELEASE_TILT = 5.0  # deg of roll/pitch above which a platform is not released (it falls: 1.0 fell 65 mm from 23°)
# The modes this session takes (host/modereg.py names every mode; a page's `mode idle` is HELD here, and balance is the one Balance
# the real machine runs so far: the rest of the registry is not on this path yet, P5)
HELD = "hold"
REAL_MODES = (HELD, "balance")


class Session:
    def __init__(self, machine, calib, clock: Clock, log: EventLog, emulator: EmuProcess | None = None, rate: float = RATE, ball: str = "golf"):
        self.machine, self.calib, self.clock, self.log, self.emulator, self.ball = machine, calib, clock, log, emulator, ball
        self.host = Host(rig_of(), rate)
        self.host.cal = calib.zero_error if np.abs(calib.zero_error).max() > 0 else self.host.cal  # the encoders' zero error, taken out of every read and send (ident/)
        self.runner = RealRunner(self.host, machine, clock, rate, log)
        self.geom: dict | None = None  # the rig's geometry the calibration is stamped with (host/calsign.py geom_of): the real machine's only
        self.mode, self.applied = "hold", Applied()  # the calibration as the host applies it (host/applied.py; open loads it)
        self._twin = None  # (Plant, Safety), built at the first Balance
        self.keeper: Keeper | None = None  # the whole-turn continuity (host/lastpose.py): on for the real machine, opt-in for emu

    @classmethod
    def open(cls, spec: machsel.MachineSpec, scale: float = 1.0, calib_path=None, log_path=None, emu: dict | None = None,
             rate: float = RATE, ball: str = "golf", prepare: bool = True, link_timeout: float | None = None,
             ready_timeout: float | None = READY_TIMEOUT, continuity: bool | None = None, camera: str = "none") -> Session:
        """Gate (the calibration), connect, start the tick loop, and return once it is ready (host/ready.py: every leg's read valid and the
        clock fitted; LinkError naming what is missing after `ready_timeout` link s; None: return at once). MachineRefused / LinkError say
        why not. `prepare`: build what Balance needs (the twin's facts, the motion space, the ball's lag fit: seconds of compute that would
        starve the link's threads) before the tick starts, not at the first Balance. `camera`: host/realsensor.py's spec (a fault holds)."""
        spec = machsel.resolve(spec)  # (real:sn:<serial> -> the port it is on now; NoDevice if it is not plugged in)
        rig = rig_of() if spec.kind == "real" else None  # (the real machine's geometry gate; emu and sim have no stamp to check)
        calib = machsel.gate(spec, calib_path, rig=rig)
        assert calib is not None, "the simulated machine has no real link"
        clock = Clock(scale)
        log = EventLog(log_path, clock, raw=log_path is not None)
        geom = calsign.geom_of(rig) if rig is not None else None
        real = spec.kind == "real"  # (an emulator holds the identity wiring, not this file: its journal is not the emulator's to settle)
        r = w = None  # the camera pipe's ends (emu): the read end is the host's, the write end the emulator's
        try:
            log.add("session", machine=str(spec), scale=scale, rate=rate, camera=camera)
            twin = twin_of(ball) if prepare else None  # (before the link opens: the G474 faults a host that is silent for 250 ms)
            # a journal a dead host left: the G474 may hold its new config, which the handshake must not overwrite (reconcile decides below)
            adopt = rezero.journal_crcs(CalStore(calib_path, geom=geom), calib) if real else frozenset()
            if camera == "emu":
                if spec.kind != "emu":
                    raise ValueError("camera emu is the emulator's: --machine emu")
                r, w = os.pipe()
                emu = {**(emu or {}), "camera_fd": w}
            machine, emulator = machsel.open_machine(spec, calib, clock, log, emu, link_timeout, adopt)
        except BaseException:
            log.close()
            if r is not None:
                os.close(r)
            raise
        finally:
            if w is not None:
                os.close(w)  # (the emulator inherited its own copy, and the pipe's EOF is its exit)
        rev0 = calib.rev
        if real:
            try:  # a journal a dead host left is settled from what the G474 holds, before anything else may move it
                calib = rezero.reconcile(machine, CalStore(calib_path, geom=geom), calib, log)
            except BaseException:  # (machine.close() closes the log too)
                machine.close()
                if emulator is not None:
                    emulator.close()
                raise
            if machine.hold_enable is None:  # (a held machine keeps its CRC accepted: no CONFIG overwrites what the journal cannot settle)
                machine.adoptable = frozenset()
        s = cls(machine, calib, clock, log, emulator, rate, ball)
        s._twin, s.geom = twin, geom
        s.applied = Applied.load(calib_path or paths.calibration_path(), s.log)  # (logged: what the host applies)
        if (real if continuity is None else continuity):  # (the real machine by default; emu opts in)
            s.keeper = Keeper(machine, str(paths.state_dir() / "last_pose.json"), log)
        log.add("calibration", rev=calib.rev, code=calib.gate.get("code"), warnings=list(calib.gate.get("warnings", ())))
        s.runner.start()
        try:
            s._attach(camera, r)
            if ready_timeout is not None:
                await_ready(s, ready_timeout)
        except BaseException:
            s.close()
            raise
        if s.keeper is not None:  # (before Enable: a G474 that lost its turns while the host was away is held here, not at the first Enable)
            if calib.rev != rev0:  # (after ready: reconcile committed a new calibration, and its angles are the reference of that frame)
                s.keeper.seed(calib, calib.rev)
            s.keeper.check()
            s.keeper.start()
        return s

    # ---- operator ----
    def status(self):
        return self.machine.status()

    def wait(self, state: str | tuple, timeout: float = 20.0) -> bool:
        """Until the machine reports `state` (a name or a tuple of them); False after `timeout` link s."""
        states = (state,) if isinstance(state, str) else state
        end = self.clock.now() + timeout
        while self.clock.now() < end:
            if self.machine.status().state in states:
                return True
            self.clock.sleep(0.01)
        return False

    def power(self, action: str, force: bool = False, leg: int | None = None) -> None:
        """`force` is the operator's override of the release guard and nothing else (the G474 confirms a release over unknown legs itself); `leg`: reboot's."""
        h = self.host
        if force and action != "release":
            raise ValueError(f"power {action} force: force overrides the release guard only")
        if action == "enable" and h.lost:
            raise ValueError(f"not while the pose is unknown: {h.lost}")
        if action == "release" and not force:
            self._release_guard()
        if action == "reboot" and leg is None:
            raise ValueError("power reboot needs a leg 0-5")
        self.machine.power(action, leg)
        if action in ("release", "stop", "clear"):
            self.mode = "hold"

    def _release_guard(self) -> None:
        """Refuse `release` unless the platform is known to be level: a platform whose pose is unknown (link lost, no encoder pose,
        old reads) is treated as one that would fall."""
        h = self.host
        hint = "Go home first, or force it with a hand on the plate"
        if (why := getattr(self.machine, "lost", None) or h.lost) is not None:
            raise ValueError(f"release: the platform's pose is unknown ({why}): it may be tilted and would fall. {hint}")
        qok = getattr(self.machine, "qok", wire.QOK_ALL)
        if qok != wire.QOK_ALL:
            legs = [i for i in range(wire.N) if not qok >> i & 1]
            raise ValueError(f"release: legs {legs} have no valid position (STATUS.qok {qok:#04x}), so the platform's pose is "
                             f"unknown and it may be tilted. {hint}")
        with self.runner.lock:
            got = h.reads(h.t, np.zeros(6))
        if got is None:
            raise ValueError(f"release: the encoders give no pose yet, so the tilt is unknown. {hint}")
        pose, age = got
        if float(np.max(age)) > READS_MAX_AGE:
            raise ValueError(f"release: the encoder reads are {float(np.max(age)) * 1e3:.0f} ms old, the tilt is unknown. {hint}")
        tilt = float(np.abs(pose[3:5]).max())
        if tilt > RELEASE_TILT:
            raise ValueError(f"release: the platform is tilted {tilt:.1f}° (> {RELEASE_TILT}°): it would fall. {hint}")

    def release_retry(self, tries: int = 6, wait: float = 0.2, force: bool = True) -> bool:
        """Hold at the setpoint, then release: a release is refused (ValueError) for ~0.1 s while a leg's last read is old, so it is asked
        again `wait` link s apart, `tries` times (the last refusal is raised). `release: not while off` is success. True once they are off or faulted (10 s)."""
        with self.runner.lock:
            self.host.mode = Hold(self.host.setpoint)
        self.mode = "hold"
        for n in range(1, tries + 1):
            try:
                self.power("release", force=force)
                break
            except ValueError as e:
                if "not while off" in str(e):  # (the G474's word for: nothing to release)
                    break
                if n == tries:
                    raise
                self.clock.sleep(wait)
        return self.wait(("off", "fault"), 10.0)

    def _attach(self, camera: str, fd: int | None) -> None:
        """The camera on the tick, once the link and the tick are up (its I/O may take seconds): attached under the lock."""
        from .realsensor import open_sensor  # noqa: PLC0415 — (a camera-less session loads none of it)

        sensor = open_sensor(camera, rig_of(), self.clock.now, fd=fd, theta=lambda: self.host.sync.theta)
        with self.runner.lock:
            self.runner.sensor = sensor

    def set_mode(self, mode: str, scale: float = 1.0) -> None:
        """`scale` (0 < scale ≤ 1): Balance's tilt cap as a fraction of the certified one (the ladder's rung, 08 §5 S2)."""
        if mode not in REAL_MODES:
            raise ValueError(f"mode {mode!r}: one of {REAL_MODES}")
        if mode == "balance" and self.runner.sensor_fault is not None:
            raise ValueError(f"camera: {self.runner.sensor_fault}: Balance is not run without its camera (open the session again)")
        self.require_on()
        new, plan = self._balance(scale) if mode == "balance" else (None, None)
        with self.runner.lock:
            if new is not None:
                new.approach = plan, self.runner.next  # the way home starts at the next tick after it is installed (building took seconds)
            self.host.mode = new if new is not None else Hold(self.host.setpoint)
            self.mode = mode
        self.log.add("mode", mode=mode)

    def require_on(self) -> None:
        """What anything that drives needs (ValueError: not): the machine on, and the pose known."""
        if self.machine.status().state != "on":
            raise ValueError(f"the machine is {self.machine.status().state}: Enable it first")
        if self.host.lost:
            raise ValueError(f"not while the pose is unknown: {self.host.lost}")

    def way_home(self, plan=None):
        """The planned, certified straight way from the setpoint to home (ValueError: it leaves the motion space), to be run from the tick that
        installs it: Balance's and the scripts' (host/realscripts.py) first leg. `plan(start, home, rate)` makes it somewhere else (the scripts':
        the certify worker's process, so the host's tick is not made late by seconds of work on this one); default: here."""
        p, safety = self.ready()
        with self.runner.lock:
            start = self.host.setpoint.copy()
        if plan is not None:
            return plan(start, p.home, self.runner.rate)
        return home_plan(safety, p.rig, self.runner.rate, start, p.home)

    def ready(self):
        """The twin (Plant, Safety) Balance plans on: built at the first Balance if `open` did not (seconds of compute)."""
        if self._twin is None:
            self._twin = twin_of(self.ball)
        return self._twin

    def _balance(self, scale: float = 1.0) -> tuple:
        """(Balance about home, the certified straight way there it runs first: host/safety.py; host/automodes.py's build)."""
        from balance.ball import BALLS  # noqa: PLC0415
        from balance.camera import Camera  # noqa: PLC0415
        from balance.control import Balancer, ControlSpec, pivot  # noqa: PLC0415
        from balance.estimator import KFSpec  # noqa: PLC0415
        from balance.scenarios import lag  # noqa: PLC0415
        from dataclasses import replace  # noqa: PLC0415

        from .modes import Balance  # noqa: PLC0415

        p, spec = self.ready()[0], ControlSpec()
        spec = replace(spec, tilt_max=scale * min(spec.tilt_max, spec.tilt_max if p.tilt_cap is None else p.tilt_cap))
        plan = self.way_home()
        ball, cam = BALLS[self.ball], self.applied.camera(Camera(p.rig))
        return Balance(Balancer(ball.k, pivot(p), spec), ball.k, ball.radius * 1e3, cam, kf=self.applied.kf_noise(cam) or KFSpec(),
                       lag=self.applied.lag(lag(self.ball)), log=False, base=p.home), plan

    def report(self) -> dict:
        st = self.machine.status()
        with self.runner.lock:
            pose = self.host.measured()
        return {"t": round(self.clock.now(), 3), "state": st.state, "drives": list(st.drives), "fault": st.fault,
                "clearable": st.clearable, "mode": self.mode if self.runner.sensor_fault is None else "hold",
                "pose": np.round(pose, 3).tolist(), "lost": self.host.lost,
                "q_deg": np.round(np.degrees(st.q), 3).tolist(), "link": dict(self.machine.stats),
                "tick": self.runner.jitter(), "failed": self.runner.failed,
                "camera": None if self.runner.sensor is None else self.runner.sensor.report(),
                "camera_fault": self.runner.sensor_fault}

    @classmethod
    def absent(cls, why: str) -> Session:
        """A session with no machine behind it yet (host/absent.py): what a hub serves while its device is not plugged in. Nothing is opened
        and nothing is driven; host/relink.py takes it over when the device comes (RealLive.adopt)."""
        clock = Clock(1.0)
        return cls(AbsentMachine(why), IDENTITY, clock, EventLog(None, clock, raw=False))

    def close(self, stop: bool = True) -> None:
        """Stop the tick loop, stop the drives (braked and holding, never released) and let go."""
        self.log.add("ticks", **self.runner.jitter())  # (the lateness ring lives in memory only: what the log keeps of how the tick ran)
        if self.keeper is not None:
            self.keeper.stop()
        self.runner.stop()
        if self.runner.sensor is not None:
            self.runner.sensor.close()
        self.machine.close(stop=stop)
        if self.emulator is not None:
            self.emulator.close()
