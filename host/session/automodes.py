"""The session's control-model modes (host/served/realmodes.py): today one, Balance, about home made level to gravity, the way there planned (host/rules/plan.py
plan_path) from the waypoints `home` and run first. Everything is read off a ModeContext (host/session/modectx.py from_real). A new control
model is one more branch here and one entry in host/contract/modereg.py MODES."""

from __future__ import annotations

from control.balancer import Balancer

from host.safety.accel import A_PLAN
from host.session.modectx import ModeContext
from host.session.modes import Balance


def build(ctx: ModeContext, mode: str, plan):
    """The host mode `mode`, its way home `plan` (host/rules/plan.py plan_path from the waypoints) run first from the next tick."""
    if mode != "balance":
        raise ValueError(f"{mode!r} is not a control-model mode (host/contract/modereg.py MODES)")
    if ctx.warm is not None:  # the camera's sightline model (plant/visual.py), compiled now, not on the first sighting
        ctx.warm()
    b = ctx.ball
    law = Balancer(b.k, ctx.pivot, ctx.spec, lag=ctx.lag)
    law.bound(ctx.ik, ctx.base, A_PLAN, ctx.planner.crank_speed_max)  # within the crank's cap as the runtime guard reads it (control/feasible.py)
    law.warm()
    return Balance(law, b.k, b.radius_mm, ctx.camera, kf=ctx.kf, lag=ctx.lag, log=False, base=ctx.base, level=ctx.level, approach=(plan, ctx.next_tick()))


def rebase(mode: Balance, t0: float) -> None:
    """A built mode's way home started at `t0` instead (the real machine installs it under its lock, ticks after building)."""
    if mode.approach is not None:
        mode.approach = (mode.approach[0], t0)
