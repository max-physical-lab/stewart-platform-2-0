"""One run: the path it follows, how far along it is, and its file.

A run moves along a path theta(prog) (prog = seconds of path, 0..dur) at full rate from its first tick; a pause or a resume takes ease s to
slow to rest / get back to speed, so the command is never a step (the time-warp is the same for every machine; the recorded `theta_cmd` over
`prog` is the path itself, which is what a replay feeds another machine). Shapes:
  arrive     theta_i(u) = th0_i + (to - th0_i) (1 - cos pi u)/2, u = prog / dur: there, at rest at both ends
  roundtrip  theta_i(u) = th0_i + (to - th0_i) (1 - cos 2 pi u)/2: there and back, at rest at both ends
  traj       the client's sampled trajectory (uniform dt, linear between samples), starting at rest from where the legs are
The run's phase: arming (waiting for the first 'on' tick) | running | pausing | paused | done | aborted."""

from __future__ import annotations

import time

import numpy as np

from host import tape
from host.tapeout import LEGS_CHANNELS

from .crankmap import ACTIVE, LIVE, Start

def ease_time(peak_dps: float, amax_dps2: float) -> float:
    """s, the time a pause or a resume takes to slow to rest / get back to speed (the progress rate's ramp, 1/ease per s). A path whose crank
    speed is `peak_dps` changes its crank speed at peak/ease: that must stay within the drive's acceleration ceiling `amax_dps2` (the
    servo's amax at the crank), so ease = peak / amax. (It was 0.8 s, a constant: 460× softer than the drive; the start had no ease
    since ceb821a3.) A ceiling-speed ease is about one host tick: the drive's own limit, not a margin."""
    return max(float(peak_dps) / float(amax_dps2), 1e-4)


def path_samples(start, th0: np.ndarray, dur: float, n: int = 40) -> tuple[np.ndarray, np.ndarray]:
    """(θ, dθ/dprog): the run's path at n points over its duration (deg, deg per s of path): the step()'s own formulas."""
    prog = np.linspace(0.0, dur, n)
    if start.traj is not None:
        tr = np.asarray(start.traj, float)
        x = np.clip(prog / start.dt, 0, len(tr) - 1 - 1e-9)
        th = np.stack([np.interp(x, np.arange(len(tr)), tr[:, i]) for i in range(6)], 1)
        dth = np.gradient(th, prog, axis=0)
        return th, dth
    k = 1 if start.mode == "arrive" else 2
    amp = np.asarray(start.to, float) - th0
    th = th0 + amp * (1 - np.cos(k * np.pi * prog / dur)) / 2
    dth = amp * (k * np.pi / dur) * np.sin(k * np.pi * prog / dur) / 2
    return th, dth


def peak_speed(start, th0: np.ndarray, dur: float) -> float:
    """deg/s: the largest crank speed of the run's own path (the cosine shapes' peaks: pi/2 (arrive) and pi (roundtrip) × amplitude / dur;
    a sampled trajectory's largest step / dt)."""
    if start.traj is not None:
        return float(np.max(np.abs(np.diff(np.asarray(start.traj, float), axis=0)))) / float(start.dt)
    amp = float(np.max(np.abs(np.asarray(start.to, float) - th0)))
    return (np.pi / 2 if start.mode == "arrive" else np.pi) * amp / dur


def amax_crank() -> float:
    """deg/s²: the drive's acceleration ceiling at the crank, servo.json's amax (motor rad/s²) over the gearbox ratio, in degrees."""
    from balance.servo import load  # noqa: PLC0415 — the fitted servo (web/assets), read where a run begins
    from host.calib import RATIO  # noqa: PLC0415 — rig.json gearbox.ratio (tests/test_calib.py checks it)

    p, _ = load()
    return float(np.degrees(p["amax"] / RATIO))
SHAPE = {"arrive": "theta_i(u) = th0_i + (to - th0_i) (1 - cos pi u)/2, u = prog / dur: there, at rest at both ends",
         "traj": "theta_i(t) = the client's sampled trajectory (uniform dt, linear between samples), starting at rest from where the legs are",
         "roundtrip": "theta_i(u) = th0_i + (to - th0_i) (1 - cos 2 pi u)/2, u = prog / dur: there and back, at rest at both ends"}


class Run:
    def __init__(self, start: Start, dur: float, n: int = 0):
        self.start, self.dur, self.n = start, dur, n  # n: the run's number in its daemon's life (a client tells a new run's report from the last one's)
        self.phase, self.why = "arming", ""
        self.want, self.prog, self.rate, self.last = True, 0.0, 0.0, 0.0
        self.th0 = np.zeros(6)
        self.ease: float | None = None  # s, set at the first 'on' tick (begin): from the path's own peak speed and the drive's amax
        self.ease_bound = ""  # which bound set it: "torque" (the pose's budget), "amax", or "amax (no pose model)"
        self._ease_plan: tuple[float, str] | None = None  # the pose-aware ease, if the engine computed it (set_ease)
        self.file: str | None = None
        self.stat: dict | None = None
        self.buf: list[tuple[float, list, list]] = []  # (link t, theta_cmd, theta_read) of every commanded tick
        self._w: tape.RunWriter | None = None  # open while the run records
        self._closed_w: tape.RunWriter | None = None  # the last file's writer, kept until its thread is joined (settle)

    @property
    def live(self) -> bool:
        return self.phase in LIVE

    @property
    def active(self) -> bool:
        return self.phase in ACTIVE

    @property
    def recording(self) -> bool:
        return self._w is not None

    def set_ease(self, ease: float, bound: str) -> None:
        """The pose-aware ease (host/planpeak.py ease_for_path), computed before the run is armed; begin() uses it."""
        self._ease_plan = (float(ease), bound)

    def begin(self, now: float, th0: np.ndarray, directory: str, *, machine: str, scale: float, hz: float, fw=None, cfg=None,
              amax_dps2: float | None = None, **header) -> None:
        """The first 'on' tick: the starting pose is what the legs were holding; the file opens and its header (tape.header: the one
        builder of the provenance) says what was asked. `directory` is the tapes dir (the daemon's --runs; paths.tapes_dir() by default)."""
        st = self.start
        # at full rate from the first tick: every shape is at rest at its ends by construction (the cosines, the traj's start), so the
        # ease is for a pause or a resume only; easing in from 0 time-warped a short run (a 0.3 s roundtrip ran 0.69 s, peak 0.76 of asked)
        self.th0, self.prog, self.rate, self.last, self.phase, self.want = th0, 0.0, 1.0, now, "running", True
        if self._ease_plan is not None:
            self.ease, self.ease_bound = self._ease_plan
        else:  # no pose model here: the drive's amax alone (recorded as such)
            self.ease = ease_time(peak_speed(st, th0, self.dur), amax_crank() if amax_dps2 is None else amax_dps2)
            self.ease_bound = "amax (no pose model)"
        self._w = tape.RunWriter.create(directory, time.strftime("%Y%m%d-%H%M%S"))
        self.file = self._w.path
        extra = {} if st.traj is None or st.dt is None else {"cmd_sha1": st.cmd_sha1 or tape.command_hash(st.traj, st.dt)}
        if st.replay_of is not None:
            extra["replay_of"] = st.replay_of
        self._w.line("header", **tape.header("legs-run", channels=LEGS_CHANNELS, machine=machine, scale=scale, hz=hz, fw=fw, cfg=cfg,
                                             wall=time.time(), t=now, to=np.asarray(st.to).tolist(), gate=st.gate, dur=self.dur,
                                             th0=th0.tolist(), mode=st.mode, shape=SHAPE[st.mode], ease_s=self.ease, ease_bound=self.ease_bound, **header, **extra))

    def step(self, now: float) -> tuple[np.ndarray, str]:
        """One tick while on: progress advances at `rate` (0 paused .. 1); returns (theta command, the engine's task text)."""
        st = self.start
        dt = max(0.0, now - self.last)
        self.last = now
        goal = 1.0 if self.want else 0.0
        assert self.ease is not None  # begin() set it
        self.rate += max(-dt / self.ease, min(dt / self.ease, goal - self.rate))
        self.prog = min(self.dur, self.prog + self.rate * dt)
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
        self._w.line("tick", wall=time.time(), t=now, phase=self.phase, prog=self.prog, rate=self.rate,
                     theta_cmd=None if th_cmd is None else th_cmd.tolist(), theta_read=th_read.tolist(), **fields)

    def end(self, phase: str, why: str, now: float, loop: dict | None = None) -> bool:
        """Close the run (done | aborted); False if it was not live or already over. `loop`: the daemon loop's window over the run
        (host/legs/looptime.py), written into the end line with the file's drop count."""
        if self.phase in ("done", "aborted"):
            return False
        self.phase, self.why = phase, why
        if self._w is not None:
            self._w.close("end", phase=phase, why=why, wall=time.time(), t=now, prog=self.prog, **(loop or {}))
            self._closed_w, self._w = self._w, None
        return True

    def settle(self, timeout: float | None = None) -> bool:
        """Wait until the file's writer has written its end line (the stat line goes after it); True when it has (or there is none)."""
        return True if self._closed_w is None else self._closed_w.join(timeout)
