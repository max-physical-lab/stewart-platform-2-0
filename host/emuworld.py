"""The emulated machine's world: the hand's ball actions (sim.place, drop, throw, flick, push, remove) go to the emulator's process,
where host/world.py ball acts on its plant (host/emu/camwire.py: the same function the SIM's hand calls, the wire its runner for a
push's end). The ball is the camera's world: an emulator launched without its camera (--camera emu) refuses them. A drop or throw
is told to every page as the SIM tells it (host/commands.py sim: {type: throw}), timed in link seconds."""

from __future__ import annotations

PASSED = ("type", "action", "id", "to")  # the command's own keys; the rest is the hand's (xy, height, v, roll …)


def ball(live, page, msg: dict) -> None:
    emu = live.session.emulator
    if emu is None:
        raise ValueError("no emulator in this session")
    info = emu.ball(msg["action"], **{k: v for k, v in msg.items() if k not in PASSED})  # ValueError: refused, as the SIM's
    if info is not None:
        live.throws += 1
        live.throw = {"id": live.throws, "t": live.session.clock.now(), "kind": emu.ball_kind, **info}
        live._out({"type": "throw", "throw": live.throw})
