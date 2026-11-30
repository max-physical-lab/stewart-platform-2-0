"""sim.reset and sim.kind on the emulated machine: a new emulator. The SIM rebuilds its machine in place (host/commands.py rebuild); the
emulator's ball is compiled into its MuJoCo model and its firmware is a process of its own, so here the session is opened again as the
hub's opening says (host/opening.py), the ball and the power changed: the old session is closed as an unplugged device's is (its drives
told stop), the hub absent while the new emulator comes up (its frames say why), then the new session is adopted held (host/served/reallive.py
demote, adopt: nothing moves until a page releases and enables).

reset: power-cycled (cold, on its stops, as the SIM's reset). kind: the new ball, the machine booted at pose 0 when it was on (the SIM's
keeps the pose it stood at and its mode; a new emulator has neither: held). The link clock's speed the pages chose is kept; a paused
clock is the old session's, and the new one runs (sim.reset and sim.kind are not taken while paused: host/emutime.py)."""

from __future__ import annotations

from dataclasses import replace

from plant.ball import BALLS


def reopen(live, page, msg: dict) -> None:
    """sim.reset, sim.kind (ValueError: refused, as the SIM's)."""
    act = msg["action"]
    if live.absent:
        raise ValueError(f"{act}: the emulator is not up yet ({live.session.machine.why})")
    o = live.opening
    if act == "kind":
        if (ball := msg["kind"]) not in BALLS:
            raise ValueError(f"ball {ball!r}: one of {list(BALLS)}")
        o = replace(o, ball=ball, booted=live.session.status().state == "on")
    else:
        o = replace(o, booted=False)
    live.opening = replace(o, scale=live.session.clock.k)
    live.throw = None  # (the ball it told of is gone with its world)
    live.demote(f"sim.{act}: a new emulator ({o.ball}, {'on at pose 0' if o.booted else 'cold'}) is starting", first=0.0)
