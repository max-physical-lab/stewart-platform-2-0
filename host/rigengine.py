"""The crank-level rig's control state machine: one `Session`'s machine (the real G474 or the emulator), commanded one raw crank angle
per leg. The platform's IK is not run here: a leg's command is its angle (theta: host/rigmap.py to_crank), so the rig needs no platform.

Ported from the legs daemon (host/legs/engine.py), with the ctl file, the per-command ids and the release retry loop gone: a verb
(host/rigverbs.py, host/calverbs.py) acts at once or raises ValueError, and a page reads progress from `snapshot()` (the frame's
`legs` block). `host_tick()` is the one tick's host (host/realrun.py RealRunner, 800 Hz), under the runner's lock.

Abnormal -> Stop (braked, holding): a leg reading more than its limit from its command (crankmap.err_limit), the machine leaving `on`,
an exception. A run's file (host/tape.py) gets every tick; its stat (host/tapestat.py) is computed after it ends."""

from __future__ import annotations

import threading

import numpy as np

from host import calib as _calib
from host import tape as record, tapestat as runstat
from source import provenance

from host import accel_bound
from host.minjerk import min_jerk
from host.rate import RATE
from host.rigdata import ENABLE_TIMEOUT, MOVE_PEAK_MAX
from host.setpoint import StreamFilter
from host.streamparts import CrankBudget

from host.rigmap import CrankRig, to_crank, to_target
from host.planning import plan_move

from host import recover
from host.admit import err_limit, parse_start, size_run
from host import tape
from host.refused import Refused

from host.scriptrun import ScriptRun

HZ = RATE  # the one tick (host/rate.py): the crank rig runs on the platform's 800 Hz link (P1.14b2)




class Engine:
    _last_t: float | None = None  # the previous tick's link time (host_tick's period); class default: a partial engine has none yet
    stream: StreamFilter | None = None  # the stream: the one stream filter (host/setpoint.py) on the crank rig's budget (host/streamparts.py)
    def __init__(self, session, runs_dir: str, machine: str = "", link_log: str = ""):
        """`machine`: the spec's text (`emu`, `real:<dev>`), written in every run's header so a table of runs says where each was made."""
        self.s, self.m, self.clock = session, session.machine, session.clock
        self.runs_dir, self.link_log, self.machine = runs_dir, link_log, machine
        self.runner = session.runner  # the one tick and its timing (host/realrun.py: period)
        self.lock = session.runner.lock  # the verbs and the page take the runner's lock between its ticks (host/realrun.py: the one tick)
        self.mode = None  # the runner's host protocol: this rig has no pose mode, and takes no camera frames on the tick
        self.setpoint = None
        self.zero = np.degrees(session.calib.zero_error)  # deg per leg: the encoders' zero error (taken out of reads and sends)
        self.c: np.ndarray | None = None  # the raw command (deg) while enabled
        self.ramp: dict | None = None  # a min-jerk move or trim: {c0, dq, T, t0, legs, th, trim}
        self.enabling: float | None = None  # link s the Enable was asked at
        self.recovering: tuple[float, float] | None = None  # (since, last rung) while `recover` climbs (host/recover.py)
        self.last_stat = 0.0
        self.note = ""  # the last outcome in words (a refused move, a failed enable, a recover's end): the page shows it
        self.task = "idle"
        self.run: ScriptRun | None = None
        self.run_seq = 0
        self.snap: dict = {}
        self.git = provenance.commit()  # the code that runs: every run's header carries it
        self._calib_sha: str | None = None  # the calibration file's sha256, read when a run is armed
        session.runner.attach(self)  # last: the runner ticks this rig from here on (the platform's Host is not ticked)

    # ---- small things ----
    def log(self, *a) -> None:
        self.s.log.add("crank", text=" ".join(str(x) for x in a))

    def theta(self, r) -> np.ndarray:
        """Theta (deg) of each leg from the G474's crank angles r (deg)."""
        return to_target("crank", r + self.zero)

    def th_now(self) -> np.ndarray:
        return self.theta(np.degrees(self.m.status().q))

    def run_live(self) -> bool:
        return self.run is not None and self.run.live

    # ---- runs ----
    def start_run(self, args: dict) -> str:
        """Arm a run (verb `legs.start`): checked (crankmap.parse_start), then armed: the file opens at the first 'on' tick (an Enable
        first if it is stopped). Returns the outcome in words; Refused (a ValueError) when it is not allowed."""
        st = self.m.status()
        th = self.theta(np.degrees(st.q))
        req = parse_start(args, th)
        if self.run_live():
            raise Refused("a run is under way")
        if self.ramp:
            raise Refused("a move is under way: wait a moment")
        if st.state not in ("on", "stopped"):
            raise Refused(f"the machine is {st.state}: Enable it first")
        dur = size_run(req, th)
        ease = self._ease(req, th, dur)  # refused (Refused) where the pose cannot brake the path
        self.run_seq += 1
        self.run = ScriptRun.for_start(req, dur, self.run_seq)
        self._calib_sha = tape.calibration_identity()["calibration_sha"]
        if st.state == "stopped":
            self.begin_enable()
        return f"peak {req.peak:.1f} deg/s, {dur:.2f} s"

    def _ease(self, req, th: np.ndarray, dur: float) -> tuple[float, str]:
        """The pause/resume ease of this path, at the poses it runs through (host/planpeak.py): the planner's own torque budget on the
        platform model (the same rig and MuJoCo model the planner uses), with the drive's amax as the other bound."""
        from host.planpeak import ease_for_path  # noqa: PLC0415
        from host.dynamics import Dynamics  # noqa: PLC0415
        from host.realtwin import rig_of  # noqa: PLC0415
        from .run import amax_crank, path_samples  # noqa: PLC0415

        if getattr(self, "_dyn", None) is None:
            self._dyn = Dynamics(rig_of())
        th_s, dth_s = path_samples(req, th, dur)
        try:
            return ease_for_path(self._dyn, 800.0, th_s, dth_s, np.radians(amax_crank()))
        except ValueError as e:
            raise Refused(str(e)) from e

    def _begin_run(self) -> None:
        run = self.run
        assert run is not None and self.c is not None
        th0 = self.theta(self.c)
        msg = getattr(self.m, "msg", None)
        self.runner.period.mark()  # the loop window of this run: its end line carries it
        run.begin(self.clock.now(), th0, self.runs_dir, zero_deg=self.zero.tolist(), turns=list(self.s.calib.turns), fw=msg.fw if msg else None,
                  cfg=msg.cfg if msg else None, link_log=f"{self.link_log} (+ .raw.N: every byte of the wire)",
                  machine=self.machine, scale=self.clock.scale, git=self.git, calibration_sha=self._calib_sha, hz=self.runner.rate)
        self.s.log.add("run", phase="running", to=np.asarray(run.start.to).tolist(), dur=run.dur, th0=th0.tolist(), file=run.file)

    def run_end(self, phase: str, why: str = "") -> None:
        run = self.run
        if run is None or not run.end(phase, why, self.clock.now(), loop=self.runner.period.window()):
            return
        self.s.log.add("run", phase=phase, why=why, prog=run.prog, file=run.file)
        if run.file:  # the delay and the error after it: off the tick (the fit is ~0.1 s of numpy)
            threading.Thread(target=self._run_stat, args=(run,), daemon=True).start()

    def _run_stat(self, run: ScriptRun) -> None:
        """runstat.stat of the run's ticks -> run.stat, one {"kind": "stat"} line at the end of its file."""
        try:
            res = runstat.stat([b[0] for b in run.buf], [b[1] for b in run.buf], [b[2] for b in run.buf])
            assert run.file is not None
            run.settle()  # the writer has the end line down: the stat goes after it
            record.append_stat(run.file, res)
            run.stat = res
        except Exception as e:
            run.stat = {"slow": True, "error": repr(e)}
            self.log("run stat failed:", repr(e))

    # ---- power (the machine's own actions: a crank-level rig has no platform guard) ----
    def begin_enable(self) -> None:
        self.m.power("enable")
        self.enabling, self.task = self.clock.now(), "enabling"

    def do_release(self) -> None:
        """Release the legs (limp). The G474 refuses a release over unknown legs; that refusal is raised to the verb's page."""
        self.run_end("aborted", "release")
        self.ramp = self.c = None
        self.task = "releasing"
        self.m.power("release")

    def stream_target(self, th) -> None:
        """A stream of target thetas (deg: one for every leg, or six): the one stream filter follows it (host/setpoint.py: the velocity and the
        acceleration limited by the rig's budget, host/streamparts.py CrankBudget), a re-target at any time. Refused while a move or a run is
        under way (the stream is the page's gesture: it takes the legs when they are free)."""
        if self.ramp is not None or self.run_live():
            raise Refused("a move or a run is under way: stop it first")
        if self.c is None:
            raise Refused("the machine is not on: enable it first")
        target = np.radians(to_crank("crank", np.broadcast_to(np.asarray(th, float), (6,))) - self.zero)  # (the command's frame, rad)
        if self.stream is None:
            self.stream = StreamFilter(CrankBudget(MOVE_PEAK_MAX, accel_bound.A_LIM), start=np.radians(self.c))
            self.stream.reset(np.radians(self.c))
        self.stream.set(target)

    def script_stop(self, why: str) -> None:
        """stopScript on the crank-level rig: the run ends `stopped`; the legs hold where they stand (no drive is told stop)."""
        if self.run_live():
            self.run_end("stopped", why)

    def do_stop(self, why: str) -> None:
        self.run_end("aborted", why)
        self.stream = None  # a stop ends a stream
        self.log("STOP:", why)
        try:
            self.m.power("stop")
        except Exception as e:
            self.log("stop refused:", e)
        self.c = self.ramp = self.enabling = None
        self.task = "stopped: " + why

    # ---- moves (verb legs.move, calrun.trim) ----
    def move_plan(self, legs: list[int], th, speed: float) -> tuple[np.ndarray, np.ndarray, float]:
        """The one planner's move (host/planning.py plan_move on CrankRig, the crank rig's budget) of `legs` to their thetas `th` (six, deg:
        each leg its own; the others hold) at `speed` of the budget: (c0, dq, T), deg and s, T at least 0.5 s. Nothing is started."""
        if self.c is None:
            raise Refused("the machine is not on: enable it first")
        th6 = np.broadcast_to(np.asarray(th, float), (6,)).copy()
        dq = np.zeros(6)
        qth = to_crank("crank", th6)
        for i in legs:
            dq[i] = qth[i] - self.zero[i] - self.c[i]
        plan = plan_move(CrankRig(), RATE, np.radians(self.c), np.radians(self.c + dq), speed)
        return self.c.copy(), dq, max(0.5, plan.T)

    def start_move(self, legs: list[int], th, speed: float) -> None:
        """A min-jerk move of `legs` (move_plan) at `speed` of the budget. Refused unless the machine is on and no run is under way."""
        th6 = np.broadcast_to(np.asarray(th, float), (6,)).copy()
        st = self.m.status()
        if st.state != "on" or self.c is None:
            raise Refused(f"the machine is {st.state}")
        if self.run_live():
            raise Refused("a run is under way")
        c0, dq, T = self.move_plan(legs, th6, speed)
        self.stream = None  # a move takes the legs: the stream is over
        self.ramp = {"c0": c0, "dq": dq, "T": T, "t0": self.clock.now(), "legs": legs, "th": th6.tolist(), "trim": False}
        self.task = f"move {legs} -> {fmt(th6)}"
        self.log("move", legs, "->", fmt(th6), "raw delta", dq.round(1).tolist(), "T", round(T, 1))

    # ---- the loop ----
    def host_tick(self, t: float, st) -> np.ndarray:
        """One tick at link time `t` from the machine's status `st`: the crank angles (rad) to send. The runner of the one tick (host/realrun.py)
        sends what this returns. A folded zero sends what the legs read (no move), and no status."""
        self._last_t = t
        r = np.degrees(st.q)
        if st.state == "on":
            q = self._tick_on(t, st, r)
            if q is None:  # (a whole-turn zero was folded: the next tick is the first of an Enable)
                return np.radians(r)
        else:
            q = self._tick_off(t, st, r)
        self.refresh_status(st, r)
        return q

    def _tick_on(self, t: float, st, r) -> np.ndarray | None:
        """One tick while on: the angles (rad) to send; None if it folded a zero (no status then)."""
        clock = self.clock
        if self.c is None:
            self.c = r.copy()
            self.log("on: holding at theta", fmt(self.theta(r)))
            if self.enabling is not None:
                self.enabling, self.task = None, "holding"
        c = self.c
        run = self.run
        th_cmd = None
        if run and run.phase == "arming":
            self._begin_run()
        if run and run.active:
            th_cmd, self.task = run.step(clock.now())
            c = self.c = to_crank("crank", th_cmd) - self.zero
        if self.stream is not None and self.ramp is None and not (run and run.live) and self.c is not None:
            self.c = c = np.degrees(self.stream.at(t))  # a stream: the one filter's pose (rad → deg), limited by the rig's budget
        if self.ramp:
            u = min(1.0, (clock.now() - self.ramp["t0"]) / self.ramp["T"])
            c = self.c = self.ramp["c0"] + self.ramp["dq"] * min_jerk(u)[0]
            if u >= 1.0:
                self.note = f"at {fmt(self.ramp['th'])}: theta " + fmt(self.theta(r))
                self.ramp, self.task = None, "holding"
        over = [j for j in range(6) if abs(np.radians(self.zero[j])) > _calib.MAX_ZERO]
        if over and self.ramp is None and not (run and run.live):
            fold_zero(self, over)
            return None
        assert c is not None
        err = np.abs(r - c)
        ramp_legs = self.ramp["legs"] if self.ramp else ()
        phase = run.phase if run else None
        gate = run.start.gate if run else None
        q = np.radians(r)  # a stop: the legs hold where they read
        for i in range(6):
            lim = err_limit(ramp_legs, i, phase, gate, peak_dps=run.start.peak if run else None)
            if lim is not None and err[i] > lim:
                self.do_stop(f"leg {i} reads {r[i]:.2f} commanded {c[i]:.2f} (|err| {err[i]:.2f} > {lim})")
                break
        else:
            q = np.radians(c)
            if run and run.recording:
                run.tick(t, th_cmd, self.theta(r), c_deg=c.tolist(), r_deg=r.tolist(), state=st.state, drives=list(st.drives),
                         fault=st.fault, g474_t=[None if x != x else x for x in st.t.tolist()])
            if run and run.active and run.prog >= run.dur:
                self.run_end("done")
        return q

    def _tick_off(self, t: float, st, r) -> np.ndarray:
        if self.c is not None:  # (a release we asked for ends in off: not an abnormal exit; a release is the page's own)
            if self.task != "releasing":
                self.do_stop(f"state {st.state}: {st.fault}")
        self.c = None
        if self.enabling is not None and (st.state == "fault" or t - self.enabling > ENABLE_TIMEOUT):
            self.note = f"enable failed: {st.state} {st.fault}"
            self.enabling, self.task = None, "idle"
        if self.recovering is not None:
            recover.step(self, st)
        if self.task == "releasing" and st.state == "off":
            self.task = "idle"
        return np.radians(r)  # told what they read

    def frame(self, f) -> None:
        """The runner's camera frames: this rig takes none on the tick (its vision is the board's own, host/camowner.py)."""

    def start(self) -> None:
        """A companion's start: the runner already runs (attach started it)."""

    def stop(self) -> None:
        """A companion's stop, before the drives are told stop: a command under way is braked and held, never released."""
        if self.c is not None or self.ramp is not None or self.run_live():
            self.do_stop("the rig is closing")

    def refresh_status(self, st, r) -> None:
        if self.clock.now() - self.last_stat < 0.2:
            return
        self.last_stat = self.clock.now()
        m, run = self.m, self.run
        msg = getattr(m, "msg", None)
        lp = self.runner.period.summary()
        self.snap = {"state": st.state, "drives": list(st.drives), "fault": st.fault or "", "task": self.task, "note": self.note,
                     "current": list(self.s.calib.current_ma), **lp, "loop_window": self.runner.period.window(),
                     "cfg_ok": bool(msg is not None and m.holds(msg.cfg)),
                     "theta": [round(float(x), 2) for x in self.theta(r)],
                     "run": None if run is None else {"n": run.n, "phase": run.phase, "prog": run.prog, "dur": run.dur,
                                                      "to": np.asarray(run.start.to).tolist(), "why": run.why, "file": run.file, "stat": run.stat}}


def fmt(th) -> str:
    return " ".join("%.1f" % x for x in th)


def fold_zero(eng: Engine, legs: list[int]) -> None:
    """A zero beyond half a turn is a whole turn plus a fraction: Stop (braked, holding), relabel the whole turn (ORIGIN: nothing moves,
    host/rezero.py), save, Enable again in place. The leg is what it was: its theta is the same. P1.14c: the one route to rezero is
    calverbs.zero_apply (calrun.zero.apply), so the fold goes through it with the rig's own theta as the truth; it refuses unless the
    machine is stopped, and then the fold fails safe and says why."""
    from host import calverbs  # noqa: PLC0415

    eng.log("fold zero of legs", legs, "zero", eng.zero[legs].round(2).tolist())
    eng.do_stop("whole turn of the zero")
    try:
        calverbs.zero_apply(eng, legs, [float(x) for x in eng.th_now()], eng.s.calib.rev, source="fold")
    except Exception as e:
        eng.log("fold failed:", e)
        eng.task = f"fold failed (stopped): {e}"
        return
    eng.log("folded: zero", eng.zero.round(2).tolist())
    eng.begin_enable()
