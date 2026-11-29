"""The live session's ball modes (host/live.py _enter): Balance, Catch, Return and Rally, each about home, the way
there planned (host/plan.py plan_path) from the waypoints `home` and run first. Catch keeps a Balance behind
it (the hand-off); Return has none (host/returner.py: it strikes and goes home); Rally is Return's with a wall
(host/rallylive.py: the wall's setup from the page, the wall in the plant while the mode is on). Everything is read
off a ModeContext (host/modectx.py), the sim's (`from_live`) or the real machine's, so both build the same modes."""

from __future__ import annotations

from balance.ball import BALLS
from balance.control import Balancer
from catching.filtered import FilteredCatch
from catching.offtick import offtick

from . import rallylive, returner
from .modectx import ModeContext
from .modes import Balance

PLANNER = "model"  # the sim's plans off the tick (catching/offtick.py MODES; host/modectx.py from_live reads it: tests set "proc",
# the same plans without the wall clock: model applies a plan after its measured round trip, so a loaded machine changes the session)


def build(ctx: ModeContext, mode: str, plan):
    """The host mode `mode`, its way home `plan` (host/plan.py plan_path from the waypoints) run first from the next tick."""
    if ctx.warm is not None:  # the camera's sightline model (balance/visual.py), compiled now: on a ball's first airborne
        ctx.warm()  # sighting it stalled the session 0.3–0.6 s (perfmodes profile: Catch, Return; a flick in Balance)
    there = plan, ctx.next_tick()
    if mode == "rally":
        rally = rallylive.of(ctx, there)
        rally.offtick(ctx.offtick)  # pyright: ignore[reportAttributeAccessIssue] — its plans in the planner process, as Return's
        return rally
    if mode == "return":
        ret = returner.of(ctx, there, LiveReturn)
        ret.offtick(ctx.offtick)  # pyright: ignore[reportAttributeAccessIssue] — as Catch's: its plans in the planner process
        return ret
    b = ctx.ball
    bal = Balance(Balancer(b.k, ctx.pivot, ctx.spec), b.k, b.radius * 1e3, ctx.camera, kf=ctx.kf, lag=ctx.lag,
                  log=False, base=ctx.home, approach=there if mode == "balance" else None)
    if mode != "catch":
        return bal
    catch = LiveCatch(BALLS[ctx.ball_name], ctx.camera, bal, approach=there)
    catch.offtick(ctx.offtick)  # its plans in the planner process, applied after their round trip (catching/offtick.py)
    return catch


def rebase(mode, t0: float) -> None:
    """A built mode's way home started at `t0` instead (the real machine installs it under its lock, ticks after building)."""
    if getattr(mode, "approach", None) is not None:
        mode.approach = (mode.approach[0], t0)


LiveCatch = offtick(FilteredCatch)  # the live host's Catch (module level: tests swap it): SteerCatch behind the runtime shield and the
# drives' feasibility filter (catching/filtered.py: its commands stay within the F5 speed field)
LiveReturn = offtick(returner.Return)  # the live host's Return


def wall(ctx: ModeContext, mode: str | None) -> None:
    """The plant's wall for `mode` (host/rallylive.py): the rally's only; every mode change comes through here."""
    rallylive.wall(ctx, mode)
