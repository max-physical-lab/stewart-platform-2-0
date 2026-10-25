"""The live session's ball modes (host/live.py _enter): Balance, Catch, Return and Rally, each about home, the way
there planned (host/plan.py plan_path) from the waypoints `home` and run first. Catch keeps a Balance behind
it (the hand-off); Return has none (host/returner.py: it strikes and goes home); Rally is Return's with a wall
(host/rallylive.py: the wall's setup from the page, the wall in the plant while the mode is on)."""

from __future__ import annotations

from balance.ball import BALLS
from balance.control import Balancer, pivot
from catching.filtered import FilteredCatch
from catching.offtick import offtick

from . import rallylive, returner
from .modes import Balance
from .plan import plan_path
from .rate import RATE

MODES = ("balance", "catch", "return", "rally")
PLANNER = "model"  # the live modes' plans off the tick (catching/offtick.py MODES: tests set "proc", the same plans
# without the wall clock: model applies a plan after its measured round trip, so a loaded machine changes the session)


def build(live, mode: str, home: list):
    p = live.plant
    if p.visual is not None:  # the camera's sightline model (balance/visual.py), compiled now: on a ball's first airborne
        p.visual.at(p.d)  # sighting it stalled the session 0.3–0.6 s (perfmodes profile: Catch, Return; a flick in Balance)
    there = plan_path(live.motion.planner, RATE, home, 0.5), live.runner.next
    if mode == "rally":
        rally = rallylive.of(live, there)
        rally.offtick(PLANNER)  # pyright: ignore[reportAttributeAccessIssue] — its plans in the planner process, as Return's
        return rally
    if mode == "return":
        ret = returner.of(live, there, LiveReturn)
        ret.offtick(PLANNER)  # pyright: ignore[reportAttributeAccessIssue] — as Catch's: its plans in the planner process
        return ret
    bal = Balance(Balancer(p.ball.k, pivot(p), live.spec), p.ball.k, p.ball.radius * 1e3, live.sensor.cam, kf=live.kf, lag=live.lag,
                  log=False, base=p.home, approach=there if mode == "balance" else None)
    if mode != "catch":
        return bal
    catch = LiveCatch(BALLS[live.ball], live.sensor.cam, bal, approach=there)
    catch.offtick(PLANNER)  # its plans in the planner process, applied after their round trip (catching/offtick.py)
    return catch


LiveCatch = offtick(FilteredCatch)  # the live host's Catch (module level: tests swap it): SteerCatch behind the runtime shield and the
# drives' feasibility filter (catching/filtered.py: its commands stay within the F5 speed field)
LiveReturn = offtick(returner.Return)  # the live host's Return


def wall(live, mode: str) -> None:
    """The plant's wall for `mode` (host/rallylive.py): the rally's only; every mode change comes through here."""
    rallylive.wall(live, mode)
