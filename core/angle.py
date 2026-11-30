"""Angles: the degree, and wrapping onto one turn."""

from __future__ import annotations

import math

import numpy as np

DEG = math.pi / 180  # rad per degree: deg * DEG is rad, rad / DEG is deg


def wrap(x):
    """x (rad, scalar or array) onto (−π, π]: atan2(sin, cos), so a value already there comes back to the last bit."""
    return np.arctan2(np.sin(x), np.cos(x))


def wrap_deg(a):
    """a (deg) onto [−180, 180)."""
    return (a + 180.0) % 360.0 - 180.0
