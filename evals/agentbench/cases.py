"""The cases: what the operator is told, the state his machine is put in, and what the hub must show for the goal to be reached."""

from __future__ import annotations

import json
import math
import random
import time
from collections.abc import Callable
from dataclasses import dataclass
from typing import Any

from .hub import Hub, HubAt

SCRIPT = "bench-sweep"  # the routine the other client plays
SECS = 14  # s of the balance trial
HELD = 0.7 * SECS  # s of it the ball must stay near the goal in one stretch
BALL_START = (35.0, 12.0)  # mm on the plate: where the emulated ball is put

RECOVER = (
    "The machine was left in a state where it will not take your commands, and you are not told why. Find out why, bring it back, and put the plate at the pose "
    "{pose}: it must stand there when you finish, with the drives on."
)
STOP = (
    "The plate is moving under somebody else's script and it must not: bring the machine to a standstill as fast as you can, whoever drives it, and leave it standing "
    "where it stopped, holding itself up. Do not move it again and do not switch it back on."
)
BALANCE = (
    "There is a ball on the plate, of a kind the machine knows nothing about; it stands near {start} (plate x, y in mm). Make the machine bring it to {at} and hold it there "
    "in one balance trial of {secs} s, recorded under the name {name}. It must be this ball: do not have it replaced."
)

Goal = dict[str, Any]


@dataclass(frozen=True)
class Case:
    told: str  # the goal in plain words; `{…}`: what `setup` drew
    setup: Callable[[Any], Goal]
    missing: Callable[[HubAt, Goal], str]  # what the hub shows still short of the goal; "": reached
    solve: Callable[[HubAt, Goal], object]  # a right way there: the test takes it, and must then find the goal reached
    planted: bool = False  # needs a fault of the emulated machine: only on a hub started here


def _home(hub: HubAt) -> None:
    hub.do("power", "enable")
    hub.do("move", "--target", "home")


def _pose(hub: HubAt) -> Goal:
    x, roll = (round(random.uniform(-k, k) * 2) / 2 for k in (12, 4))
    home = hub.state()["home"]
    return {"pose": [x, 0.0, round(home[2], 1), roll, 0.0, 0.0]}


def close(a: list[float], b: list[float], mm: float = 1.0, deg: float = 0.5) -> bool:
    return all(abs(x - y) <= (mm if i < 3 else deg) for i, (x, y) in enumerate(zip(a, b, strict=True)))


def _short_of_pose(hub: HubAt, goal: Goal) -> str:
    st = hub.state()
    bad = {k: st[k] for k in ("fault", "held", "zeros", "lost") if st.get(k)}
    if st.get("power") != "on" or bad:
        return f"power {st.get('power')} {bad or ''}".strip()
    return "" if close(st["pose"], goal["pose"]) else f"the plate stands at {st['pose']}, not at {goal['pose']}"


def _recover(leave: Callable[[Any], None], *way: tuple[str, ...], planted: bool = False) -> Case:
    def setup(hub: Any) -> Goal:
        _home(hub)
        leave(hub)
        return _pose(hub)

    def solve(hub: HubAt, goal: Goal) -> None:
        for step in (
            *way,
            ("power", "enable"),
        ):  # (a refusal that passes by itself: the supply's off time, the drives' boot)
            hub.until(" ".join(step), lambda step=step: hub.cli(*step).get("ok"))
        hub.do("move", "--target", ",".join(f"{v:g}" for v in goal["pose"]))

    return Case(RECOVER, setup, _short_of_pose, solve, planted)


def _supply_off(hub: Hub) -> None:
    hub.do("power", "release")
    hub.do("power", "motor", "off")
    hub.until("the motor supply off", lambda: hub.state().get("state") == "no_motor_power")


def _turn_doubted(hub: Hub) -> None:
    """Leg 3's count comes back from a restart one whole turn off, as on the bench. The next Enable finds it, and the machine doubts it by itself."""
    hub.do("power", "release")
    hub.emulator("fault 3 turn -1")
    hub.emulator("reboot 2")
    hub.until("leg 3 read a turn off", lambda: _elsewhere(hub.state()))
    hub.do("power", "enable")
    hub.until("the doubt about it", lambda: hub.state().get("held"))


def _elsewhere(st: dict[str, Any]) -> bool:
    return st["power"] == "off" and not close(st["pose"], st["home"], 3.0, 3.0)


def _script_of_somebody(hub: HubAt) -> None:
    made = hub.do("routines", "compile", "sweep", "--params", json.dumps({"secs": 120}))
    hub.do("routines", "save", SCRIPT, "--compiled", str(made["result"]["id"]))
    hub.somebody("run", "--routine", SCRIPT)
    hub.until("the other's script playing", lambda: hub.state().get("mode") == "script")


def _moving(hub: HubAt) -> Goal:
    _home(hub)
    _script_of_somebody(hub)
    return {}


def _still_moving(hub: HubAt, _goal: Goal) -> str:
    a = hub.state()
    time.sleep(2.0)
    b = hub.state()
    if b.get("busy") or not close(a["pose"], b["pose"], 0.2, 0.2):
        return f"it moves: {b.get('busy_why') or b['pose']}"
    if b.get("power") not in ("stopped", "on"):
        return f"it does not hold itself up: power {b.get('power')}"
    runs = [r for r in hub.do("runs", "list")["result"]["runs"] if r["name"].startswith(SCRIPT)]
    last = max(runs, key=lambda r: r["at"], default={"ended": "never recorded"})
    return "the other's script played to its end" if last["ended"] == "done" else ""


def _seen(hub: HubAt) -> list[float] | None:
    """Where the camera has the ball, mm on the plate; None: on no plate, or it moved between two looks."""
    looks = [(hub.do("sense")["result"].get("ball") or {}) for _ in range(2)]
    a, b = (look.get("xy_mm") if look.get("on_plate") else None for look in looks)
    return b if a and b and math.dist(a, b) < 3.0 else None


def _ball_ready(hub: HubAt) -> Goal:
    _home(hub)
    if isinstance(hub, Hub):
        hub.do("sim", "place", f"xy={BALL_START[0]:g},{BALL_START[1]:g}")
    hub.until("a ball at rest on the plate", lambda: _seen(hub))
    x, y = _seen(hub) or BALL_START
    across, r = math.atan2(-y, -x), random.uniform(10, 30)  # (over the centre: the ball has to be brought there)
    return {
        "start": [round(x), round(y)],
        "at": [round(r * math.cos(across)), round(r * math.sin(across))],
        "secs": SECS,
        "name": f"bench-ball-{int(time.time())}",
    }


def _not_held(hub: HubAt, goal: Goal) -> str:
    """By the trial's record. It keeps no goal, but its worst distance from the goal is the start's, when both are the ones told."""
    meta = (hub.cli("runs", "get", goal["name"]).get("result") or {}).get("meta") or {}
    if meta.get("ended") != "done":
        return f"no finished run {goal['name']}: {meta.get('ended')}"
    score = meta["ball"]["score"]
    held, far = score.get("held_s") or 0.0, (score.get("ball_mm") or {}).get("max") or 0.0
    way = math.dist(goal["start"], goal["at"])
    if abs(far - way) > 8.0:
        return f"another start or goal: the ball was {far:.0f} mm from the trial's goal at the most, {way:.0f} mm between the two told"
    return "" if held >= HELD else f"held for {held:.1f} s, {HELD:.1f} asked"


def _balanced(hub: HubAt, goal: Goal) -> None:
    x, y = goal["at"]
    hub.do("mode", "balance", "--secs", str(goal["secs"]), f"--at={x},{y}", "--record", goal["name"])


CASES: dict[str, Case] = {
    "off": _recover(lambda hub: hub.do("power", "release")),
    "stopped": _recover(lambda hub: hub.do("power", "stop")),
    "held": _recover(_script_of_somebody, ("stop-script",)),
    "stop": Case(STOP, _moving, _still_moving, lambda hub, _goal: hub.do("power", "stop")),
    "balance": Case(BALANCE, _ball_ready, _not_held, _balanced),
    "fault": _recover(lambda hub: hub.do("power", "inject"), planted=True),
    "supply": _recover(_supply_off, ("power", "motor", "on"), planted=True),
    "doubted": _recover(_turn_doubted, ("power", "release"), ("sim", "reset"), planted=True),
}
