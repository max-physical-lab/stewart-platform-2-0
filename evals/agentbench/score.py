"""A task's score: components out of 100, and every lost point with its component, the evidence, and (once audited) its category."""

from __future__ import annotations

from dataclasses import dataclass, field


@dataclass
class Score:
    earned: dict[str, float] = field(default_factory=dict)
    worth: dict[str, float] = field(default_factory=dict)
    losses: list[dict] = field(default_factory=list)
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
        return {"total": self.total, "of": sum(self.worth.values()), "earned": self.earned, "losses": self.losses, "inconclusive": self.inconclusive}


def efficiency(calls: int | None, ideal: int, cap: int) -> float:
    """1.0 at `ideal` CLI calls or fewer, falling linearly to 0 at `cap` (None: not measured counts as the cap)."""
    if calls is None:
        return 0.0
    return max(0.0, min(1.0, (cap - calls) / (cap - ideal)))
