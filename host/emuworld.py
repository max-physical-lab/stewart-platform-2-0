"""The emulated machine's world: the hand's ball actions (sim.place, drop, throw, flick, push, remove) go to the emulator's process,
where host/world.py ball acts on its plant (host/emu/camwire.py: the same function the SIM's hand calls, the wire its runner for a
push's end). The ball is the camera's world: an emulator launched without its camera (--camera emu) refuses them. A drop or throw
is told to every page as the SIM tells it (host/commands.py sim: {type: throw}), timed in link seconds. The disturbances
(sim.disturb, undisturb, stream) are the SIM's Disturber on the emulator's plant (host/emu/worldwire.py)."""

from __future__ import annotations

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


def disturb(live, page, msg: dict) -> None:
    """sim.disturb, undisturb, stream: on the emulator's plant (host/emu/worldwire.py: the SIM's Disturber), with Balance's settle
    band while Balance runs (host/disturb.py command: a response has settled when the ball has); ValueError: refused, as the SIM's."""
    from balance.control import ControlSpec  # noqa: PLC0415
    from balance.settle import SETTLE_MM  # noqa: PLC0415

    emu = live.session.emulator
    if emu is None:
        raise ValueError("no emulator in this session")
    band = [list(ControlSpec().target), SETTLE_MM] if msg["action"] == "disturb" and live.session.mode == "balance" else None
    emu.disturb({**msg, **({"band": band} if band is not None else {})})  # (the page's message as the SIM's Disturber takes it)


def sim_block(live) -> dict | None:
    """The frame's `sim` (host/report.py's keys) from the emulator's latest world report (EMU_WORLD); None: no emulator or no report yet."""
    emu = getattr(live.session, "emulator", None)
    if emu is None or (w := emu.world) is None:
        return None
    return {"ball": w["ball"], "kind": emu.ball_kind, "throw": live.throw and live.throw["id"], "radius": w["radius"], "load": w["load"],
            "disturb": w["disturb"]}
