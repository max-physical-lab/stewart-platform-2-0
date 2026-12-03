"""The crank-level rig's control state machine: one `Session`'s machine (the real G474 or the emulator), commanded one raw crank angle
per leg. The platform's IK is not run here: a leg's command is its angle (theta: host/rules/rigmap.py to_crank), so the rig needs no platform.

A verb
(host/cranklevel/rigverbs.py, host/calrun/calwrites.py) acts at once or raises ValueError, and a page reads progress from `snapshot()` (the frame's
`legs` block). `tick()` is the one tick's host (host/served/realrun.py RealRunner, 800 Hz), under the runner's lock.

Abnormal -> Stop (braked, holding): a leg reading more than its limit from its command (crankmap.err_limit), the machine leaving `on`,
an exception. A run's file (host/tapes/tape.py) gets every tick; its stat (host/tapes/tapestat.py) is computed after it ends."""

from __future__ import annotations

import threading
from collections.abc import Callable
from typing import Any

import numpy as np

from host.link import calmodel
from host.tapes import tape as record, tapestat as runstat
from source import provenance

from host.safety import accel
from core.profile import min_jerk
from host.base.rate import HOST_HZ
from host.base.rigdata import ENABLE_TIMEOUT, MOVE_PEAK_MAX
from host.rules.setpoint import StreamFilter
from host.rules.streamparts import CrankBudget

from host.rules.rigmap import CrankRig, to_crank, to_target
from host.rules.planning import plan_move

from host.safety import recover
from host.rules.admit import err_limit, parse_start, size_run
from host.tapes import tape
from host.base.refused import Refused

from host.cranklevel.rigfold import fold_zero, snapshot  # (the whole-turn fold and the page's block)
from host.cranklevel.stoptail import TailRunner


Tail = Callable[[], None]  # a Stop's I/O (the G474 stop, the event-log lines), run by its caller after the engine's lock is released (#267)


def _nothing() -> None:
    """A Stop with no I/O to run after the lock."""


class Engine:
    stream_rad: StreamFilter | None = None  # the stream: the one stream filter (host/rules/setpoint.py) on the crank rig's budget (host/rules/streamparts.py)
    settle_error: str | None = None  # why the last Stop's trim zero was not saved (calwrites.settle_trim); None: it was, or there was no trim
    tails: TailRunner | None = None  # the stop worker of a tick's Stop I/O (set by __init__; None: such an engine built outside __init__ runs it inline) (#269)

    def __init__(self, session, runs_dir: str, machine: str = "", link_log: str = "", persist_zero=None, make_run=None, settle=None):
        """`machine`: the spec's text (`emu`, `real:<dev>`), written in every run's header so a table of runs says where each was made.
        `persist_zero(eng, legs, theta_deg)`: the one writer of a whole-turn fold's zero (host/calrun/calwrites.py fold_zero_apply); the
        engine does not write calibration itself, and a fold without one fails safe (host/cranklevel/rigfold.py).
        `make_run(start, dur, n)`: the constructor of a crank-level run (host/session/scriptrun.py ScriptRun.for_start), given by the hub;
        a run cannot be armed without one."""
        self.s, self.m, self.clock = session, session.machine, session.clock
        self.runs_dir, self.link_log, self.machine = runs_dir, link_log, machine
        self.persist_zero = persist_zero
        self.settle = settle
        self.make_run = make_run
        self.tails = TailRunner(lambda e: self.log("stop I/O failed:", repr(e)))  # the tick's Stop I/O, run after R (#269)
        self.runner = session.runner  # the one tick and its timing (host/served/realrun.py: period)
        self.lock = session.runner.lock  # the verbs and the page take the runner's lock between its ticks (host/served/realrun.py: the one tick)
        self.mode = None  # the runner's host protocol: this rig has no pose mode, and takes no camera frames on the tick
        self.setpoint = None
        self.zero_deg = np.degrees(session.calib.zero_error)  # deg per leg: the encoders' zero error (taken out of reads and sends)
        self.c_deg: np.ndarray | None = None  # the raw command (deg) while enabled
        self.ramp_deg: dict | None = None  # a min-jerk move or trim: {c0_deg, dq_deg, T, t0, legs, th_deg, trim}
        self.enabling: float | None = None  # link s the Enable was asked at
        self.recovering: tuple[float, float] | None = None  # (since, last rung) while `recover` climbs (host/safety/recover.py)
        self.last_stat, self.rebased, self.held_deg = 0.0, 0, None  # rebased: the times the command let go (realrun's guard); held_deg: below
        self.note = ""  # the last outcome in words (a refused move, a failed enable, a recover's end): the page shows it
        self.task = "idle"
        self.run: Any = None  # the crank-level run (make_run's ScriptRun), None between runs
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
        return to_target("crank", r + self.zero_deg)

    def th_now(self) -> np.ndarray:
        return self.theta(np.degrees(self.m.status().q))

    def run_live(self) -> bool:
        return self.run is not None and self.run.live

    # ---- runs ----
    def start_run(self, args: dict, epoch: int) -> str:
        """Arm a run (verb `legs.start`): checked (crankmap.parse_start), then armed: the file opens at the first 'on' tick (an Enable
        first if it is stopped). Returns the outcome in words; Refused (a ValueError) when it is not allowed."""
        st = self.m.status()
        th = self.theta(np.degrees(st.q))
        req = parse_start(args, th)
        if self.run_live():
            raise Refused("a run is under way")
        if self.ramp_deg:
            raise Refused("a move is under way: wait a moment")
        if st.state not in ("on", "stopped"):
            raise Refused(f"the machine is {st.state}: Enable it first")
        dur = size_run(req, th)
        if self.make_run is None:
            raise RuntimeError("no run maker wired to this rig")
        self.run_seq += 1
        self.run = self.make_run(req, dur, self.run_seq)
        self._calib_sha = tape.calibration_identity()["calibration_sha"]
        if st.state == "stopped":
            self.begin_enable(epoch)
        self.installed(epoch)
        return f"peak {req.peak:.1f} deg/s, {dur:.2f} s"

    def _begin_run(self) -> None:
        run = self.run
        assert run is not None and self.c_deg is not None
        th0 = self.theta(self.c_deg)
        msg = self.m.msg
        self.runner.period.mark()  # the loop window of this run: its end line carries it
        run.begin(
            self.clock.now(),
            th0,
            self.runs_dir,
            zero_deg=self.zero_deg.tolist(),
            turns=list(self.s.calib.turns),
            fw=msg.fw if msg else None,
            cfg=msg.cfg if msg else None,
            link_log=f"{self.link_log} (+ .raw.N: every byte of the wire)",
            machine=self.machine,
            scale=self.clock.scale,
            git=self.git,
            calibration_sha=self._calib_sha,
            hz=self.runner.rate,
        )
        self.s.log.add("run", phase="running", to=np.asarray(run.start.to).tolist(), dur=run.dur, th0=th0.tolist(), file=run.file)

    def run_end(self, phase: str, why: str = "") -> None:
        self.run_end_state(phase, why)()

    def run_end_state(self, phase: str, why: str = "") -> Tail:
        """The run's end: its state under the lock (run.end, O(1): the file's writer takes the end line from a queue). Returns the I/O for the
        caller to run after the lock is released: the event-log line and the stat's thread (#267). Nothing to run: `_nothing`."""
        run = self.run
        if run is None or not run.end(phase, why, self.clock.now(), loop=self.runner.period.window()):
            return _nothing
        fields = dict(phase=phase, why=why, prog=run.prog, file=run.file, tape_error=run.tape_error)

        def after() -> None:
            self.s.log.add("run", **fields)
            if run.file:  # the delay and the error after it: off the tick (the fit is ~0.1 s of numpy)
                threading.Thread(target=self._run_stat, args=(run,), daemon=True).start()

        return after

    def _run_stat(self, run: Any) -> None:
        """runstat.stat of the run's ticks -> run.stat, one {"kind": "stat"} line at the end of its file."""
        try:
            res = runstat.stat([b[0] for b in run.buf], [b[1] for b in run.buf], [b[2] for b in run.buf])
            assert run.file is not None
            run.settle()  # the writer has the end line down: the stat goes after it
            record.append_stat(run.file, res)
            run.stat = res
        except Exception as e:  # noqa: BLE001 logged, and kept in the run's stat
            run.stat = {"slow": True, "error": repr(e)}
            self.log("run stat failed:", repr(e))

    # ---- power (the machine's own actions: a crank-level rig has no platform guard) ----
    def begin_enable(self, epoch: int | None = None) -> None:
        """Enable the drives. Caller holds the engine's lock (= the runner's). Refused while a Stop is pending (admitted, not applied), and,
        with `epoch` (the Stop count the command or the fold was admitted under), when a Stop came since: the Enable must not undo a Stop."""
        if self.stop_pending is not None and self.stop_pending():
            raise Refused("a Stop is pending: nothing is enabled until it is applied")
        if self.tails is not None and self.tails.pending:
            raise Refused("a Stop is still going out: Enable after it")
        if epoch is not None and self.check_stop is not None:
            self.check_stop(epoch)  # the final check: from here to the write, no I/O (#242)
        self.m.power("enable")
        if epoch is not None and self.check_stop is not None and self.stopped_since(epoch):
            # a Stop admitted during the write: its G474 stop may have gone out before this enable, so the stop is sent here, inline, under the
            # lock: the drives are on for one serial write at most (docs/pitfalls.md, #242)
            self.m.power("stop")
            raise Refused("a Stop came during the enable: stopped again")
        self.enabling, self.task, self.held_deg = self.clock.now(), "enabling", None

    def stopped_since(self, epoch: int) -> bool:
        if self.check_stop is None:  # no served admission (tests): nothing to have stopped
            return False
        try:
            self.check_stop(epoch)
        except ValueError:
            return True
        return False

    def do_release(self) -> None:
        """Release the legs (limp). The G474 refuses a release over unknown legs; that refusal is raised to the verb's page."""
        self.run_end("aborted", "release")
        self.ramp_deg, self.c_deg, self.rebased = None, None, self.rebased + 1  # (the next ticks send the reads: a step, not an acceleration)
        self.task = "releasing"
        self.m.power("release")

    def stream_target(self, th, epoch: int) -> None:
        """A stream of target thetas (deg: one for every leg, or six): the one stream filter follows it (host/rules/setpoint.py: the velocity and the
        acceleration limited by the rig's budget, host/rules/streamparts.py CrankBudget), a re-target at any time. Refused while a move or a run is
        under way (the stream is the page's gesture: it takes the legs when they are free)."""
        if self.ramp_deg is not None or self.run_live():
            raise Refused("a move or a run is under way: stop it first")
        if self.c_deg is None:
            raise Refused("the machine is not on: enable it first")
        target = np.radians(to_crank("crank", np.broadcast_to(np.asarray(th, float), (6,))) - self.zero_deg)  # (the command's frame, rad)
        if self.stream_rad is None:
            self.stream_rad = StreamFilter(CrankBudget(MOVE_PEAK_MAX, accel.A_PLAN), start=np.radians(self.c_deg))
            self.stream_rad.reset(np.radians(self.c_deg))
        self.stream_rad.set(target)
        self.installed(epoch)

    on_install = None  # the served rig's install hook (realbuild.attach: the Stop's freeze thaws through it); None: nothing thaws
    # The Stop admission, as the served rig wires it (realbuild.attach): an Enable checks it (round 19 #219). None: no served admission (tests).
    stop_epoch: Callable[[], int] | None = None  # () -> int: the Stop count now
    check_stop: Callable[[int], None] | None = None  # (epoch) -> None: ValueError if a Stop came since that count
    stop_pending: Callable[[], bool] | None = None  # () -> bool: a Stop is admitted but not yet applied
    # The attributes an Engine owns, declared here so a new one is a decision (tests/test_crank_install_choke.py checks every write under host/ against
    # these two lists). DRIVE_STATE: an install writes a value into these, a stop or a release clears them; each write goes through an enumerated
    # install. NON_DRIVE_STATE: everything else the Engine assigns, and what the crank modules write on it (settle_error).
    DRIVE_STATE = ("run", "ramp_deg", "stream_rad", "recovering")
    NON_DRIVE_STATE = (
        "_calib_sha",
        "c_deg",
        "clock",
        "enabling",
        "git",
        "held_deg",
        "last_stat",
        "link_log",
        "lock",
        "m",
        "machine",
        "make_run",
        "mode",
        "note",
        "persist_zero",
        "check_stop",
        "stop_epoch",
        "stop_pending",
        "rebased",
        "run_seq",
        "runner",
        "runs_dir",
        "s",
        "setpoint",
        "settle",
        "settle_error",
        "snap",
        "task",
        "tails",
        "zero_deg",
    )

    def installed(self, epoch: int) -> None:
        """The one choke point of a crank drive install (start_run, start_move, stream_target, and recover in rigverbs.run): the Stop's trim
        freeze thaws here, unless a Stop came since `epoch` (the command's admission: StopAdmission.thaw_if_no_stop). A new install path calls it,
        or the guard in tests/test_crank_install_choke.py says so (round 12 #146)."""
        if self.on_install is not None:
            self.on_install(epoch)

    settle = None  # the trim's Stop writer, injected by the hub (realbuild: calwrites.settle_trim)

    def settle_trim(self):
        """A Stop (the caller holds the lock): the zero the machine applied, before the drop. Returns the settle to save once the lock is
        released (`Settle.save`, calwrites.settle_trim), or None when no trim ramp was under way. Never raises: a zero that could not be saved
        is in `settle_error`, and `settle_refusal` says so once the Stop is done."""
        return self.settle(self) if self.settle is not None else None

    def settle_refusal(self) -> None:
        """Refuses a Stop whose trim zero could not be saved: said after the machine is stopped (the Stop's effect stands), so the page is
        told the file is behind the memory zero (round 7 P5)."""
        if self.settle_error is not None:
            raise ValueError(f"Stop: the machine is stopped, but the trim's zero was not saved ({self.settle_error}); the zero in memory is the applied one")

    def script_stop_state(self, why: str) -> tuple[bool, Tail]:
        """stopScript's state under the lock, O(1): whatever drives the legs stops where it is, and the legs hold at the command they have reached
        (no drive is told stop, no power action): a run ends `stopped`, a move's ramp and a stream are dropped (the tick sends the last command
        again). Returns (whether anything drove, the I/O to run after the lock is released: the run's end line, #267). False: nothing did."""
        drove, after = False, _nothing
        if self.run_live():
            after = self.run_end_state("stopped", why)
            drove = True
        if self.ramp_deg is not None:
            self.ramp_deg, self.task = None, "stopped: " + why
            drove = True
        if self.stream_rad is not None:
            self.stream_rad = None
            drove = True
        return drove, after

    def script_stop(self, why: str) -> bool:
        """`script_stop_state` with its I/O run at once: for a caller that holds the lock across the whole call (the tests, the tick's own)."""
        drove, after = self.script_stop_state(why)
        after()
        return drove

    def request_stop(self, why: str) -> None:
        """The power stop's bypass (item 5): the G474 is told to stop at once, WITHOUT the engine's lock, so a zero being taken (rezero: its
        status reads, settles and writes hold the lock for seconds) does not delay the stop. The engine's own state follows under the lock
        (stop_state; its I/O sends the stop again after the lock: the G474 takes a second one harmlessly). The link serializes its own requests."""
        try:
            self.m.power("stop")
        except Exception as e:  # noqa: BLE001 a refused stop is logged; the locked stop_state follows and says the same
            self.log("stop request refused:", why, e)

    def stop_state(self, why: str) -> Tail:
        """A power Stop's engine state, under the lock: O(1), no I/O (#267). Returns the Stop's I/O for the caller to run after it releases the
        lock: the G474 stop (request_stop sent the first ahead of the lock; this one is the fallback), then the run's end line and the STOP line.
        The state is set first, so from here the tick sends only this hold (`_tick_on`: a pending stop holds its command), never a setpoint."""
        end = self.run_end_state("aborted", why)
        self.stream_rad = None  # a stop ends a stream
        self.held_deg, self.c_deg, self.ramp_deg, self.enabling, self.rebased = self.c_deg, None, None, None, self.rebased + 1
        self.task = "stopped: " + why

        def after() -> None:
            try:
                self.m.power("stop")
            except Exception as e:  # noqa: BLE001 a refused stop is logged; the state is set either way
                self.log("stop refused:", e)
            end()
            self.log("STOP:", why)

        return after

    def do_stop(self, why: str) -> None:
        """A stop taken inside the lock with its I/O (a fold, a board record, the close): its state and its I/O together, under the caller's lock.
        The page's Stops take `stop_state` and run its I/O after the lock (#267); the tick's own abnormal stops take `stop_after_lock` (#269)."""
        self.stop_state(why)()

    def stop_after_lock(self, why: str) -> None:
        """A stop taken under the lock, its I/O (the G474 stop, the log lines) run by the stop worker after the lock is released (#269 the tick's,
        #270 the fold's and the board record's). The tick sends its held command meanwhile; the fold waits on its I/O (rigfold.fold_zero)."""
        after = self.stop_state(why)
        if self.tails is None:  # no worker (an engine built without a session, in a test): the I/O runs here, as do_stop's
            after()
        else:
            self.tails.submit(after)

    # ---- moves (verb legs.move, calrun.trim) ----
    def move_plan(self, legs: list[int], th, speed: float) -> tuple[np.ndarray, np.ndarray, float]:
        """The one planner's move (host/rules/planning.py plan_move on CrankRig, the crank rig's budget) of `legs` to their thetas `th` (six, deg:
        each leg its own; the others hold) at `speed` of the budget: (c0, dq, T), deg and s, T at least 0.5 s. Nothing is started."""
        if self.c_deg is None:
            raise Refused("the machine is not on: enable it first")
        th6 = np.broadcast_to(np.asarray(th, float), (6,)).copy()
        dq = np.zeros(6)
        qth = to_crank("crank", th6)
        for i in legs:
            dq[i] = qth[i] - self.zero_deg[i] - self.c_deg[i]
        plan = plan_move(CrankRig(), HOST_HZ, np.radians(self.c_deg), np.radians(self.c_deg + dq), speed)
        return self.c_deg.copy(), dq, max(0.5, plan.T)

    def start_move(self, legs: list[int], th, speed: float, epoch: int) -> None:
        """A min-jerk move of `legs` (move_plan) at `speed` of the budget. Refused unless the machine is on and no run is under way."""
        th6 = np.broadcast_to(np.asarray(th, float), (6,)).copy()
        st = self.m.status()
        if st.state != "on" or self.c_deg is None:
            raise Refused(f"the machine is {st.state}")
        if self.run_live():
            raise Refused("a run is under way")
        c0, dq, T = self.move_plan(legs, th6, speed)
        self.stream_rad = None  # a move takes the legs: the stream is over
        self.ramp_deg = {"c0_deg": c0, "dq_deg": dq, "T": T, "t0": None, "legs": legs, "th_deg": th6.tolist(), "trim": False}  # t0: its first tick
        self.task = f"move {legs} -> {fmt(th6)}"
        self.log("move", legs, "->", fmt(th6), "raw delta", dq.round(1).tolist(), "T", round(T, 1))
        self.installed(epoch)

    # ---- the loop ----
    def tick(self, t: float, st) -> np.ndarray:
        """One tick at link time `t` from the machine's status `st`: the crank angles (rad) to send. The runner of the one tick (host/served/realrun.py)
        sends what this returns. A folded zero sends what the legs read (no move), and no status."""
        r = np.degrees(st.q)
        if st.state == "on":
            q, folded = self._tick_on(t, st, r)
            if folded:  # (a whole-turn zero was folded: the next tick is the first of an Enable; no status this tick)
                return q
        else:
            q = self._tick_off(t, st, r)
        self.refresh_status(st, r)
        return q

    def _tick_on(self, t: float, st, r) -> tuple[np.ndarray, bool]:
        """One tick while on: (the angles (rad) to send, whether this tick folded a zero). A fold sends what the legs read."""
        if self.c_deg is None and self.held_deg is not None:  # a stop pending, the drives on still: its command again, never the reads (one a turn off is a jump)
            return np.radians(self.held_deg), False
        if self.c_deg is None:
            self._hold_here(r)
        run = self.run
        if run and run.phase == "arming":
            self._begin_run()
        th_cmd = self.tick_command(t, r, run)
        over = [j for j in range(6) if abs(np.radians(self.zero_deg[j])) > calmodel.MAX_ZERO]
        if over and self.ramp_deg is None and not (run and run.live):
            fold_zero(self, over)
            return np.radians(r), True
        c = self.c_deg
        assert c is not None
        err = np.abs(r - c)
        breach = self._first_breach(err, run)
        if breach is not None:
            i, lim = breach
            self.stop_after_lock(f"leg {i} reads {r[i]:.2f} commanded {c[i]:.2f} (|err| {err[i]:.2f} > {lim})")
        else:
            self._record_tick(t, st, r, c, run, th_cmd)
        return np.radians(c), False  # (a stop: the last command again, whatever the legs read: no step, the drives are told stop)

    def _record_tick(self, t: float, st, r, c, run, th_cmd) -> None:
        """A tick that stayed within its limits: the run's file takes it, and a run ends `done` at its last tick."""
        if run and run.recording:
            run.tick(t, th_cmd, self.theta(r), c_deg=c.tolist(), r_deg=r.tolist(), state=st.state, drives=list(st.drives), fault=st.fault, g474_t=[None if x != x else x for x in st.t.tolist()])
        if run and run.active and run.prog >= run.dur:
            self.run_end("done")

    def _hold_here(self, r) -> None:
        """Enabled with no command yet: the command is what the legs read."""
        self.c_deg = r.copy()
        self.log("on: holding at theta", fmt(self.theta(r)))
        if self.enabling is not None:
            self.enabling, self.task = None, "holding"

    def tick_command(self, t: float, r, run) -> np.ndarray | None:
        """This tick's command (self.c_deg, deg) from its source: the run's step, else a stream's pose, else a min-jerk ramp.
        Returns the run's target theta when a run stepped."""
        th_cmd = None
        if run and run.active:
            th_cmd, self.task = run.step(self.clock.now())
            self.c_deg = to_crank("crank", th_cmd) - self.zero_deg
        if self.stream_rad is not None and self.ramp_deg is None and not (run and run.live) and self.c_deg is not None:
            self.c_deg = np.degrees(self.stream_rad.at(t))  # a stream: the one filter's pose (rad → deg), limited by the rig's budget
        if self.ramp_deg:
            self._ramp_tick(t, self.ramp_deg, r)
        return th_cmd

    def _ramp_tick(self, t: float, ramp: dict, r) -> None:
        """One tick of the min-jerk move or trim `ramp` (ramp_deg); the ramp ends at its last tick."""
        if ramp["t0"] is None:  # its clock starts at its first tick, on the tick's time (the guard's): a ramp made long before a late
            ramp["t0"] = t  # tick, or read on clock.now() mid-tick, is a step the guard reads as an acceleration
        u = min(1.0, max(t - ramp["t0"], 0.0) / ramp["T"])
        self.c_deg = ramp["c0_deg"] + ramp["dq_deg"] * min_jerk(u)[0]
        if u >= 1.0:
            self.note = f"at {fmt(ramp['th_deg'])}: theta " + fmt(self.theta(r))
            self.ramp_deg, self.task = None, "holding"

    def _first_breach(self, err, run) -> tuple[int, float] | None:
        """The first leg whose error exceeds its limit (admit.err_limit), with that limit; None while every leg is within."""
        ramp_legs = self.ramp_deg["legs"] if self.ramp_deg else ()
        phase = run.phase if run else None
        gate = run.start.gate if run else None
        for i in range(6):
            lim = err_limit(ramp_legs, i, phase, gate)
            if lim is not None and err[i] > lim:
                return i, lim
        return None

    def _tick_off(self, t: float, st, r) -> np.ndarray:
        if self.c_deg is not None:  # (a release we asked for ends in off: not an abnormal exit; a release is the page's own)
            if self.task != "releasing":
                self.stop_after_lock(f"state {st.state}: {st.fault}")
        self.c_deg = self.held_deg = None  # (the drives not on: a pending stop's hold is over)
        if self.enabling is not None and (st.state == "fault" or t - self.enabling > ENABLE_TIMEOUT):
            self.note = f"enable failed: {st.state} {st.fault}"
            self.enabling, self.task = None, "idle"
        if self.recovering is not None:
            recover.step(self, st)
        if self.task == "releasing" and st.state == "off":
            self.task = "idle"
        return np.radians(r)  # told what they read

    def frame(self, f) -> None:
        """The runner's camera frames: this rig takes none on the tick (its vision is the board's own, vision/camowner.py)."""

    def start(self) -> None:
        """A companion's start: the runner already runs (attach started it)."""

    def stop(self) -> None:
        """A companion's stop, before the drives are told stop: a command under way is braked and held, never released."""
        if self.c_deg is not None or self.ramp_deg is not None or self.run_live():
            self.do_stop("the rig is closing")

    def refresh_status(self, st, r) -> None:
        if self.clock.now() - self.last_stat >= 0.2:  # the page's legs block (host/cranklevel/rigfold.py snapshot), five times a second
            self.last_stat, self.snap = self.clock.now(), snapshot(self, st, r)


def fmt(th) -> str:
    return " ".join("%.1f" % x for x in th)
