"""The emulated machine's world: the hand's ball actions (sim.place, drop, throw, flick, push, remove) go to the emulator's process,
where host/world.py ball acts on its plant (host/emu/camwire.py, the wire its runner for a push's end). A throw's preview
(sim.preview) is answered by the same process, to the asking page. The ball is the camera's world: an emulator launched without its
camera (--camera emu) refuses them. A drop or throw is told to every page ({type: throw}), timed in link seconds. The disturbances
(sim.disturb, undisturb, stream) are host/disturb.py's Disturber on the emulator's plant (host/emu/worldwire.py). hello.sim and the
frame's `sim` say what only a simulation has."""

from __future__ import annotations

from control.balancer import ControlSpec
from plant.drop import DWELL, LANDED_MM, SETTLE_MM

KEEP_UP = 0.95  # rt under this share of k is behind
PASSED = ("type", "action")  # the command's own; the rest is the hand's (xy, height, v, roll …), as world.ball reads them


def ball(live, page, msg: dict) -> None:
    emu = live.session.emulator
    if emu is None:
        raise ValueError("no emulator in this session")
    info = emu.ball(msg["action"], **{k: v for k, v in msg.items() if k not in PASSED})  # ValueError: refused
    if info is not None:
        live.throws += 1
        live.throw = {"id": live.throws, "t": live.session.clock.now(), "kind": emu.ball_kind, **info}
        live._out({"type": "throw", "throw": live.throw})


def preview(live, page, msg: dict) -> None:
    """sim.preview: a throw's release and predicted flight on the emulator's world (host/world.py preview), told to the asking page
    only; nothing is thrown."""
    emu = live.session.emulator
    if emu is None:
        raise ValueError("no emulator in this session")
    info = emu.ball("preview", **{k: v for k, v in msg.items() if k not in PASSED})
    live._out({"type": "preview", "to": page, "throw": info})


def disturb(live, page, msg: dict) -> None:
    """sim.disturb, undisturb, stream: on the emulator's plant (host/emu/worldwire.py: host/disturb.py's Disturber), with Balance's
    settle band while Balance runs (a response has settled when the ball has); ValueError: refused."""
    emu = live.session.emulator
    if emu is None:
        raise ValueError("no emulator in this session")
    band = [list(ControlSpec().target), SETTLE_MM] if msg["action"] == "disturb" and live.session.mode == "balance" else None
    emu.disturb({**msg, **({"band": band} if band is not None else {})})  # (the page's message as the Disturber takes it)


def _world(live) -> dict | None:
    emu = getattr(live.session, "emulator", None)
    return None if emu is None else emu.world


def rt(live, k: float) -> float:
    """The frame's rt (link s per wall s, as it ran) from the emulator's latest world report (host/emulator.py
    Emulator.pace); a machine without one runs at its k (a real G474: 1)."""
    return k if (w := _world(live)) is None else w["rt"]


def judge_table() -> dict:
    """The thresholds the catch page judges a catch with (evals/scenarios.py): hello.balance.settle on every machine, and
    hello.sim.landed_mm and hello.sim.dwell on the emulator. The page reads them from hello and never copies them."""
    return {"settle": SETTLE_MM, "landed_mm": LANDED_MM, "dwell": DWELL}


def hello(live, rate: float, plate_top: float, tilt_max: float) -> dict | None:
    """hello.sim: what only a simulation has, as the page's tools read it (the pitcher, the disturbances, pause and the timescale): the
    balls and this one, the plate's top, the timescale and its ceiling, the hand, the drops Balance is verified for, the disturbances'
    kinds and caps (host/disturb.py hello), the launch table and envelopes (host/pitch.py launch_table). None: no emulator (a real machine)."""
    emu = getattr(live.session, "emulator", None)
    if emu is None:
        return None
    from plant.ball import BALLS
    from plant.drop import DROP, DROP_V

    from . import disturb, emutime
    from .link.linkio import MAX_K
    from .pitch import launch_table
    from .world import FLICK, PUSH_S

    t = emutime.state(live.session.clock)
    return {"balls": list(BALLS), "kind": emu.ball_kind, "plateTop": plate_top, "k": t["k"], "paused": t["paused"], "throw": live.throw,
            "hand": {"flick": FLICK, "pushS": PUSH_S}, "kMax": MAX_K,
            "drop": {"r_mm": DROP["r"], "height_mm": list(DROP["height"]), "v_max_mm_s": DROP_V},
            "landed_mm": judge_table()["landed_mm"], "dwell": judge_table()["dwell"],
            "launch": launch_table(),
            "disturb": disturb.hello(rate, BALLS[emu.ball_kind], tilt_max)}


def sim_block(live, time_: dict) -> dict | None:
    """The frame's `sim` from the emulator's latest world report (EMU_WORLD): rtMax, how fast it could run here
    (its serving loop's flat-out pace), and behind (rt under KEEP_UP of k, unpaused) beside the world; None: no emulator or no report yet."""
    if (w := _world(live)) is None:
        return None
    return {"ball": w["ball"], "kind": live.session.emulator.ball_kind, "throw": live.throw and live.throw["id"], "radius": w["radius"],
            "load": w["load"], "disturb": w["disturb"], "rtMax": w["rtMax"], "behind": not time_["paused"] and w["rt"] < KEEP_UP * time_["k"]}
