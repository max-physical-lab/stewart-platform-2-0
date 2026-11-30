"""The emulated machine's world: the hand's ball actions (sim.place, drop, throw, flick, push, remove) go to the emulator's process,
where host/world.py ball acts on its plant (host/emu/camwire.py: the same function the SIM's hand calls, the wire its runner for a
push's end). A throw's preview (sim.preview) is answered by the same process, to the asking page. The ball is the camera's world: an emulator launched without its camera (--camera emu) refuses them. A drop or throw
is told to every page as the SIM tells it (host/commands.py sim: {type: throw}), timed in link seconds. The disturbances
(sim.disturb, undisturb, stream) are the SIM's Disturber on the emulator's plant (host/emu/worldwire.py)."""

from __future__ import annotations

from balance.control import ControlSpec
from balance.settle import SETTLE_MM

KEEP_UP = 0.95  # rt under this share of k is behind (host/report.py: the SIM's)
PASSED = ("type", "action")  # the command's own; the rest is the hand's (xy, height, v, roll …), as the SIM's world.ball reads them


def ball(live, page, msg: dict) -> None:
    emu = live.session.emulator
    if emu is None:
        raise ValueError("no emulator in this session")
    info = emu.ball(msg["action"], **{k: v for k, v in msg.items() if k not in PASSED})  # ValueError: refused, as the SIM's
    if info is not None:
        live.throws += 1
        live.throw = {"id": live.throws, "t": live.session.clock.now(), "kind": emu.ball_kind, **info}
        live._out({"type": "throw", "throw": live.throw})


def preview(live, page, msg: dict) -> None:
    """sim.preview: a throw's release and predicted flight on the emulator's world (host/world.py preview), told to the asking page
    only, as the SIM tells it (host/commands.py sim); nothing is thrown."""
    emu = live.session.emulator
    if emu is None:
        raise ValueError("no emulator in this session")
    info = emu.ball("preview", **{k: v for k, v in msg.items() if k not in PASSED})
    live._out({"type": "preview", "to": page, "throw": info})


def disturb(live, page, msg: dict) -> None:
    """sim.disturb, undisturb, stream: on the emulator's plant (host/emu/worldwire.py: the SIM's Disturber), with Balance's settle
    band while Balance runs (host/disturb.py command: a response has settled when the ball has); ValueError: refused, as the SIM's."""
    emu = live.session.emulator
    if emu is None:
        raise ValueError("no emulator in this session")
    band = [list(ControlSpec().target), SETTLE_MM] if msg["action"] == "disturb" and live.session.mode == "balance" else None
    emu.disturb({**msg, **({"band": band} if band is not None else {})})  # (the page's message as the SIM's Disturber takes it)


def _world(live) -> dict | None:
    emu = getattr(live.session, "emulator", None)
    return None if emu is None else emu.world


def rt(live, k: float) -> float:
    """The frame's rt (host/report.py: link s per wall s, as it ran) from the emulator's latest world report (host/emulator.py
    Emulator.pace); a machine without one runs at its k (a real G474: 1)."""
    return k if (w := _world(live)) is None else w["rt"]


def sim_block(live, time_: dict) -> dict | None:
    """The frame's `sim` (host/report.py's keys) from the emulator's latest world report (EMU_WORLD): rtMax, how fast it could run here
    (its serving loop's flat-out pace), and behind (rt under KEEP_UP of k, unpaused) beside the world; None: no emulator or no report yet."""
    if (w := _world(live)) is None:
        return None
    return {"ball": w["ball"], "kind": live.session.emulator.ball_kind, "throw": live.throw and live.throw["id"], "radius": w["radius"],
            "load": w["load"], "disturb": w["disturb"], "rtMax": w["rtMax"], "behind": not time_["paused"] and w["rt"] < KEEP_UP * time_["k"]}
