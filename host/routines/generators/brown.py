"""Brownian noise about home (host/session/scriptgen.py `brown`, not written again here): 1/f² noise low-passed at `fc` Hz, a seeded path that is
the same for the same seed, faded in and out over `ramp` s, each axis's peak `amp`."""

from __future__ import annotations

from host.routines.schema import Param
from host.session import scriptgen
from host.session.scripts import GEN_DEFAULTS
from host.rules.scriptmath import Script

NAME, VERSION = "brown", 1
DOC = "Brownian noise low-passed at fc Hz, seeded, faded in and out"
_D = GEN_DEFAULTS["brown"]  # the defaults the hub's own brown script has: one set of numbers
SCHEMA = (
    Param("amp", "vec6", [_D["amp"]] * 6, "mm, deg", 0.0, 100.0, "each axis's peak (x y z mm, roll pitch yaw deg); one number is every axis"),
    Param("fc", "num", _D["fc"], "Hz", 0.01, 49.0, "the noise's low-pass corner"),
    Param("secs", "num", _D["secs"], "s", 1.0, 600.0, "length"),
    Param("seed", "int", _D["seed"], "", 0, 2**31 - 1, "the same seed is the same path"),
    Param("ramp", "num", _D["ramp"], "s", 0.1, 300.0, "fade in and out (at most half the length)"),
)


def build(p: dict) -> Script:
    return scriptgen.brown(p["amp"], p["fc"], p["secs"], p["seed"], p["ramp"])


def f_max(p: dict) -> float:
    return p["fc"]
