"""The balancer's certified tilt cap from a home.balance record (control/envelope.py), checked before it is trusted:
every consumer of `cap` (plant/plant.py tilt_cap) reads it through `certified`."""

from __future__ import annotations


def certified(rec: dict, name: str, pivot_mm: float | None = None) -> float:
    """deg: the cap of ball `name`'s record `rec`. Refused: a record without `cone` (the sampled cap alone, 0.03° over the
    cone it covers), one whose cap is not the cone's certified cap within the sampled one (cone.cap_certified, what
    control/envelope.py wrote), one certified about another pivot than `pivot_mm` (mm above the plate; None: not
    checked, a reader without a plant)."""
    if pivot_mm is not None and abs(rec["pivot"] - pivot_mm) > 1e-6:
        raise RuntimeError(
            f"{name}: tilt cap certified about a pivot {rec['pivot']:.6f} mm above the plate, the plant's is {pivot_mm:.6f}: run `npm run space`"
        )
    if "cone" not in rec:
        raise RuntimeError(
            f"{name}: home.balance's cap is sampled, not the certified cone: run `uv run python -m control.envelope`"
        )
    cap = float(rec["cap"])
    if not 0 < cap == float(rec["cone"]["cap_certified"]) <= float(rec["sampled"]):
        raise RuntimeError(
            f"{name}: home.balance's cap {cap}° is not the cone's certified cap {rec['cone']['cap_certified']}° "
            f"within the sampled {rec['sampled']}°: run `uv run python -m control.envelope`"
        )
    return cap
