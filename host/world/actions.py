"""The names of the world's hand and its disturbances: the emulator's `sim` actions and the verb table's rows (host/contract/verbtable.py), with
the fields each takes and what it does (a row's help: `sim <action> --help`; the hand refuses any other field).

A pure name table, with no simulator: the real path names these verbs too, and host/world/world.py (which loads the simulated machine's
space) validates its actions against them.
"""

from collections.abc import Mapping

BALL_ACTIONS = (
    "place",
    "drop",
    "throw",
    "flick",
    "push",
    "remove",
)  # the world's hand: the emulator's `sim` actions (the verb table reads it)
DISTURB_ACTIONS = ("disturb", "stream")  # the world's disturbances (host/world/disturb.py)

PLAIN = (40.0, 30.0, 120.0)  # an unaimed drop: within mm of the center, mm high, mm/s rolling inward (within DROP)
FLICK = 400.0  # mm/s sideways
PUSH, PUSH_S = 0.6, 0.5  # m/s² of rolling (600 mm/s²) for 0.5 s, horizontal, fixed in the world

_THROW = ("aim", "height", "azimuth", "distance", "speed", "elevation", "time", "apex", "arc", "spin", "p", "v")
BALL_KEYS: dict[str, tuple[str, ...]] = {  # the fields each ball action takes (k=v on the CLI)
    "place": ("xy",),
    "drop": ("xy", "height", "v", "roll"),
    "throw": _THROW,
    "preview": ("xy", *_THROW),
    "flick": (),
    "push": (),
    "remove": (),
}

SIM_HELP = {  # plate mm: x, y in the plate's frame from its center; a list is written x,y
    "pause": "pause or resume the simulated world",
    "timescale": "run the simulated world at K times real time",
    "place": "set the ball down at rest on the plate. xy=X,Y (plate mm, default 0,0). It is ON the plate, so it does not fall: it rests there while "
    "the plate is level and rolls when it tilts, at once if the plate stands tilted (a plate already home needs nothing first; a tilted one: `move home`) (`state.ball`: [x, y, z] in world mm, z the ball centre's height above the floor, the ball's radius under it: a ball resting on the plate stands at z = plate top + radius; `state.ball_mm_s`: its speed and `state.ball_at_rest` (speed under 1 mm/s): `wait ball_at_rest` returns once it has stayed under that for 0.5 s, or refuses if the ball is gone; or poll `status`; `frame` is the wire form: sim.ball.pos/vel; no `ball` key: no ball, and `state.ball_gone` says when, where and why it left)",
    "drop": f"let the ball go above the plate. No keys: within {PLAIN[0]:g} mm of the center, {PLAIN[1]:g} mm high, rolling inward at {PLAIN[2]:g} mm/s. "
    f"Or xy=X,Y (plate mm, default 0,0), height=H (mm from the plate's top to the ball's bottom, its centre is the ball's radius higher, 21.3 mm for a golf ball; default {PLAIN[1]:g}), v=VX,VY (mm/s, default 0,0). "
    "roll=verified (alone): a random drop Balance is verified for. Nothing catches it unless balance runs; a ball that reaches the table is removed. There is one ball: a drop (or a throw) replaces the one on the plate",
    "throw": "throw the ball. Aimed: aim=X,Y (plate mm), height=H (mm), distance=D (mm to the side), azimuth=DEG and, from the side, one of "
    "speed=MM_S|terminal, elevation=DEG, time=S, apex=MM; arc=low|high, spin=WX,WY,WZ (rad/s). Or as released: p=X,Y,Z (world mm), v=VX,VY,VZ (mm/s)",
    "preview": "the predicted flight of a throw (its keys) or a drop (xy, height, v), sent to the asking page; nothing is thrown",
    "flick": f"kick the ball on the plate {FLICK:g} mm/s sideways in a random direction (the first read after it shows about 5/7 of that, 284 mm/s: the ball starts without spin and grips into a roll). No keys; refused with no ball. A ball that rolls off ends up in `state.ball_gone` (ago_s: machine-clock seconds from when it left to the frame that reports it; at: world mm where it reached the table, z below the plate; why). Under balance the plate then tilts to bring the ball back: its pose moves on its own, that is the controller answering",
    "push": f"push the ball on the plate with {1000 * PUSH:g} mm/s² for {PUSH_S:g} s in a random direction. No keys; refused with no ball",
    "remove": "take the ball out of the world. No keys",
    "reset": "open a new emulator, power-cycled (cold, on its stops): the ball and the disturbances are gone",
    "kind": "a new emulator with another ball (the drives stop, the ball placed and the disturbances are gone: `power enable`, then `sim place`). A name (golf, pingpong, tennis): the host knows that ball. Any other spec is an unknown ball, the host keeps believing its own: rand:SEED (a sampled ball, hw/ballsample.py) or tennis:roll_s=3e-3,mass=0.05 (a ball of the catalog with fields replaced)",
    "disturb": "a hand on the machine. kind=drag|rotate|hit, target=plate|ball (default plate). hit: size=N·s, dir=X,Y,Z (world), point=X,Y "
    "(plate mm). drag (force along the stream's vec, at point) and rotate (torque about z) start at nothing: `sim stream` sets their level",
    "stream": "set a running drag's or rotate's level: vec=X,Y,Z (N; rotate: 0,0,N·m), id=N (default: the newest); end=true ends it. "
    "With no new level for 1 s of simulated time it ends by itself: send the levels from one script (host.client.api), not one command at a time",
}


def check_fields(act: str, msg: Mapping[str, object]) -> None:
    """ValueError when a ball action is given a field it does not take (a field that would be ignored is a mistake to say, not to drop), or a
    `roll` that is not the one there is."""
    keys = BALL_KEYS.get(act)
    if keys is None:
        return  # (not a ball action: its caller says so)
    if bad := sorted(set(msg) - set(keys)):
        raise ValueError(f"unknown {', '.join(bad)} ({'takes ' + ', '.join(keys) if keys else 'takes no keys'})")
    if "roll" in msg and (msg["roll"] != "verified" or len(msg) > 1):
        raise ValueError("roll is `verified`, given alone")
