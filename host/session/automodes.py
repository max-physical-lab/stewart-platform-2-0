"""The session's control-model modes (host/served/realmodes.py): today one, Balance, about home made level to gravity, the way there planned (host/rules/plan.py
plan_path) from the waypoints `home` and run first. Everything is read off a ModeContext (host/session/modectx.py from_real). A new control
model is one more branch here and one entry in host/contract/modereg.py MODES."""

from __future__ import annotations

from control.balancer import Balancer
from control.loopmargin import loop_margin

from host.safety.accel import A_PLAN
from host.session.modectx import ModeContext
from host.session.modes import Balance


def build(ctx: ModeContext, mode: str, plan):
    """The host mode `mode`, its way home `plan` (host/rules/plan.py plan_path from the waypoints) run first from the next tick."""
    if mode != "balance":
        raise ValueError(f"{mode!r} is not a control-model mode (host/contract/modereg.py MODES)")
    b = ctx.ball
    law = Balancer(b.k, ctx.pivot, ctx.cone, ctx.spec, lag=ctx.lag)
    law.bound(
        ctx.ik, ctx.base, A_PLAN, ctx.planner.crank_speed_max
    )  # within the crank's cap as the runtime guard reads it (control/feasible.py)
    law.warm()
    return Balance(
        law,
        b.k,
        b.radius_mm,
        ctx.camera,
        kf=ctx.kf,
        lag=ctx.lag,
        log=False,
        base=ctx.base,
        level=ctx.level,
        cone=ctx.certified,
        approach=(plan, ctx.next_tick()),
    )


def limits(mode) -> dict:
    """A built mode's law as it was bound (control/feasible.py): its cone (deg), the shaper's ω (rad/s), the tilt's rate bound r (mm/s³), dw
    (mm/s⁴), the crank's peak speed (deg/s), how old the command the plate follows may be (ms) and one turn of the loop (ms)
    (control/loopmargin.py); {} for a mode with no such law."""
    law = mode.policy if isinstance(mode, Balance) else None
    if not isinstance(law, Balancer) or law.limits is None or law.K is None:
        return {}
    lim, margin = law.limits, loop_margin(law.K, law.omega, law.lag)
    return {
        "cone_deg": round(law.cone, 3),
        "omega": round(law.omega, 3),
        "w_cap": round(lim.w_cap, 1),
        "dw": round(lim.dw, 1),
        "v_peak": round(lim.v_peak, 1),
        "share": law.spec.share,
        "max_command_age_ms": round(margin.max_command_age_s * 1e3, 1),
        "loop_period_ms": round(margin.period_s * 1e3, 1),
    }


def rebase(mode: Balance, t0: float) -> None:
    """A built mode's way home started at `t0` instead (the real machine installs it under its lock, ticks after building)."""
    if mode.approach is not None:
        mode.approach = (mode.approach[0], t0)
