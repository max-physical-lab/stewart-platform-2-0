"""The live session's ball modes (host/live.py _enter): Balance, Catch and Return, each about home, the way
there planned (host/plan.py plan_path) from the waypoints `home` and run first. Catch keeps a Balance behind
it (the hand-off); Return has none (host/returner.py: it strikes and goes home)."""

from __future__ import annotations

from balance.ball import BALLS
from balance.control import Balancer, pivot

from . import returner
from .catch import Catch
from .modes import Balance
from .plan import plan_path
from .rate import RATE

MODES = ("balance", "catch", "return")


def build(live, mode: str, home: list):
    p = live.plant
    there = plan_path(live.motion.planner, RATE, home, 0.5), live.runner.next
    if mode == "return":
        return returner.of(live, there)
    bal = Balance(Balancer(p.ball.k, pivot(p), live.spec), p.ball.k, p.ball.radius * 1e3, live.sensor.cam, lag=live.lag,
                  log=False, base=p.home, approach=there if mode == "balance" else None)
    return Catch(BALLS[live.ball], live.sensor.cam, bal, approach=there) if mode == "catch" else bal
