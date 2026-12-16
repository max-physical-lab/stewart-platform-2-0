"""How many trials per arm separate a difference: the card's own standard turned around, from the per-trial variance the data already shows.

Two arms of n trials each are called different (bench/card/card.py `beats`) when their values differ by more than the larger half-width of their
95 % intervals. A cell's cluster-bootstrap half-width h0 over n0 trials is 1.96 standard errors, and a standard error shrinks as 1/sqrt(n), so
for arms of the same spread the observed difference clears the bar with probability `power` when D >= SE(n) * (1.96 + z_power * sqrt(2)). Solved
for n: n = n0 * (SE0 * (1.96 + z_power * sqrt(2)) / D)^2, never fewer than MIN_UNITS. A D at or under the axis's resolution cannot be
told at any n. The estimate is only as good as the n0 trials it is read from (few trials: a wide guess).
"""

from __future__ import annotations

import math
from statistics import NormalDist
from typing import Any

from bench.card.axes import BY_NAME, MIN_UNITS

Z95 = 1.959964


def trials_needed(half_width: float, n0: int, delta: float, floor: float, power: float = 0.8) -> int | None:
    """Trials per arm for a difference `delta` of an axis whose cell has half-width `half_width` over `n0` trials (None: `delta` is within the
    axis's resolution `floor`, or the spread is not finite)."""
    if delta <= floor or not math.isfinite(half_width):
        return None
    se0 = half_width / Z95
    need = n0 * (se0 * (Z95 + NormalDist().inv_cdf(power) * math.sqrt(2.0)) / delta) ** 2
    return max(MIN_UNITS, math.ceil(need))


def plan(card: dict[str, Any], axis: str, delta: float, power: float = 0.8) -> list[dict[str, Any]]:
    """One row per (ball, source, variant) cell that has an interval on `axis`: its n0, half-width and the trials per arm `delta` needs."""
    ax = BY_NAME[axis]
    rows: list[dict[str, Any]] = []
    for group, by_source in card.items():
        for source, cells in by_source.items():
            for variant, c in cells.items():
                x = c["axes"].get(axis)
                if x is None or x["lo"] is None or x["hi"] is None:
                    rows.append(
                        {
                            "ball": group,
                            "source": source,
                            "variant": variant,
                            "n0": x["n"] if x else 0,
                            "half_width": None,
                            "per_arm": None,
                        }
                    )
                    continue
                h = (x["hi"] - x["lo"]) / 2
                rows.append(
                    {
                        "ball": group,
                        "source": source,
                        "variant": variant,
                        "n0": x["n"],
                        "half_width": h,
                        "per_arm": trials_needed(h, x["n"], delta, ax.floor, power),
                    }
                )
    return rows


def text(rows: list[dict[str, Any]], axis: str, delta: float, power: float) -> str:
    """The plan as lines: per cell, what the data shows and what `delta` needs; and the most any cell needs (the trials to run per arm)."""
    ax = BY_NAME[axis]
    out: list[str] = [
        f"trials per arm to separate {delta:g} {ax.unit} on {axis} at {power:.0%} power (resolution {ax.floor:g}):"
    ]
    for r in rows:
        who = f"{r['ball']} · {r['source']} · {r['variant']}"
        if r["half_width"] is None:
            out.append(f"- {who}: {r['n0']} trials: too few for an interval, run at least 3 first")
        elif r["per_arm"] is None:
            out.append(
                f"- {who}: {delta:g} is within the axis's resolution or its spread is not finite: cannot be told"
            )
        else:
            out.append(f"- {who}: {r['n0']} trials, half-width {r['half_width']:.3g} → {r['per_arm']} per arm")
    need = [r["per_arm"] for r in rows if r["per_arm"] is not None]
    if need:
        out.append(f"most any cell needs: {max(need)} trials per arm")
    return "\n".join(out)
