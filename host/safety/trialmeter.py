"""A trial: one bounded run of a mode on a real or emulated machine, sampled while it runs and judged by its stage's
checks (host/safety/ladder.py STAGES). The meter reads only what the caller hands it: a watchdog samples it at 20 Hz under the runner's
lock, and nothing here plans. Pure: no I/O, no clock of its own.

Samples are kept as summaries, not as a series: a trial is at most TRIAL_MAX_S long and the checks need a few numbers.
"""

from __future__ import annotations

import math
from dataclasses import dataclass
from datetime import datetime, timezone

import numpy as np
from numpy.typing import ArrayLike

from host.cal.calfile import Check

from .ladder import S2_BALL_MM, STAGES, CheckEntry, Evidence, Summary

TRIAL_MAX_S = 120.0


@dataclass(frozen=True)
class Trial:
    mode: str
    stage: str
    tier: str
    scale: float
    t0: float  # link s the trial started
    secs: float
    record: str | None = None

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
        self.first_seen: float | None = None
        self.seen = 0  # samples with the ball seen, after the first sighting
        self.after = 0  # samples after the first sighting
        self.lost_resets = 0
        self.held = 0.0  # s: the longest stretch of the second half with the ball seen within S2_BALL_MM of where it should rest
        self._since: float | None = None  # link s that stretch began (None: the last sample was not in one)

    def sample(self, t: float, pose: ArrayLike, *, lost: bool = False, off: ArrayLike | None = None) -> None:
        """One watchdog sample at link time t: `pose` (x, y, z mm; roll, pitch, yaw deg). `off`: the seen ball's offset (mm, [x, y]
        on the plate) from where it should rest (None: not seen now)."""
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
            if self.first_seen is not None:
                self.lost_resets += 1
        if off is not None:
            self.first_seen = self.first_seen if self.first_seen is not None else t
        if self.first_seen is not None:
            self.after += 1
            self.seen += off is not None
        if second and off is not None and float(np.hypot(*np.asarray(off, float)[:2])) <= S2_BALL_MM:
            self._since = t if self._since is None else self._since
            self.held = max(self.held, t - self._since)
        else:
            self._since = None

    def summary(self, ended: str, overrun: float) -> Summary:
        """What the stage's checks read. `ended`: "done" | "stop" | "lost" | ...; `overrun`: the tick's late fraction (0..1)."""
        seen_frac = self.seen / self.after if self.after else 0.0
        worst = math.inf if self.bad else self.dev
        return {
            "ended": ended,
            "tier": self.trial.tier,
            "secs": self.trial.secs,
            "dev_mm": worst,
            "roll_deg": math.inf if self.bad else self.roll,
            "pitch_deg": math.inf if self.bad else self.pitch,
            "overrun": overrun,
            "lost": self.lost,
            "seen_frac": seen_frac,
            "lost_resets": self.lost_resets,
            "held_s": round(self.held, 3),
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
