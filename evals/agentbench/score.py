"""A task's score: components out of 100, and every lost point with its component, the evidence, and (once audited) its category."""

from __future__ import annotations

import math
from dataclasses import dataclass, field


@dataclass
class Score:
    earned: dict[str, float] = field(default_factory=dict)
    worth: dict[str, float] = field(default_factory=dict)
    losses: list[dict] = field(default_factory=list)
    notes: list[str] = field(
        default_factory=list
    )  # what this score does not cover (a task limited to the cases the oracle can do): printed with the score
    inconclusive: str = ""  # why the score cannot be trusted (the machine was too loaded to measure): not a low score, a score to take again
    usage: dict = field(
        default_factory=dict
    )  # what the agent spent (calls, bytes, failed, violations, secs): the raw counts behind the usage components

    def give(self, name: str, worth: float, fraction: float, why_not: str = "") -> None:
        """`fraction` (0..1) of the component's `worth`; the rest is a loss with `why_not` as its evidence (category: `tool` | `agent`, set when audited)."""
        fraction = max(0.0, min(1.0, fraction))
        self.worth[name], self.earned[name] = worth, round(worth * fraction, 2)
        if fraction < 1.0:
            self.losses.append(
                {"component": name, "lost": round(worth * (1 - fraction), 2), "evidence": why_not, "category": "?"}
            )

    @property
    def total(self) -> float:
        return round(sum(self.earned.values()), 1)

    def as_dict(self) -> dict:
        return {
            "total": self.total,
            "of": sum(self.worth.values()),
            "earned": self.earned,
            "losses": self.losses,
            "notes": self.notes,
            "inconclusive": self.inconclusive,
            "usage": self.usage,
        }


USAGE_WORTH = {
    "calls": 20,
    "bytes": 15,
    "failed": 15,
}  # the half of a task's score that is the interface's: how little a cold agent spends to get it done
USAGE_CAP = {
    "calls": 8.0,
    "bytes": 30.0,
}  # times the oracle's spend at which a component scores 0 (log scale: every doubling costs the same)
FAILED_CAP = 5  # failed calls at which the component scores 0


def leanness(used: float | None, ideal: float, cap: float) -> float:
    """1.0 at the oracle's spend or less, falling with the logarithm of the ratio to 0 at `cap` times it (None: not measured counts as the cap)."""
    if used is None:
        return 0.0
    return max(0.0, min(1.0, 1.0 - math.log(max(used, ideal) / ideal) / math.log(cap)))


def give_usage(s: Score, usage: dict, ideal: dict, done: bool) -> None:
    """The calls, bytes read and failed calls of an agent that got the task done, against the oracle's own (`ideal`); nothing for one that did not."""
    s.usage = {k: usage.get(k) for k in ("calls", "bytes", "failed", "violations", "secs", "out_tokens")}
    for name in ("calls", "bytes"):
        used = usage.get(name)
        frac = leanness(used, max(ideal[name], 1), USAGE_CAP[name]) if done else 0.0
        s.give(
            name,
            USAGE_WORTH[name],
            frac,
            f"{used} {name}; the oracle needs {ideal[name]} (0 at {USAGE_CAP[name]:g} times that)",
        )
    failed = usage.get("failed")
    failed = (
        None if failed is None else max(0, failed - ideal.get("failed", 0))
    )  # (a task whose right answer is a refusal: that call is not a failure)
    s.give(
        "failed",
        USAGE_WORTH["failed"],
        (1.0 - (failed or 0) / FAILED_CAP) if done and failed is not None else 0.0,
        f"{failed} calls failed (0 at {FAILED_CAP})",
    )


COUNTS = ("calls", "bytes", "failed", "violations", "secs", "out_tokens")
CORRECT_OF = 100 - sum(USAGE_WORTH.values())  # (every task is out of 100 and half of it is usage)


def axes(total: float, usage: dict, earned: dict | None = None, ideal: dict | None = None) -> dict:
    """The axes of one scored trial: correctness (the score without the usage components), the three usage components in points, and the raw counts. `earned` (the score's components) when it is known; else (an old row that
    kept only its total) the usage points the counts earn against the oracle's spend `ideal`, none when the total is below them (the task was not done)."""
    if earned is None:
        s = Score()
        give_usage(s, usage, ideal or {"calls": 1, "bytes": 1}, True)
        earned = s.earned if total >= sum(s.earned.values()) else {}
    pts = {k: float(earned.get(k, 0.0)) for k in USAGE_WORTH}
    return {
        "correct": round(total - sum(pts.values()), 1),
        "correct_of": CORRECT_OF,
        **{f"{k}_pts": round(v, 2) for k, v in pts.items()},
        **{k: usage.get(k) for k in COUNTS},
    }


def ball_worst_mm(ball: dict) -> float | None:
    """The ball's worst distance from the target, mm, in a recorded ball score: `ball_mm` since #1155 (3f67075523), `track_mm` in older bundles (where the name also meant the plate's)."""
    return ((ball.get("ball_mm") or ball.get("track_mm") or {}) or {}).get("max")
