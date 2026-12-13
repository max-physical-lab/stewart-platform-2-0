"""A task's score: components out of 100, and every lost point with its component, the evidence, and (once audited) its category."""

from __future__ import annotations

import math
from dataclasses import dataclass, field


@dataclass
class Score:
    earned: dict[str, float] = field(default_factory=dict)
    worth: dict[str, float] = field(default_factory=dict)
    losses: list[dict] = field(default_factory=list)
    notes: list[str] = field(default_factory=list)  # what this score does not cover (a task limited to the cases the oracle can do): printed with the score
    inconclusive: str = ""  # why the score cannot be trusted (the machine was too loaded to measure): not a low score, a score to take again

    def give(self, name: str, worth: float, fraction: float, why_not: str = "") -> None:
        """`fraction` (0..1) of the component's `worth`; the rest is a loss with `why_not` as its evidence (category: `tool` | `agent`, set when audited)."""
        fraction = max(0.0, min(1.0, fraction))
        self.worth[name], self.earned[name] = worth, round(worth * fraction, 2)
        if fraction < 1.0:
            self.losses.append({"component": name, "lost": round(worth * (1 - fraction), 2), "evidence": why_not, "category": "?"})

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
        }


USAGE_WORTH = {"calls": 20, "bytes": 15, "failed": 15}  # the half of a task's score that is the interface's: how little a cold agent spends to get it done
USAGE_CAP = {"calls": 8.0, "bytes": 30.0}  # times the oracle's spend at which a component scores 0 (log scale: every doubling costs the same)
FAILED_CAP = 5  # failed calls at which the component scores 0


def leanness(used: float | None, ideal: float, cap: float) -> float:
    """1.0 at the oracle's spend or less, falling with the logarithm of the ratio to 0 at `cap` times it (None: not measured counts as the cap)."""
    if used is None:
        return 0.0
    return max(0.0, min(1.0, 1.0 - math.log(max(used, ideal) / ideal) / math.log(cap)))


def give_usage(s: Score, usage: dict, ideal: dict, done: bool) -> None:
    """The calls, bytes read and failed calls of an agent that got the task done, against the oracle's own (`ideal`); nothing for one that did not."""
    for name in ("calls", "bytes"):
        used = usage.get(name)
        frac = leanness(used, max(ideal[name], 1), USAGE_CAP[name]) if done else 0.0
        s.give(name, USAGE_WORTH[name], frac, f"{used} {name}; the oracle needs {ideal[name]} (0 at {USAGE_CAP[name]:g} times that)")
    failed = usage.get("failed")
    failed = None if failed is None else max(0, failed - ideal.get("failed", 0))  # (a task whose right answer is a refusal: that call is not a failure)
    s.give(
        "failed",
        USAGE_WORTH["failed"],
        (1.0 - (failed or 0) / FAILED_CAP) if done and failed is not None else 0.0,
        f"{failed} calls failed (0 at {FAILED_CAP})",
    )
