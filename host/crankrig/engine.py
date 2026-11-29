"""The crank-level rig's control state machine: one `Session`'s machine (the real G474 or the emulator), commanded one raw crank angle
per leg. The platform's IK is not run here: a leg's command is its angle (theta: crankmap.th_q), so the rig needs no platform.

Ported from the legs daemon (host/legs/engine.py), with the ctl file, the per-command ids and the release retry loop gone: a verb
(host/crankrig/verbs.py, host/calverbs.py) acts at once or raises ValueError, and a page reads progress from `snapshot()` (the frame's
`legs` block). `tick()` runs at HZ on the LegsLoop's thread (host/crankrig/loop.py) under the rig's lock, the only sender.

Abnormal -> Stop (braked, holding): a leg reading more than its limit from its command (crankmap.err_limit), the machine leaving `on`,
an exception. A run's file (host/legs/record.py) gets every tick; its stat (host/legs/runstat.py) is computed after it ends."""

from __future__ import annotations

import threading

import numpy as np

from host import calib as _calib
from host.legs import record, runstat
from source import provenance

from .crankmap import Refused, err_limit, minjerk, parse_start, q_th, size_run, th_q
from . import recover
from .looptime import LoopStats
from host import tape

from .run import Run

HZ = 200.0  # loop rate
ENABLE_TIMEOUT = 6.0  # s: an Enable not on by then is a failed one


class Engine:
    def __init__(self, session, runs_dir: str, machine: str = "", link_log: str = ""):
        """`machine`: the spec's text (`emu`, `real:<dev>`), written in every run's header so a table of runs says where each was made."""
        self.s, self.m, self.clock = session, session.machine, session.clock
        self.runs_dir, self.link_log, self.machine = runs_dir, link_log, machine
        session.runner.stop()  # (the LegsLoop is the only sender: the platform's tick would send a pose this rig has none of)
        self.zero = np.degrees(session.calib.zero_error)  # deg per leg: the encoders' zero error (taken out of reads and sends)
        self.c: np.ndarray | None = None  # the raw command (deg) while enabled
        self.ramp: dict | None = None  # a min-jerk move or trim: {c0, dq, T, t0, legs, th, trim}
        self.enabling: float | None = None  # link s the Enable was asked at
        self.recovering: tuple[float, float] | None = None  # (since, last rung) while `recover` climbs (host/crankrig/recover.py)
        self.last_stat = 0.0
        self.note = ""  # the last outcome in words (a refused move, a failed enable, a recover's end): the page shows it
        self.task = "idle"
        self.run: Run | None = None
        self.run_seq = 0
        self.snap: dict = {}
        self.loop = LoopStats(HZ)  # the LegsLoop feeds it each iteration's period
        self.git = provenance.commit()  # the code that runs: every run's header carries it
        self._calib_sha: str | None = None  # the calibration file's sha256, read when a run is armed

    # ---- small things ----
    def log(self, *a) -> None:
        self.s.log.add("crank", text=" ".join(str(x) for x in a))

    def theta(self, r) -> np.ndarray:
        """Theta (deg) of each leg from the G474's crank angles r (deg)."""
        return np.array([q_th(i, r[i] + self.zero[i]) for i in range(6)])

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
        self.run = Run(req, dur, self.run_seq)
        self.run.set_ease(*ease)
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
        self.loop.mark()  # the loop window of this run: its end line carries it
        run.begin(self.clock.now(), th0, self.runs_dir, zero_deg=self.zero.tolist(), turns=list(self.s.calib.turns), fw=msg.fw if msg else None,
                  cfg=msg.cfg if msg else None, link_log=f"{self.link_log} (+ .raw.N: every byte of the wire)",
                  machine=self.machine, scale=self.clock.scale, git=self.git, calibration_sha=self._calib_sha, hz=self.loop.hz)
        self.s.log.add("run", phase="running", to=np.asarray(run.start.to).tolist(), dur=run.dur, th0=th0.tolist(), file=run.file)

    def run_end(self, phase: str, why: str = "") -> None:
        run = self.run
        if run is None or not run.end(phase, why, self.clock.now(), loop=self.loop.window()):
            return
        self.s.log.add("run", phase=phase, why=why, prog=run.prog, file=run.file)
        if run.file:  # the delay and the error after it: off the tick (the fit is ~0.1 s of numpy)
            threading.Thread(target=self._run_stat, args=(run,), daemon=True).start()

    def _run_stat(self, run: Run) -> None:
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

    def do_stop(self, why: str) -> None:
        self.run_end("aborted", why)
        self.log("STOP:", why)
        try:
            self.m.power("stop")
        except Exception as e:
            self.log("stop refused:", e)
        self.c = self.ramp = self.enabling = None
        self.task = "stopped: " + why

    # ---- moves (verb legs.move, calrun.trim) ----
    def start_ramp(self, legs: list[int], th: float, peak: float) -> None:
        """A min-jerk move of `legs` to theta `th` at most `peak` deg/s (the others hold). Refused unless the machine is on and holding."""
        st = self.m.status()
        if st.state != "on" or self.c is None:
            raise Refused(f"the machine is {st.state}")
        if self.run_live():
            raise Refused("a run is under way")
        dq = np.zeros(6)
        for i in legs:
            dq[i] = th_q(i, th) - self.zero[i] - self.c[i]
        T = max(0.5, 1.875 * float(np.abs(dq).max()) / peak)
        self.ramp = {"c0": self.c.copy(), "dq": dq, "T": T, "t0": self.clock.now(), "legs": legs, "th": th, "trim": False}
        self.task = f"move {legs} -> {th:g}"
        self.log("move", legs, "->", th, "raw delta", dq.round(1).tolist(), "T", round(T, 1))

    # ---- the loop ----
    def tick(self) -> None:
        st = self.m.status()
        r = np.degrees(st.q)
        if st.state == "on":
            if self._tick_on(st, r):
                return  # (a whole-turn zero was folded: the next tick is the first of an Enable)
        else:
            self._tick_off(st, r)
        self.refresh_status(st, r)

    def _tick_on(self, st, r) -> bool:
        """One tick while on; True if it folded a zero (nothing was sent, no status)."""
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
            c = self.c = np.array([th_q(i, th_cmd[i]) - self.zero[i] for i in range(6)])
        if self.ramp:
            u = min(1.0, (clock.now() - self.ramp["t0"]) / self.ramp["T"])
            c = self.c = self.ramp["c0"] + self.ramp["dq"] * minjerk(u)
            if u >= 1.0:
                self.note = f"at {self.ramp['th']:g}: theta " + fmt(self.theta(r))
                self.ramp, self.task = None, "holding"
        over = [j for j in range(6) if abs(np.radians(self.zero[j])) > _calib.MAX_ZERO]
        if over and self.ramp is None and not (run and run.live):
            fold_zero(self, over)
            return True
        assert c is not None
        err = np.abs(r - c)
        ramp_legs = self.ramp["legs"] if self.ramp else ()
        phase = run.phase if run else None
        gate = run.start.gate if run else None
        for i in range(6):
            lim = err_limit(ramp_legs, i, phase, gate)
            if lim is not None and err[i] > lim:
                self.do_stop(f"leg {i} reads {r[i]:.2f} commanded {c[i]:.2f} (|err| {err[i]:.2f} > {lim})")
                break
        else:
            self.m.send(np.radians(c), clock.now())
            if run and run.recording:
                run.tick(clock.now(), th_cmd, self.theta(r), c_deg=c.tolist(), r_deg=r.tolist(), state=st.state, drives=list(st.drives),
                         fault=st.fault, g474_t=[None if x != x else x for x in st.t.tolist()])
            if run and run.active and run.prog >= run.dur:
                self.run_end("done")
        return False

    def _tick_off(self, st, r) -> None:
        if self.c is not None:  # (a release we asked for ends in off: not an abnormal exit; a release is the page's own)
            if self.task != "releasing":
                self.do_stop(f"state {st.state}: {st.fault}")
        self.c = None
        self.m.send(np.radians(r), self.clock.now())  # told what they read
        if self.enabling is not None and (st.state == "fault" or self.clock.now() - self.enabling > ENABLE_TIMEOUT):
            self.note = f"enable failed: {st.state} {st.fault}"
            self.enabling, self.task = None, "idle"
        if self.recovering is not None:
            recover.step(self, st)
        if self.task == "releasing" and st.state == "off":
            self.task = "idle"

    def refresh_status(self, st, r) -> None:
        if self.clock.now() - self.last_stat < 0.2:
            return
        self.last_stat = self.clock.now()
        m, run = self.m, self.run
        msg = getattr(m, "msg", None)
        lp = self.loop.summary()
        self.snap = {"state": st.state, "drives": list(st.drives), "fault": st.fault or "", "task": self.task, "note": self.note,
                     "current": list(self.s.calib.current_ma), **lp, "loop_window": self.loop.window(),
                     "cfg_ok": bool(msg is not None and m.holds(msg.cfg)),
                     "theta": [round(float(x), 2) for x in self.theta(r)],
                     "run": None if run is None else {"n": run.n, "phase": run.phase, "prog": run.prog, "dur": run.dur,
                                                      "to": np.asarray(run.start.to).tolist(), "why": run.why, "file": run.file, "stat": run.stat}}


def fmt(th) -> str:
    return " ".join("%.1f" % x for x in th)


def fold_zero(eng: Engine, legs: list[int]) -> None:
    """A zero beyond half a turn is a whole turn plus a fraction: Stop (braked, holding), relabel the whole turn (ORIGIN: nothing moves,
    host/rezero.py), save, Enable again in place. The leg is what it was: its theta is the same. Through calverbs.zero_apply's store."""
    from host import rezero  # noqa: PLC0415

    s = eng.s
    truth = np.radians([th_q(i, th) for i, th in enumerate(eng.th_now())])
    eng.log("fold zero of legs", legs, "zero", eng.zero[legs].round(2).tolist())
    eng.do_stop("whole turn of the zero")
    try:
        out = rezero.rezero(s, truth, legs, lock_timeout=0.05)
    except Exception as e:
        eng.log("fold failed:", e)
        eng.task = f"fold failed (stopped): {e}"
        return
    eng.zero = np.degrees(s.calib.zero_error)
    eng.log("folded: turns", out["turns"], "zero", eng.zero.round(2).tolist())
    eng.begin_enable()
