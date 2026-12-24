"""A trial: one bounded run of a mode on a real or emulated machine, sampled while it runs and judged by its stage's
checks (host/safety/ladder.py STAGES). The meter reads only what the caller hands it: a watchdog samples it at 20 Hz under the runner's
lock, and nothing here plans. Pure: no I/O, no clock of its own.

The pose samples are kept as summaries. The ball's sightings are kept as a series (every camera frame's, `see`; a trial is at most
TRIAL_MAX_S long): the trial's ball score is computed from it (host/base/tracking.py `ball_score`) and the recording keeps it (`meta.ball`),
so the score can be computed again from the file.

A trial that runs a ball test (`Trial.test`, control/balltests.py) is judged by the test's own marks instead (host/base/balljudge.py). Its time is first the
start's (START_S at most); `begin` starts the program's clock, and a new meter with it.
"""

from __future__ import annotations

import math
from dataclasses import dataclass, replace
from datetime import datetime, timezone
from typing import Any

import numpy as np
from numpy.typing import ArrayLike

from control.balltests import Program
from host.base import balljudge, tracking
from host.cal.calfile import Check

from .ladder import S2_BALL_MM, STAGES, CheckEntry, Evidence, Summary

TRIAL_MAX_S = 120.0


@dataclass(frozen=True)
class Trial:
    mode: str
    stage: str
    scale: float
    t0: float  # link s the trial started
    secs: float
    record: str | None = None
    ctl: str = ""  # the law's settings this trial ran with, 'k=v,…' ("": the deploy's)
    test: Program | None = None  # the ball test it runs (None: the ball is only held)
    start_s: float | None = None  # s the ball took to come to rest at the start (None: it has not yet, or no test)
    asked: str | None = None  # the id its command gave (None: it gave none)

    def __post_init__(self) -> None:
        if not 0 < self.secs <= TRIAL_MAX_S:
            raise ValueError(f"trial secs {self.secs!r}: want 0 < secs <= {TRIAL_MAX_S:g}")
        if not 0 < self.scale <= 1:
            raise ValueError(f"trial scale {self.scale!r}: want 0 < scale <= 1")
        if self.stage not in STAGES:
            raise ValueError(f"trial stage {self.stage!r}: one of {tuple(STAGES)}")

    def over(self, t: float) -> bool:
        return t >= self.t0 + self.secs

    def begin(self, t: float) -> Trial:
        """The trial from link time t on, when the ball has come to rest at the start: the program's own time."""
        assert self.test is not None
        return replace(self, t0=t, secs=self.test.secs, start_s=round(t - self.t0, 3))


class Meter:
    """Accumulates one trial's samples. `home` (mm, deg) is what the pose checks measure against."""

    def __init__(self, trial: Trial, home: ArrayLike, cap_deg: float | None = None, fps: float | None = None):
        """`cap_deg`: the law's tilt cap (a test's verdict says how near the tilt was to it); `fps`: the frames a second the camera is to give (a test
        that failed on fewer is void; None: they are not counted)."""
        self.trial, self.home, self.cap_deg, self.fps = trial, np.asarray(home, float), cap_deg, fps
        self.n = 0
        self.dev = 0.0  # max |xyz − home| (mm) over the second half
        self.roll = self.pitch = 0.0  # max |roll|, |pitch| (deg) over the second half
        self.bad = False  # a non-finite pose: no check may pass on it
        self.lost = False
        self.lost_resets = 0  # pose samples without a pose, after the ball was first seen
        self.off: list[
            tuple[float, float, float]
        ] = []  # (s from t0, dx, dy mm from where the ball should rest) of every frame that had it
        self.unread: list[float] = []  # (s from t0) of every frame that saw a ball the gate did not take
        self.frames: list[float] = []  # (s from t0) of every frame, with a ball or without
        self.at: list[tuple[float, float, float]] = []  # (s from t0, x, y mm on the plate) of the same frames as `off`
        self.plate: list[
            tuple[float, float, float]
        ] = []  # a test's: (s from t0, the tilt asked, the plate's off it) deg, per sample
        self.pushed: list[tuple[float, float, float]] = []  # a test's: (s from t0, vx, vy mm/s asked) of each push made
        self.end = trial.t0 + trial.secs  # link s the ball is scored up to (`close`: earlier when it was stopped)
        self._ball: dict[str, Any] | None = None

    def see(self, t: float, xy: ArrayLike | None, goal: ArrayLike = (0.0, 0.0), ball: bool = True) -> None:
        """A camera frame exposed at link time t had the ball at `xy` (mm on the plate), which was to rest at `goal`; None: it saw
        a ball, and the gate did not take the sighting (in the air, sunk, far), or (`ball` False) none was read in it."""
        when = round(t - self.trial.t0, 4)
        self.frames.append(when)
        if not ball:
            return
        if xy is None:
            self.unread.append(when)
            return
        x, y = np.asarray(xy, float)
        gx, gy = np.asarray(goal, float)
        self.off.append((when, round(float(x - gx), 2), round(float(y - gy), 2)))
        self.at.append((when, round(float(x), 2), round(float(y), 2)))

    def push(self, t: float, v: tuple[float, float]) -> None:
        """At link time t the ball's run-up to a push of `v` (mm/s) began."""
        self.pushed.append((round(t - self.trial.t0, 3), *v))

    def close(self, t: float) -> None:
        """The ball is scored up to link time t (the first of several calls holds: a Balance goes on after it to put the ball down)."""
        self.end = min(t, self.end)

    @property
    def cut(self) -> bool:
        """The ball is scored up to a time before the trial's own end: the trial did not run its length."""
        return self.end < self.trial.t0 + self.trial.secs

    def ball(self) -> dict[str, Any]:
        """What the recording keeps of the ball (`meta.ball`): {secs, off, unread, score}; score is tracking.ball_score of them at S2_BALL_MM."""
        if self._ball is None:
            secs = round(self.end - self.trial.t0, 4)
            score = tracking.ball_score(self.off, secs, S2_BALL_MM, unread=self.unread)
            self._ball = {"secs": secs, "off": self.off, "unread": self.unread, "score": score}
        return self._ball

    def tested(self, ended: str) -> dict[str, Any] | None:
        """What the recording keeps of a ball test (`meta.test`): its program, when its clock began (link s; None: never), what `judge` read of the plate and
        the pushes, and the verdict; None: the trial runs no test."""
        tr = self.trial
        if tr.test is None:
            return None
        began = tr.start_s is not None
        verdict = balljudge.judge(
            tr.test,
            self.at,
            round(self.end - tr.t0, 4),
            started=began,
            ended=ended,
            pushed=self.pushed,
            plate=self.plate,
            cap_deg=self.cap_deg,
            camera=None if self.fps is None else (self.frames, self.fps),
        )
        return {
            "program": tr.test.to_dict(),
            "t0": tr.t0 if began else None,
            "start_s": tr.start_s,
            "ended": ended,
            "pushed": self.pushed,
            "plate": self.plate,
            "cap_deg": self.cap_deg,
            "verdict": verdict,
        }

    def sample(self, t: float, pose: ArrayLike, *, lost: bool = False, asked: ArrayLike | None = None) -> None:
        """One watchdog sample at link time t: `pose` (x, y, z mm; roll, pitch, yaw deg), and the pose `asked` of the plate then. The ball is not sampled:
        `see` has every frame."""
        p = np.asarray(pose, float)
        if self.trial.test is not None and asked is not None and np.isfinite(p).all():
            q = np.asarray(asked, float)
            tilt, behind = math.dist(q[3:5], self.home[3:5]), math.dist(q[3:5], p[3:5])
            self.plate.append((round(t - self.trial.t0, 3), round(tilt, 2), round(behind, 2)))
        second = t >= self.trial.t0 + self.trial.secs / 2
        self.n += 1
        if not np.isfinite(p).all():
            self.bad = True
        elif second:
            self.dev = max(self.dev, float(np.linalg.norm(p[:3] - self.home[:3])))
            self.roll = max(self.roll, abs(float(p[3])))
            self.pitch = max(self.pitch, abs(float(p[4])))
        if lost:
            self.lost = True
            if self._first_seen() is not None:
                self.lost_resets += 1

    def _first_seen(self) -> float | None:
        """The trial time of the first sighting inside the trial (a frame exposed before t0 is the settling before it: `off` keeps it, no score counts it)."""
        return next((t for t, _, _ in self.off if t >= 0), None)

    def seen_frac(self) -> float:
        """The share of the trial from the first sighting on that the camera had the ball, by the frames' own exposure times
        (tracking.ball_score's `unseen_s` without `unread`: a sighting the gate did not take is no sight of the ball here): not by when a tick
        looked, which a late frame reads as unseen (#652)."""
        first = self._first_seen()
        score = (
            {} if first is None else tracking.ball_score(self.off, self.end - self.trial.t0, S2_BALL_MM, start=first)
        )
        return 1.0 - score["unseen_s"] / score["secs"] if score.get("secs") else 0.0

    def summary(self, ended: str, overrun: float) -> Summary:
        """What the stage's checks read. `ended`: "done" | "stop" | "lost" | ...; `overrun`: the tick's late fraction (0..1)."""
        worst = math.inf if self.bad else self.dev
        half = tracking.ball_score(
            self.off, self.trial.secs, S2_BALL_MM, start=self.trial.secs / 2
        )  # (the ladder judges the second half)
        return {
            "ended": ended,
            "secs": self.trial.secs,
            "dev_mm": worst,
            "roll_deg": math.inf if self.bad else self.roll,
            "pitch_deg": math.inf if self.bad else self.pitch,
            "overrun": overrun,
            "lost": self.lost,
            "seen_frac": self.seen_frac(),
            "lost_resets": self.lost_resets,
            "held_s": half.get("held_s", 0.0),
        }


def verdict(stage: str, summary: Summary) -> tuple[bool, list[Check]]:
    """(passed, the checks): passed when every check of the stage holds."""
    checks = STAGES[stage].checks(summary)
    return all(c.ok for c in checks), checks


def judge(
    trial: Trial,
    summary: Summary,
    *,
    machine: str,
    sig: str,
    run: str | None = None,
    rig_sha: str | None = None,
    git: str | None = None,
    at: datetime | None = None,
) -> Evidence:
    """The evidence of a finished trial: what the ladder keeps (host/safety/ladder.py Ladder.add), passed or not."""
    ok, checks = verdict(trial.stage, summary)
    when = (at or datetime.now(timezone.utc)).strftime("%Y-%m-%dT%H:%M:%SZ")
    entries: list[CheckEntry] = [{"name": c.name, "value": c.value, "limit": c.limit, "ok": c.ok} for c in checks]
    return Evidence(
        stage=trial.stage,
        mode=trial.mode,
        machine=machine,
        scale=trial.scale,
        secs=trial.secs,
        ended=summary["ended"],
        ok=ok and summary["ended"] == "done",
        checks=entries,
        sig=sig,
        at=when,
        run=run,
        rig_sha=rig_sha,
        git=git,
    )
