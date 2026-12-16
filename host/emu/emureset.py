"""sim.reset and sim.kind on the emulated machine: a new emulator. The
emulator's ball is compiled into its MuJoCo model and its firmware is a process of its own, so here the session is opened again as the
hub's opening says (host/rules/opening.py), the ball and the power changed (kind: a name of BALLS changes the host's ball too; another spec, hw/ballsample.py, only the physics): the old session is closed as an unplugged device's is (its drives
told stop), the hub absent while the new emulator comes up (its frames say why), then the new session is adopted held (host/served/reallive.py
demote, adopt: nothing moves until a page releases and enables).

reset: power-cycled (cold, on its stops, as the SIM's reset). kind: the new ball, the machine booted at pose 0 when it was on (the SIM's
keeps the pose it stood at and its mode; a new emulator has neither: held). The link clock's speed the pages chose is kept; a paused
clock is the old session's, and the new one runs (sim.reset and sim.kind are not taken while paused: host/emu/emutime.py)."""

from __future__ import annotations

from dataclasses import replace

from hw.ball import BALLS
from hw.ballsample import resolve


def reopen(live, page, msg: dict) -> None:
    """sim.reset, sim.kind (ValueError: refused, as the SIM's)."""
    act = msg["action"]
    if live.absent:
        raise ValueError(f"{act}: the emulator is not up yet ({live.session.machine.why})")
    o = live.opening
    if act == "kind":
        spec = msg["kind"]
        resolve(spec)  # (ValueError: not a ball, with the grammar)
        booted = live.session.status().state == "on"
        # a name of BALLS is a ball the host knows: the host's and the emulator's. Any other spec is an unknown ball: only the physics changes, and
        # the host keeps believing what it did (hw/ballsample.py: zero calibration)
        o = replace(o, ball=spec, truth=None, booted=booted) if spec in BALLS else replace(o, truth=spec, booted=booted)
    else:
        o = replace(o, booted=False)
    live.opening = replace(o, scale=live.session.clock.k)
    live.throw = None  # (the ball it told of is gone with its world)
    live.demote(
        f"sim.{act}: a new emulator ({o.ball}, {'on at pose 0' if o.booted else 'cold'}) is starting",
        first=0.0,
        cause="restarting",
    )
