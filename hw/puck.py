"""Steel pucks: the weights the machine's plate can carry (plant/external.py loads them, the same size on the real plate)."""

import math

STEEL = 7850.0  # kg/m³: a weight's puck


def puck_radius(mass: float) -> float:
    """m: a steel puck as tall as wide (h = 2r) of `mass` kg."""
    return (mass / (STEEL * 2 * math.pi)) ** (1 / 3)
