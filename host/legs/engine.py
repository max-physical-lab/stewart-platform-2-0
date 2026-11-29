"""The legs bench's control loop: a state machine over one `Session` (the machine: real G474 or the emulator, via host.machsel).

The engine is the only sender (the host's tick loop is stopped: with no platform its FK pose means nothing). `tick()` is called at
HZ by the daemon, on one thread; the page's verbs and the ctl commands (host/legs/ops.py) run on that same thread, between ticks.
Enabled, it commands the raw angle it reads (a hold) or a min-jerk ramp (`move`, a trim) or a run (host/legs/run.py); anything
abnormal -> Stop (braked, holding): a leg reading more than its limit from its command (safety.err_limit), the machine leaving
`on`, an exception. A run's file (host/legs/record.py) gets every tick; its stat (host/legs/runstat.py) is computed after it ends.

State (the daemon and the page read it): `snap` (the page's status, replaced whole each 0.2 s), `status_txt` (the ctl status file's
text) and `status_seq` (changes with each); `task`, `done`/`result` (the last ctl command's id and outcome)."""

from __future__ import annotations

import threading

import numpy as np

from host import calib as _calib
from source import provenance

from . import ops, record, recover, runstat
from .looptime import LoopStats
from .run import Run, calibration_sha
from .safety import Refused, err_limit, minjerk, parse_start, q_th, size_run, th_q

HZ = 200.0  # loop rate
ENABLE_TIMEOUT, RELEASE_RETRY, RELEASE_TIMEOUT = 6.0, 1.0, 12.0  # s


def _stat_of(buf: list) -> dict:
    """runstat.stat of a run buffer (the worker's job, in this process: the thread path, for tests and the no-pool case)."""
    try:
        return runstat.stat([b[0] for b in buf], [b[1] for b in buf], [b[2] for b in buf])
    except Exception as e:  # noqa: BLE001
        return {"slow": True, "error": repr(e)}


class Engine:
    def __init__(self, session, runs_dir: str, link_log: str = "", machine: str = "", stat_pool=None):
        """`machine`: the spec's text (`emu`, `real:<dev>`), written in every run's header so a table of runs says where each was made."""
        self.s, self.m, self.clock = session, session.machine, session.clock
        self.stats = stat_pool  # X62: the run statistics in a worker process (host/legs/statpool.py); None: a thread (tests)
        self.runs_dir, self.link_log, self.machine = runs_dir, link_log, machine
        session.runner.stop()  # (we are the only sender)
        self.zero = np.degrees(session.calib.zero_error)  # deg per leg: the encoders' zero error (the host takes it out of reads and sends)
        self.c: np.ndarray | None = None  # the raw command (deg) while enabled
        self.ramp: dict | None = None
        self.enabling: tuple[str | None, float] | None = None  # (ctl command id | None, since link s)
        self.releasing: tuple[str | None, float] | None = None
        self.recovering: tuple[str | None, float, float] | None = None  # (ctl id, since, last rung) while `recover` climbs (host/legs/recover.py)
        self.last_rel = self.last_stat = 0.0
        self.done = self.result = ""
        self.task = "idle"
        self.run: Run | None = None
        self.run_seq = 0
        self.snap: dict = {}
        self.status_txt, self.status_seq = "", 0
        self.loop = LoopStats(HZ)  # the daemon replaces it with its own rate (Daemon.__init__) and feeds it each iteration's period
        self.git = provenance.commit()  # the code that runs (`git describe --dirty`), once: every run's header carries it
        self._calib_sha: str | None = None  # the calibration file's sha256, read when a run is armed (start_run)

    # ---- small things ----
    def log(self, *a) -> None:
        print(f"[{self.clock.now():8.2f}]", *a, flush=True)

    def theta(self, r) -> np.ndarray:
        """Theta (deg) of each leg from the G474's crank angles r (deg)."""
        return np.array([q_th(i, r[i] + self.zero[i]) for i in range(6)])

    def th_now(self) -> np.ndarray:
        return self.theta(np.degrees(self.m.status().q))

    def finish(self, cid, res) -> None:
        self.done, self.result = cid, res
        self.log("done", cid, res)

    def run_live(self) -> bool:
        return self.run is not None and self.run.live

    # ---- runs ----
    def start_run(self, args: dict) -> dict:
        """The page's `start`: checked (safety.py), then armed: the file opens at the first 'on' tick (an Enable first if it is stopped)."""
        st = self.m.status()
        th = self.theta(np.degrees(st.q))
        try:
            req = parse_start(args, th)
            if self.run_live():
                return {"ok": False, "msg": "a run is under way"}
            if self.ramp:
                return {"ok": False, "msg": "a move is under way: wait a moment"}
            if st.state not in ("on", "stopped"):
                return {"ok": False, "msg": f"the machine is {st.state}: Enable it first (lg on)"}
            dur = size_run(req, th)
        except Refused as e:
            return {"ok": False, "msg": str(e)}
        self.run_seq += 1
        self.run = Run(req, dur, self.run_seq)
        self._calib_sha = calibration_sha()
        if st.state == "stopped":
            self.begin_enable(None)
        return {"ok": True, "msg": f"peak {req.peak:.1f} deg/s, {dur:.2f} s"}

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
        self.log("run start", np.round(run.start.to, 2).tolist(), run.dur, "->", run.file)

    def run_end(self, phase: str, why: str = "") -> None:
        run = self.run
        if run is None or not run.end(phase, why, self.clock.now(), loop=self.loop.window()):
            return
        self.s.log.add("run", phase=phase, why=why, prog=run.prog, file=run.file)
        if run.file:  # the delay and the error left after it (a run stopped before its first commanded tick: slow, n 0): off the tick (X62)
            self._stat_job(run)
        self.log("run", phase, why)

    def _stat_job(self, run: Run) -> None:
        """The run's stat: a worker process (StatPool) hands back its result on the reader thread; with no pool, a thread does the fit."""
        buf = list(run.buf)  # (the run has ended: no more ticks append to it)
        if self.stats is not None:
            self.stats.submit(buf, lambda res: self._stat_done(run, res))
        else:
            threading.Thread(target=lambda: self._stat_done(run, _stat_of(buf)), name="run-stat", daemon=True).start()

    def _stat_done(self, run: Run, res: dict) -> None:
        """The stat's result -> run.stat, one {"kind": "stat"} line at the end of its file, the log."""
        try:
            if "error" in res:
                raise RuntimeError(res["error"])
            assert run.file is not None
            run.settle()  # the writer has the end line down: the stat goes after it
            record.append_stat(run.file, res)
            run.stat = res
            self.log("run stat", "too slow for a delay" if res["slow"] else f"delay {res['delay_ms']:.1f} ms, error after it rms {res['rms']:.3f} max {res['max']:.3f} deg")
        except Exception as e:
            run.stat = {"slow": True, "error": repr(e)}
            self.log("run stat failed:", repr(e))

    # ---- power ----
    def begin_enable(self, cid) -> None:
        self.m.power("enable")
        self.enabling, self.task = (cid, self.clock.now()), "enabling"

    def do_release(self) -> None:
        self.run_end("aborted", "release")
        self.ramp = self.c = None
        self.releasing, self.last_rel, self.task = (None, self.clock.now()), 0.0, "releasing"
        self.log("release (page)")

    def do_stop(self, why: str) -> None:
        self.run_end("aborted", why)
        self.log("STOP:", why)
        try:
            self.m.power("stop")
        except Exception as e:
            self.log("stop refused:", e)
        self.c = self.ramp = self.enabling = self.releasing = None
        self.task = "stopped: " + why

    def try_release(self) -> None:
        """One release attempt (the G474 wants it twice over unknown legs; one that is refused as moving needs a Stop first)."""
        self.last_rel = self.clock.now()
        try:
            self.m.power("release")
        except Exception as e:
            self.log("release:", e)
            try:
                self.m.power("stop")
            except Exception as e2:
                self.log("stop:", e2)

    def shutdown(self, why: str) -> None:
        self.do_stop(why)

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
            self.log("on: holding at theta", ops.fmt(self.theta(r)))
            if self.enabling:
                self.finish(self.enabling[0], "on")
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
                if not self.ramp.get("trim"):
                    self.finish(self.ramp["cid"], f"at {self.ramp['th']:g}: theta " + ops.fmt(self.theta(r)))
                self.ramp, self.task = None, "holding"
        over = [j for j in range(6) if abs(np.radians(self.zero[j])) > _calib.MAX_ZERO]
        if over and self.ramp is None and not (run and run.live):
            ops.fold_zero(self, over)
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
        if self.releasing and clock.now() - self.last_rel > RELEASE_RETRY:
            self.try_release()
        return False

    def _tick_off(self, st, r) -> None:
        clock = self.clock
        if self.c is not None and not self.releasing:  # (a release we asked for ends in off: not an abnormal exit)
            self.do_stop(f"state {st.state}: {st.fault}")
        self.c = None
        self.m.send(np.radians(r), clock.now())  # told what they read
        if self.enabling and (st.state == "fault" or clock.now() - self.enabling[1] > ENABLE_TIMEOUT):
            self.finish(self.enabling[0], f"enable failed: {st.state} {st.fault}")
            self.enabling, self.task = None, "idle"
        if self.recovering:
            recover.step(self, st)
        if self.releasing:
            if st.state == "off":
                self.finish(self.releasing[0], "off")
                self.releasing, self.task = None, "idle"
            elif clock.now() - self.last_rel > RELEASE_RETRY:
                self.try_release()
            if self.releasing and clock.now() - self.releasing[1] > RELEASE_TIMEOUT:
                self.finish(self.releasing[0], f"release failed: {st.state}")
                self.releasing = None

    def refresh_status(self, st, r) -> None:
        if self.clock.now() - self.last_stat < 0.2:
            return
        self.last_stat = self.clock.now()
        m, run = self.m, self.run
        msg = getattr(m, "msg", None)
        lp = self.loop.summary()
        self.snap = {"state": st.state, "drives": list(st.drives), "fault": st.fault or "", "task": self.task, "current": list(self.s.calib.current_ma), **lp,
                     "cfg_ok": bool(msg is not None and m.holds(msg.cfg)), "theta": [round(float(x), 2) for x in self.theta(r)],
                     "run": None if run is None else {"n": run.n, "phase": run.phase, "prog": run.prog, "dur": run.dur, "to": np.asarray(run.start.to).tolist(),
                                                      "why": run.why, "file": run.file, "stat": run.stat}}
        self.status_txt = (f"fw={'0x%08X' % msg.fw if msg else ''} cfg={'0x%08X' % msg.cfg if msg else ''} expect={'0x%08X' % getattr(m, 'expect', 0)}\n"
                           f"state={st.state}\ndrives={','.join(st.drives)}\nfault={st.fault or ''}\ntask={self.task}\n"
                           f"theta={ops.fmt(self.theta(r))}\ndone={self.done}\nresult={self.result}\n"
                           f"loop_ms_max={lp['loop_ms_max']:.2f}\nloop_ms_mean={lp['loop_ms_mean']:.2f}\noverruns={lp['overruns']}\n")
        self.status_seq += 1

