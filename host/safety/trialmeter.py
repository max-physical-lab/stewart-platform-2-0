"""A trial: one bounded run of a mode on a real or emulated machine, sampled while it runs and judged by its stage's
checks (host/safety/ladder.py STAGES). The meter reads only what the caller hands it: a watchdog samples it at 20 Hz under the runner's
lock, and nothing here plans. Pure: no I/O, no clock of its own.

The pose samples are kept as summaries. The ball's sightings are kept as a series (every camera frame's, `see`; a trial is at most
TRIAL_MAX_S long): the trial's ball score is computed from it (host/base/tracking.py `ball_score`) and the recording keeps it (`meta.ball`),
so the score can be computed again from the file.
"""

from __future__ import annotations

import math
from dataclasses import dataclass
from datetime import datetime, timezone
from typing import Any

import numpy as np
from numpy.typing import ArrayLike

from host.base import tracking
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

    def __post_init__(self) -> None:
        if not 0 < self.secs <= TRIAL_MAX_S:
            raise ValueError(f"trial secs {self.secs!r}: want 0 < secs <= {TRIAL_MAX_S:g}")
        if not 0 < self.scale <= 1:
            raise ValueError(f"trial scale {self.scale!r}: want 0 < scale <= 1")
        if self.stage not in STAGES:
            raise ValueError(f"trial stage {self.stage!r}: one of {tuple(STAGES)}")

    def over(self, t: float) -> bool:
        return t >= self.t0 + self.secs


class Meter:
    """Accumulates one trial's samples. `home` (mm, deg) is what the pose checks measure against."""

    def __init__(self, trial: Trial, home: ArrayLike):
        self.trial, self.home = trial, np.asarray(home, float)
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
        self.end = trial.t0 + trial.secs  # link s the trial ended at (`close`: earlier when it was stopped)
        self._ball: dict[str, Any] | None = None

    def see(self, t: float, off: ArrayLike | None) -> None:
        """A camera frame exposed at link time t had the ball `off` (mm, [x, y] on the plate) from where it should rest; None: it saw
        a ball, and the gate did not take the sighting (in the air, sunk, far)."""
        if off is None:
            self.unread.append(round(t - self.trial.t0, 4))
            return
        o = np.asarray(off, float)
        self.off.append((round(t - self.trial.t0, 4), round(float(o[0]), 2), round(float(o[1]), 2)))

    def close(self, t: float) -> None:
        """The trial ended at link time t."""
        self.end = min(t, self.trial.t0 + self.trial.secs)

    def ball(self) -> dict[str, Any]:
        """What the recording keeps of the ball (`meta.ball`): {secs, off, unread, score}; score is tracking.ball_score of them at S2_BALL_MM."""
        if self._ball is None:
            secs = round(self.end - self.trial.t0, 4)
            score = tracking.ball_score(self.off, secs, S2_BALL_MM, unread=self.unread)
            self._ball = {"secs": secs, "off": self.off, "unread": self.unread, "score": score}
        return self._ball

    def sample(self, t: float, pose: ArrayLike, *, lost: bool = False) -> None:
        """One watchdog sample at link time t: `pose` (x, y, z mm; roll, pitch, yaw deg). The ball is not sampled: `see` has every frame."""
        p = np.asarray(pose, float)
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
