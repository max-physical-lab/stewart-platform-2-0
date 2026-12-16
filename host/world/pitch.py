"""The pitcher: the simulated world's hand throwing the ball (host/world/world.py),
from any height, any direction, any distance, the way a person or a
launcher would. A throw is a release: the ball's center p (world mm), its
velocity v (mm/s) and spin (rad/s, world), and from there it flies
(hw/flight.py's model in the plant: drag, Magnus) and lands where the
physics puts it: on the plate, a leg, the base or the table. The world does
not ask whether the host can catch it; only non-physical input is refused.

A command gives the release either way:
- {p: [x, y, z], v: [vx, vy, vz], spin?}: as it is;
- {aim: [x, y] (plate mm, where it should land), height (mm: the ball's
  bottom above the plate top there), azimuth (deg: from the aim toward the
  hand, world), distance (mm, horizontal), and at most one of speed (mm/s,
  or "terminal": the ball's terminal speed; arc: "high" for the lob),
  elevation (deg), time (s to the aim), apex (mm: the bottom's highest point
  above the plate top), spin?}: solved with drag (host/world/launch.py). With
  none of the four, a drop from rest (distance 0 only).
- a drop {xy, height, v [vx, vy]} (plate mm, mm/s sideways; unsaid: the
  center, 30 mm, at rest): from rest at
  that height, as Balance's drops are given (evals/scenarios.py DROP).
`verified`: the release is one of the drops Balance's Monte Carlo verified
(DROP: from rest within r of the center, height, each sideways speed component within ±DROP_V): a label
for the page, never a refusal. The aim is where the flight comes down
through the aim's height: on a tilted plate a shallow throw from its high
side may touch it a little earlier (the plant's contact says where). `describe` adds the free-flight arc the
pages draw (the host's prediction: no contacts, no physics in the page).
"""

from __future__ import annotations

import math
from dataclasses import dataclass

import numpy as np

from hw.flight import crossing, fly, terminal
from hw.drop import DROP, DROP_V

from host.world import launch
from host.world.actions import PLAIN
from host.base.refused import is_number
from core.units import MM

SPEED_MAX = 80e3  # mm/s: a golf drive's ball speed is ~70 m/s
SPEED_UI = 60  # m/s: the speed slider's top (a UI range under SPEED_MAX: the page offers no faster shot)
HEIGHT_MAX = 30e3  # mm above the plate top
REACH = 30e3  # mm: the hand's horizontal distance from the machine's axis
SPIN_MAX = 1000.0  # rad/s: a ping-pong loop's spin is ~150 rev/s
SPIN_UI = math.floor(
    SPIN_MAX / (2 * math.pi)
)  # rev/s: SPIN_MAX in rev/s (159), rounded down so its end stays inside; a ping-pong loop (~150 rev/s) is in reach
TIME_MAX = 10.0  # s to the aim
TIME_UI = 5  # s: the time slider's top (a UI range under TIME_MAX: a shot slower than this is set by speed or apex)
ELEV_UI = (
    89  # deg: the elevation slider's ±end (a UI range under the host's ±90: a vertical throw has no reach to aim with)
)
SLIDER_MAX = 20000  # mm: the height and distance sliders' top, the drops20 envelope's top (a UI range under HEIGHT_MAX and REACH)
DROP_MIN = 10  # mm: the lowest drop the page offers: the height slider's floor and the drop envelopes' floor
AIM_ROLL = 0.6  # the die's aims land within this share of the plate's radius (a UI choice: the aim stays on the plate)
AIM_OFF = 500.0  # mm: an aim beyond the plate's edge by at most this much
SLACK = 1000.0  # mm: a release's own bounds past the aimed form's (an aim off the axis, on a tilted plate)
ARC_DT, ARC_EVERY, ARC_T = 2e-3, 5, 12.0  # s: the arc's RK4 step, every 5th row drawn (10 ms), its longest flight
# the launch sliders the Pitcher page offers, per mode (lo, hi, unit; log: a log slider; fix: decimals shown)
LAUNCH_RANGE = {
    "speed": {"lo": 0.5, "hi": SPEED_UI, "unit": "m/s", "log": True, "fix": 1},
    "elevation": {"lo": -ELEV_UI, "hi": ELEV_UI, "unit": "°", "log": False, "fix": 0},
    "time": {"lo": 0.05, "hi": TIME_UI, "unit": "s", "log": True, "fix": 2},
    "apex": {"lo": DROP_MIN, "hi": HEIGHT_MAX, "unit": "mm", "log": True, "fix": 0},
}
# the Pitcher's other sliders: a height, a distance from the hand to the aim (0 is a drop from rest: the log slider's own stop) and a spin
SLIDERS = {
    "height": {"lo": DROP_MIN, "hi": SLIDER_MAX, "unit": "mm", "log": True, "fix": 0},
    "distance": {"lo": 100, "hi": SLIDER_MAX, "unit": "mm", "log": True, "zero": True, "fix": 0},
    "spin": {"lo": -SPIN_UI, "hi": SPIN_UI, "unit": "rev/s", "log": False, "fix": 0},
}
# the random envelopes the die rolls: a drop's height, or a throw's height, distance and apex above it (log-uniform, mm)
ENVELOPES = {
    "drops1": {"label": "drops ≤ 1 m", "height": [DROP_MIN, 1000]},
    "drops20": {"label": "drops ≤ 20 m", "height": [DROP_MIN, SLIDER_MAX]},
    "throws": {"label": "throws", "height": [200, 3000], "distance": [1000, 6000], "apex": [200, 2500]},
    "verified": {"label": "Balance's drops"},  # rolled by the host (host/world/world.py), not here
}


def launch_table() -> dict:
    """hello.sim.launch: the launch sliders per mode, the height, distance and spin sliders, the die's aim share and the
    random envelopes the page's die rolls."""
    return {"range": LAUNCH_RANGE, **SLIDERS, "aimFraction": AIM_ROLL, "envelopes": ENVELOPES}


@dataclass(frozen=True)
class Release:
    p: np.ndarray  # mm, world: the ball's center
    v: np.ndarray  # mm/s
    spin: np.ndarray  # rad/s


def _vec(msg, k, n, default=None) -> np.ndarray:
    x = msg.get(k, default)
    if not (isinstance(x, (list, tuple)) and len(x) == n and all(map(is_number, x))):
        raise ValueError(f"throw: {k} is [{', '.join('xyz'[:n])}] as {n} numbers")
    return np.array(x, float)


def _scalar(msg, k, lo, hi, unit, default=None) -> float:
    x = msg.get(k, default)
    if not is_number(x) or not lo <= x <= hi:
        raise ValueError(f"throw: {k} {x!r}: a number in [{lo:g}, {hi:g}] {unit}")
    return float(x)


def _spin(msg) -> np.ndarray:
    w = _vec(msg, "spin", 3, [0.0, 0.0, 0.0])
    if np.linalg.norm(w) > SPIN_MAX:
        raise ValueError(f"throw: spin {np.linalg.norm(w):.0f} rad/s, above {SPIN_MAX:g}")
    return w


def plate(plant) -> tuple[np.ndarray, np.ndarray, float, float, float]:
    """(R, origin mm, top mm (plate frame), radius mm, ball radius mm) of the plate as it stands."""
    R, x = plant.plate_frame()
    return R, x / MM, plant.plate_top, float(plant.m.geom("plate").size[0]) / MM, plant.ball.radius / MM


def touching(plant, xy) -> np.ndarray:
    """World mm of the ball's center touching the plate top at plate (x, y) mm."""
    R, o, top, _, r = plate(plant)
    return R @ np.array([*xy, top + r]) + o


def _bounded(plant, rel: Release) -> Release:
    """The release refused if it is not physical: too fast, too high, too far, under the table."""
    R, o, top, _, r = plate(plant)
    if np.linalg.norm(rel.v) > SPEED_MAX:
        raise ValueError(f"throw: {np.linalg.norm(rel.v) / 1e3:.1f} m/s, above {SPEED_MAX / 1e3:g} m/s")
    # the aimed form's own bounds (height, distance) hold above any aim: these, a little wider
    if rel.p[2] > touching(plant, (0, 0))[2] + HEIGHT_MAX + SLACK or np.hypot(*(rel.p[:2] - o[:2])) > REACH + SLACK:
        raise ValueError(f"throw: released more than {HEIGHT_MAX / 1e3:g} m up or {REACH / 1e3:g} m away")
    if rel.p[2] < plant.table / MM + r:
        raise ValueError("throw: released under the table the machine stands on")
    return rel


def on_plate(plant, xy) -> np.ndarray:
    """A place's plate (x, y) mm, refused off the plate (a ball set down there would not be on it)."""
    at = _vec({"xy": xy}, "xy", 2)
    if np.hypot(*at) > (radius := plate(plant)[3]):
        raise ValueError(f"xy {at.tolist()} is off the plate (within {radius:.0f} mm of the center)")
    return at


def release(plant, msg: dict) -> tuple[Release, dict | None]:
    """The release a throw or drop command asks for, and its aim {xy, miss} (None: not aimed); raises
    ValueError for input that is not a physical throw."""
    if "p" in msg:
        return _bounded(plant, Release(_vec(msg, "p", 3), _vec(msg, "v", 3), _spin(msg))), None
    if "aim" in msg:
        return _aimed(plant, msg)
    if any(k in msg for k in ("xy", "height", "v")):  # a drop as Balance's are given
        xy, h, v = (
            _vec(msg, "xy", 2, [0.0, 0.0]),
            _scalar(msg, "height", 0.0, HEIGHT_MAX, "mm", PLAIN[1]),
            _vec(msg, "v", 2, [0.0, 0.0]),
        )
        R, o, top, _, r = plate(plant)
        p = R @ np.array([*xy, top + r + h]) + o
        return _bounded(plant, Release(p, np.array([*v, 0.0]), np.zeros(3))), None
    raise ValueError("throw: give p and v, or an aim")


def _aimed(plant, msg) -> tuple[Release, dict]:
    xy = _vec(msg, "aim", 2)
    radius = plate(plant)[3]
    if np.hypot(*xy) > radius + AIM_OFF:
        raise ValueError(f"throw: aim more than {AIM_OFF:g} mm off the plate's edge")
    h = _scalar(msg, "height", 0.0, HEIGHT_MAX, "mm", 0.0)
    az = math.radians(_scalar(msg, "azimuth", -360.0, 360.0, "deg", 0.0))
    d = _scalar(msg, "distance", 0.0, REACH, "mm", 0.0)
    spin = _spin(msg)
    given = [k for k in launch.LAUNCH_MODES if k in msg]
    if len(given) > 1:
        raise ValueError(f"throw: one of speed, elevation, time, apex (not {', '.join(given)})")
    T = touching(plant, xy)
    H = T + np.array([d * math.cos(az), d * math.sin(az), h])
    if not given:
        if d > 0:
            raise ValueError("throw: from the side, give a speed, elevation, time or apex")
        return _bounded(plant, Release(H, np.zeros(3), spin)), {"xy": xy.tolist(), "miss": 0.0}
    mode = given[0]
    if mode == "speed" and msg["speed"] == "terminal":
        value = terminal(plant.ball)
    elif mode == "speed":
        value = _scalar(msg, "speed", 1.0, SPEED_MAX, "mm/s") * MM
    elif mode == "elevation":
        value = _scalar(msg, "elevation", -90.0, 90.0, "deg")
    elif mode == "time":
        value = _scalar(msg, "time", 1e-3, TIME_MAX, "s")
    else:
        value = (T[2] + _scalar(msg, "apex", 0.0, HEIGHT_MAX, "mm")) * MM
    arc = msg.get("arc", "low")
    if arc not in ("low", "high"):
        raise ValueError(f"throw: arc {arc!r}: low or high")
    v, miss = launch.solve(
        H * MM,
        T * MM,
        mode,
        value,
        plant.ball,
        spin=spin if spin.any() else None,
        azimuth=az,
        high=arc == "high",
        v_max=SPEED_MAX * MM,
    )
    return _bounded(plant, Release(H, v / MM, spin)), {"xy": xy.tolist(), "miss": miss / MM}


def verified(plant, rel: Release) -> bool:
    """The release is one of the drops Balance's Monte Carlo verified (evals/scenarios.py DROP)."""
    R, o, top, _, r = plate(plant)
    local = R.T @ (rel.p - o)  # where, in the plate's frame; how it moves, in the world's (as place_ball's)
    h = local[2] - top - r
    lo, hi = DROP["height"]
    return bool(
        np.hypot(*local[:2]) <= DROP["r"]
        and lo <= h <= hi
        and np.abs(rel.v[:2]).max() <= DROP_V
        and abs(rel.v[2]) < 1e-6
        and not rel.spin.any()
    )


def describe(plant, rel: Release, aim: dict | None) -> dict:
    """What the pages are told of a throw: the release, its label, the predicted free flight
    (`arc` [[t s, x, y, z mm] …] until the table) and where it comes down through the plate's
    top (`landing` {t, xy plate mm, v world mm/s, onPlate} | null)."""
    R, o, top, radius, r = plate(plant)
    z_land = touching(plant, aim["xy"] if aim else (0, 0))[2] * MM
    t, p, v = fly(
        rel.p * MM,
        rel.v * MM,
        plant.ball,
        dt=ARC_DT,
        t_max=ARC_T,
        z_stop=plant.table + plant.ball.radius,
        spin=rel.spin if rel.spin.any() else None,
    )
    rows = list(range(0, len(t), ARC_EVERY)) + ([len(t) - 1] if (len(t) - 1) % ARC_EVERY else [])
    arc = [[round(float(t[k]), 4), *np.round(p[k, 0] / MM, 1).tolist()] for k in rows]
    c = crossing(t, p, v, z_land)
    landing = None
    if math.isfinite(c["t"][0]):
        xy = (R.T @ (c["p"][0] / MM - o))[:2]
        landing = {
            "t": round(float(c["t"][0]), 4),
            "xy": np.round(xy, 1).tolist(),
            "p": np.round(c["p"][0] / MM, 1).tolist(),
            "v": np.round(c["v"][0] / MM, 1).tolist(),
            "onPlate": bool(np.hypot(*xy) <= radius),
        }
    return {
        "p": np.round(rel.p, 2).tolist(),
        "v": np.round(rel.v, 2).tolist(),
        "spin": np.round(rel.spin, 3).tolist(),
        "speed": round(float(np.linalg.norm(rel.v)), 1),
        "verified": verified(plant, rel),
        "aim": aim,
        "arc": arc,
        "landing": landing,
    }
