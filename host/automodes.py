"""The live session's control-model modes (host/live.py _enter, host/served/realmodes.py): today one, Balance, about home, the way there
planned (host/plan.py plan_path) from the waypoints `home` and run first. Everything is read off a ModeContext (host/modectx.py), the
sim's (`from_live`) or the real machine's, so both build the same mode. A new control model is one more branch here and one entry in
host/modereg.py MODES."""

from __future__ import annotations

from control.balancer import Balancer

from .modectx import ModeContext
from .modes import Balance


def build(ctx: ModeContext, mode: str, plan):
    """The host mode `mode`, its way home `plan` (host/plan.py plan_path from the waypoints) run first from the next tick."""
    if mode != "balance":
        raise ValueError(f"{mode!r} is not a control-model mode (host/modereg.py MODES)")
    if ctx.warm is not None:  # the camera's sightline model (plant/visual.py), compiled now, not on the first sighting
        ctx.warm()
    b = ctx.ball
    return Balance(Balancer(b.k, ctx.pivot, ctx.spec), b.k, b.radius * 1e3, ctx.camera, kf=ctx.kf, lag=ctx.lag,
                   log=False, base=ctx.home, approach=(plan, ctx.next_tick()))


def rebase(mode, t0: float) -> None:
    """A built mode's way home started at `t0` instead (the real machine installs it under its lock, ticks after building)."""
    if getattr(mode, "approach", None) is not None:
        mode.approach = (mode.approach[0], t0)
