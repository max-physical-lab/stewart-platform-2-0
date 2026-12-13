"""The sub-step minimum of a scanned cost: a parabola through the scan's best point and its two neighbours."""

from __future__ import annotations

from collections.abc import Sequence

from numpy.typing import NDArray


def parabola_vertex(c: Sequence[float] | NDArray, i: int) -> float | None:
    """The offset (scan steps, from index `i`) of the minimum of the parabola through c[i-1], c[i], c[i+1]. None at an edge of the
    scan, or where the three have no minimum: the scan did not bracket one. A maximum: pass -c."""
    if not 0 < i < len(c) - 1:
        return None
    den = c[i - 1] - 2 * c[i] + c[i + 1]
    return float(0.5 * (c[i - 1] - c[i + 1]) / den) if den > 0 else None
