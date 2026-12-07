"""The one script run: a path followed on the one script clock (host/session/scripts.py Progress), paused and resumed through it, on every
machine and rig. Three uses, one class:

  the sim's and the real platform's script   ScriptRun(name, home_plan, t0, script=…): the planned way home first (home_plan), then the
                                             script about the home's end; `pose(t, host)` is the host mode's; the script time is the clock's.
  the crank-level rig's run                  ScriptRun.for_start(start, dur, n): a path from where the legs are (arrive | roundtrip | traj),
                                             its phase (arming | running | pausing | paused | done | aborted), its tape file (begin/tick/end).

A run moves along a path theta(prog) (prog = seconds of path, 0..dur) at full rate from its first tick; a pause or a resume takes EASE s to
slow to rest / get back to speed, so the command is never a step (the time-warp is the same for every machine; the recorded `theta_cmd` over
`prog` is the path itself, which is what a replay feeds another machine). The crank shapes:
  arrive     theta_i(u) = th0_i + (to - th0_i) (1 - cos pi u)/2, u = prog / dur: there, at rest at both ends
  roundtrip  theta_i(u) = th0_i + (to - th0_i) (1 - cos 2 pi u)/2: there and back, at rest at both ends
  traj       the client's sampled trajectory (uniform dt, linear between samples), starting at rest from where the legs are
"""

from __future__ import annotations

import time

import numpy as np

from host.tapes import tape
from host.rules.admit import ACTIVE, LIVE, Start
from host.base.rigdata import EASE
from host.rules.scriptmath import Script
from host.session.scripts import SCRIPTS, Progress
from host.tapes.tapeout import LEGS_CHANNELS

SHAPE = {
    "arrive": "theta_i(u) = th0_i + (to - th0_i) (1 - cos pi u)/2, u = prog / dur: there, at rest at both ends",
    "traj": "theta_i(t) = the client's sampled trajectory (uniform dt, linear between samples), starting at rest from where the legs are",
    "roundtrip": "theta_i(u) = th0_i + (to - th0_i) (1 - cos 2 pi u)/2, u = prog / dur: there and back, at rest at both ends",
}


class ScriptRun:
    frame = None  # (takes no camera frames)

    def __init__(self, name: str, home_plan, t0: float, *, script: Script | None = None, scale: float = 0.0):
        """A script about its home: `script` is given by the real path (its numbers), else the sim's registry looks `name` up."""
        self.name, self.script, self.home, self.t0, self.scale = name, SCRIPTS[name] if script is None else script, home_plan, t0, scale
        self.progress = Progress(self.script.duration)
        self.progress.last = t0 + home_plan.T  # the script clock starts where the way home ends, not at the first tick that asks for it
        self._init_crank(None, 0.0, 0)

    @classmethod
    def for_start(cls, start: Start, dur: float, n: int = 0) -> "ScriptRun":
        """The crank-level rig's run: `start` (host/rules/admit.py), `dur` s of path, `n` the run's number in its daemon's life."""
        run = cls.__new__(cls)
        run.name, run.script, run.home, run.t0, run.scale = None, None, None, 0.0, 0.0
        run.progress = Progress(dur)
        run._init_crank(start, dur, n)
        return run

    def _init_crank(self, start, dur: float, n: int) -> None:
        self.start, self.dur, self.n = start, dur, n  # n: the run's number in its daemon's life (a client tells a new run's report from the last one's)
        self.phase, self.why = "arming", ""
        self.th0 = np.zeros(6)
        self.file: str | None = None
        self.stat: dict | None = None
        self.buf: list[tuple[float, list, list]] = []  # (link t, theta_cmd, theta_read) of every commanded tick
        self._w: tape.RunWriter | None = None  # open while the run records
        self._closed_w: tape.RunWriter | None = None  # the last file's writer, kept until its thread is joined (settle)
        self.tape_error = ""  # the run's file stopped being written (the writer's error): the run goes on, the record is not whole

    # ---- the platform's: the way home, then the script about it (host/served/realscripts.py, host/session/scriptverb.py)
    def elapsed(self, t: float) -> float:
        """s into the script itself (0 while going home)."""
        return self.progress.prog

    def pose(self, t: float, host) -> np.ndarray:
        if t - self.t0 < self.home.T:  # going home: the planned move's own time
            return self.home(t - self.t0)
        return self.home.end + self.script.trajectory(self.progress.advance(t))

    def over(self, t: float) -> bool:
        return self.elapsed(t) >= self.script.duration

    def state(self, t: float) -> dict:
        """The frame's `script` (name, s into the script, its length)."""
        return {"name": self.name, "elapsed": round(self.elapsed(t), 3), "T": self.script.duration}

    # ---- the crank-level rig's: its clock, phase and tape file (host/cranklevel/rigengine.py)
    @property
    def prog(self) -> float:
        return self.progress.prog

    @property
    def rate(self) -> float:
        return self.progress.rate

    @property
    def want(self) -> bool:
        return self.progress.want

    @want.setter
    def want(self, v: bool) -> None:
        self.progress.want = v

    @property
    def live(self) -> bool:
        return self.phase in LIVE

    @property
    def active(self) -> bool:
        return self.phase in ACTIVE

    @property
    def recording(self) -> bool:
        return self._w is not None

    def begin(self, now: float, th0: np.ndarray, directory: str, *, machine: str, scale: float, hz: float, fw=None, cfg=None, **header) -> None:
        """The first 'on' tick: the starting pose is what the legs were holding; the file opens and its header (tape.header: the one
        builder of the provenance) says what was asked. `directory` is the tapes dir (the daemon's --runs; paths.tapes_dir() by default)."""
        st = self.start
        # at full rate from the first tick: every shape is at rest at its ends by construction (the cosines, the traj's start), so the
        # ease is for a pause or a resume only; easing in from 0 time-warped a short run (a 0.3 s roundtrip ran 0.69 s, peak 0.76 of asked)
        self.th0, self.phase = th0, "running"
        self.progress = Progress(self.dur)
        self.progress.last = now
        self._w = tape.RunWriter.create(directory, time.strftime("%Y%m%d-%H%M%S"), on_error=self._tape_failed)
        self.file = self._w.path
        extra = {} if st.traj is None or st.dt is None else {"cmd_sha1": st.cmd_sha1 or tape.command_hash(st.traj, st.dt)}
        if st.replay_of is not None:
            extra["replay_of"] = st.replay_of
        self._w.line(
            "header",
            **tape.header(
                "legs-run",
                channels=LEGS_CHANNELS,
                machine=machine,
                scale=scale,
                hz=hz,
                fw=fw,
                cfg=cfg,
                wall=time.time(),
                t=now,
                to=np.asarray(st.to).tolist(),
                gate=st.gate,
                dur=self.dur,
                th0=th0.tolist(),
                mode=st.mode,
                shape=SHAPE[st.mode],
                ease_s=EASE,
                **header,
                **extra,
            ),
        )

    def step(self, now: float) -> tuple[np.ndarray, str]:
        """One tick while on: progress advances at `rate` (0 paused .. 1); returns (theta command, the engine's task text)."""
        st = self.start
        self.progress.advance(now)
        if st.traj is not None:
            assert st.dt is not None
            x = min(self.prog / st.dt, len(st.traj) - 1 - 1e-9)
            k = int(x)
            th = st.traj[k] + (st.traj[k + 1] - st.traj[k]) * (x - k)
        else:
            th = self.th0 + (st.to - self.th0) * (1 - np.cos((1 if st.mode == "arrive" else 2) * np.pi * self.prog / self.dur)) / 2
        if self.prog >= self.dur:
            task = "run done"
        elif not self.want and self.rate <= 1e-6:
            self.phase, task = "paused", "run paused (holding)"
        elif not self.want:
            self.phase, task = "pausing", "run pausing"
        else:
            self.phase, task = "running", f"run {self.prog:.1f}/{self.dur:g} s"
        return th, task

    def tick(self, now: float, th_cmd: np.ndarray | None, th_read: np.ndarray, **fields) -> None:
        """Every tick, unrounded: what was commanded (None: nothing yet), what was read, what the G474 said (`fields`)."""
        assert self._w is not None
        if th_cmd is not None:
            self.buf.append((now, th_cmd.tolist(), th_read.tolist()))
        self._w.line(
            "tick",
            wall=time.time(),
            t=now,
            phase=self.phase,
            prog=self.prog,
            rate=self.rate,
            theta_cmd=None if th_cmd is None else th_cmd.tolist(),
            theta_read=th_read.tolist(),
            **fields,
        )

    def end(self, phase: str, why: str, now: float, loop: dict | None = None) -> bool:
        """Close the run (done | aborted); False if it was not live or already over. `loop`: the daemon loop's window over the run
        (host/served/realrun.py: the tick's period statistics), written into the end line with the file's drop count."""
        if self.phase in ("done", "aborted"):
            return False
        self.phase, self.why = phase, why
        if self._w is not None:
            self._w.close("end", phase=phase, why=why, wall=time.time(), t=now, prog=self.prog, **(loop or {}))
            self._closed_w, self._w = self._w, None
        return True

    def _tape_failed(self, err: str) -> None:
        """The writer thread's callback: the file is not whole from here on (the run itself goes on)."""
        self.tape_error = err

    def settle(self, timeout: float | None = None) -> bool:
        """Wait until the file's writer has written its end line (the stat line goes after it); True when it has (or there is none)."""
        if self._closed_w is None:
            return True
        self._closed_w.join(timeout)
        return self._closed_w.done
