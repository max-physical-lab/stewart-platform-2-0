"""The host driving a real (or emulated) machine, headless: the bring-up session.

    uv run python -m host.realsession --machine emu            # the emulator in a child process
    uv run python -m host.realsession --machine real:/dev/cu.usbmodem1101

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
Console commands: status | power <action> | mode hold|balance | wait <state> | quit. SIGTERM and SIGHUP (and Ctrl-C) end the
console through `close()`: the tick loop stops, the drives are told `stop` (braked and holding), the port is let go.
"""

from __future__ import annotations

import argparse
import json
import signal
import sys
import threading
import time

import numpy as np

from . import machsel, wire
from .host import Hold, Host
from .linkio import Clock, EventLog, LinkError
from .rate import RATE
from .realrun import RealRunner

READS_MAX_AGE = 0.25  # s: encoder reads older than this are not a pose to judge a release by
RELEASE_TILT = 5.0  # deg of roll/pitch above which a platform is not released (it falls: 1.0 fell 65 mm from 23°)
MODES = ("hold", "balance")


def rig_of() -> dict:
    from space.scene import ASSETS  # noqa: PLC0415

    return json.loads((ASSETS / "rig.json").read_text())


def twin_of(ball: str):
    """(Plant, Safety): the twin's facts only (the ball, home, the motion space; nothing is simulated), and the ball's lag fit
    (balance/scenarios.py, kept): seconds of compute, done before the link is up or while the machine is not driven."""
    from balance.plant import Plant  # noqa: PLC0415
    from balance.scenarios import lag  # noqa: PLC0415

    from .safety import Safety  # noqa: PLC0415

    plant = Plant(ball)
    safety = Safety(plant.signature)
    lag(ball)
    return plant, safety


class Session:
    def __init__(self, machine, calib, clock: Clock, log: EventLog, emulator=None, rate: float = RATE, ball: str = "golf"):
        self.machine, self.calib, self.clock, self.log, self.emulator, self.ball = machine, calib, clock, log, emulator, ball
        self.host = Host(rig_of(), rate)
        if np.abs(calib.zero_error).max() > 0:
            self.host.cal = calib.zero_error  # the encoders' zero error, taken out of every read and send (ident/)
        self.runner = RealRunner(self.host, machine, clock, rate, log)
        self.mode = "hold"
        self._twin = None  # (Plant, Safety), built at the first Balance

    @classmethod
    def open(cls, spec: machsel.MachineSpec, scale: float = 1.0, calib_path=None, log_path=None, emu: dict | None = None,
             rate: float = RATE, ball: str = "golf", prepare: bool = True, link_timeout: float | None = None) -> Session:
        """Gate (the calibration), connect, start the tick loop. MachineRefused / LinkError say why not. `prepare`: build what
        Balance needs (the twin's facts, the motion space, the ball's lag fit: seconds of compute that would starve the link's
        threads) before the tick starts, not at the first Balance."""
        calib = machsel.gate(spec, calib_path)
        assert calib is not None, "the simulated machine has no real link"
        clock = Clock(scale)
        log = EventLog(log_path, clock, raw=log_path is not None)
        try:
            log.add("session", machine=str(spec), scale=scale, rate=rate)
            twin = twin_of(ball) if prepare else None  # (before the link opens: the G474 faults a host that is silent for 250 ms)
            machine, emulator = machsel.open_machine(spec, calib, clock, log, emu, link_timeout)
        except BaseException:
            log.close()
            raise
        s = cls(machine, calib, clock, log, emulator, rate, ball)
        s._twin = twin
        s.runner.start()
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
        h = self.host
        if action == "enable" and h.lost:
            raise ValueError(f"not while the pose is unknown: {h.lost}")
        if action == "release" and not force:
            self._release_guard()
        if action == "reboot":
            if leg is None:
                raise ValueError("power reboot needs a leg 0-5")
            self.machine.power(action, leg)
        else:
            self.machine.power(action)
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

    def set_mode(self, mode: str) -> None:
        if mode not in MODES:
            raise ValueError(f"mode {mode!r}: one of {MODES}")
        if self.machine.status().state != "on":
            raise ValueError(f"the machine is {self.machine.status().state}: Enable it first")
        if self.host.lost:
            raise ValueError(f"not while the pose is unknown: {self.host.lost}")
        new, plan = self._balance() if mode == "balance" else (None, None)
        with self.runner.lock:
            if new is not None:
                new.approach = plan, self.runner.next  # the way home starts at the next tick after it is installed (building took seconds)
            self.host.mode = new if new is not None else Hold(self.host.setpoint)
            self.mode = mode
        self.log.add("mode", mode=mode)

    def ready(self):
        """The twin (Plant, Safety) Balance plans on: built at the first Balance if `open` did not (seconds of compute)."""
        if self._twin is None:
            self._twin = twin_of(self.ball)
        return self._twin

    def _balance(self) -> tuple:
        """(Balance about home, the certified straight way there it runs first: host/safety.py; host/automodes.py's build)."""
        from balance.ball import BALLS  # noqa: PLC0415
        from balance.camera import Camera  # noqa: PLC0415
        from balance.control import Balancer, ControlSpec, pivot  # noqa: PLC0415
        from balance.estimator import KFSpec  # noqa: PLC0415
        from balance.scenarios import lag  # noqa: PLC0415
        from dataclasses import replace  # noqa: PLC0415

        from .modes import Balance  # noqa: PLC0415
        from .motion import Motion  # noqa: PLC0415
        from .plan import plan_path  # noqa: PLC0415

        (p, safety), spec = self.ready(), ControlSpec()
        spec = replace(spec, tilt_max=min(spec.tilt_max, spec.tilt_max if p.tilt_cap is None else p.tilt_cap))
        with self.runner.lock:
            start = self.host.setpoint.copy()
        pts = safety.move(start, p.home)  # refused (ValueError) if the way leaves the space
        way = [start, *pts[1:]]
        planner = Motion(p.rig, self.runner.rate).planner
        plan = plan_path(planner, self.runner.rate, way, 0.5)
        ball = BALLS[self.ball]
        return Balance(Balancer(ball.k, pivot(p), spec), ball.k, ball.radius * 1e3, Camera(p.rig), kf=KFSpec(),
                       lag=lag(self.ball), log=False, base=p.home), plan

    def report(self) -> dict:
        st = self.machine.status()
        with self.runner.lock:
            pose = self.host.measured()
        return {"t": round(self.clock.now(), 3), "state": st.state, "drives": list(st.drives), "fault": st.fault,
                "clearable": st.clearable, "mode": self.mode, "pose": np.round(pose, 3).tolist(), "lost": self.host.lost,
                "q_deg": np.round(np.degrees(st.q), 3).tolist(), "link": dict(self.machine.stats),
                "tick": self.runner.jitter(), "failed": self.runner.failed}

    def close(self, stop: bool = True) -> None:
        """Stop the tick loop, stop the drives (braked and holding, never released) and let go."""
        self.runner.stop()
        self.machine.close(stop=stop)
        if self.emulator is not None:
            self.emulator.close()


def console(s: Session) -> None:
    print("commands: status | power enable|release|stop|clear [force] | power reboot <leg 0-5> | mode hold|balance | wait <state> | quit", flush=True)
    for line in sys.stdin:
        words = line.split()
        if not words:
            continue
        try:
            if words[0] == "quit":
                break
            elif words[0] == "status":
                print(json.dumps(s.report()), flush=True)
            elif words[0] == "power" and len(words) == 3 and words[1] == "reboot":
                s.power("reboot", leg=int(words[2]))
                print(f"reboot {words[2]}: sent", flush=True)
            elif words[0] == "power" and len(words) >= 2:
                s.power(words[1], force="force" in words[2:])
                print(f"{words[1]}: sent", flush=True)
            elif words[0] == "mode" and len(words) == 2:
                s.set_mode(words[1])
                print(f"mode {words[1]}", flush=True)
            elif words[0] == "wait" and len(words) == 2:
                print("reached" if s.wait(words[1]) else f"not within 20 s: {s.status().state}", flush=True)
            else:
                print("?", flush=True)
        except (ValueError, RuntimeError, OSError) as e:
            print(f"refused: {e}", flush=True)
        time.sleep(0)


class Terminated(Exception):
    """SIGTERM or SIGHUP, raised in the main thread so the console's `finally` runs `close()` (which stops the drives)."""


def _terminating():
    """Signal handlers for SIGTERM and SIGHUP that raise Terminated once (a second signal during the close is ignored);
    {signal: the old handler} to restore. Only in the main thread."""
    if threading.current_thread() is not threading.main_thread():
        return {}
    fired = []

    def handler(signum, _frame):
        if not fired:
            fired.append(signum)
            raise Terminated(signal.Signals(signum).name)
    return {sig: signal.signal(sig, handler) for sig in (signal.SIGTERM, signal.SIGHUP)}


def serve(spec: machsel.MachineSpec, scale: float = 1.0, log_path=None) -> str | None:
    """The bring-up console on `spec` (real or emu) until `quit`; None, or the message of a refusal (the exit status's)."""
    old = _terminating()
    ended = None
    try:
        try:
            s = Session.open(spec, scale if spec.kind == "emu" else 1.0, log_path=log_path)
        except (machsel.MachineRefused, LinkError) as e:
            return str(e)
        except Terminated as e:
            return f"terminated by {e} before the link was up"
        try:
            console(s)
        except Terminated as e:
            ended = f"terminated by {e}: the drives were told stop"
        finally:
            s.close()
    finally:
        for sig, handler in old.items():
            signal.signal(sig, handler)
    return ended


def main(argv=None) -> None:
    ap = argparse.ArgumentParser(description="Drive a real or emulated machine from the host (bring-up console)")
    machsel.add_argument(ap)
    machsel.add_real_arguments(ap)
    args = ap.parse_args(argv)
    spec = machsel.parse(args.machine)
    if spec.kind == "sim":
        sys.exit("the simulated machine is the pages' session: uv run python -m host.server")
    sys.exit(serve(spec, args.scale, args.log))


if __name__ == "__main__":
    main()
