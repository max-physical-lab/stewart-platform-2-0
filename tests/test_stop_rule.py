"""The rule: a command admitted before a Stop never moves, energizes or writes after it, whichever moment the Stop comes at.

One row per command that acts (`ACTS`); every other command of the hub is in `NOT_ACTS` with why it need not be. Each acting command runs through the hub
(tests/stopbench.py) once with no Stop, which shows what it does and the moments it passes through, then once for each of those moments with a Stop just
before it: nothing it does may come after."""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass, field
from types import SimpleNamespace
from typing import Any

import numpy as np
import pytest

from host.contract import verbs
from host.cal import calib
from host.routines import compile as routine_compile
from host.routines import store
from core import paths
from host.rules import opening
from host.served import realmodes
from host.served.realmodes import Plan, Request
from host.session import automodes, modectx
from host.session.modegate import Snapshot
from tests.calfixtures import GOOD, write_cal_file
from tests.helpers import stamp
from tests.stopbench import HOME, Bench

DOUBT = "zeros in doubt: a test's"


def nothing(b: Bench) -> None:
    pass


def supply_off(b: Bench) -> None:
    b.daemon.supply = False
    b.session.machine.motor_power(0)


class Ball(SimpleNamespace):
    label = "balance"

    def pose(self, t: float, host: Any) -> np.ndarray:
        return HOME.copy()


def balance(b: Bench) -> None:
    p = Plan(Request("balance", 1.0, 0.25, None, "home"), "s", 0.25)
    policy = SimpleNamespace(r=np.zeros(2), check_path=None, set_path=None)
    policy.set_target = lambda xy: b.asked.append("a target")
    b.mp.setattr(realmodes.modegate, "snapshot", lambda live: Snapshot(kind="real", sig="sig"))
    b.mp.setattr(realmodes, "plan", lambda snap, msg: p)
    b.mp.setattr(modectx, "from_real", lambda live, scale, ctl=None: SimpleNamespace(level=np.zeros(6), base=HOME))
    b.mp.setattr(automodes, "build", lambda ctx, mode, way: Ball(policy=policy))
    b.mp.setattr(automodes, "rebase", lambda mode, t: None)
    b.mp.setattr(automodes, "limits", lambda mode: {})


def running(*msgs: dict) -> Callable[[Bench], None]:
    def ready(b: Bench) -> None:
        for msg in msgs:
            b.first(msg)

    return ready


def routine(b: Bench) -> None:
    c = routine_compile.compile_routine("waypoints", {"points": [{"x": 0.0, "y": 0.0, "z": 0.0, "roll": 0.0, "pitch": 0.0, "yaw": 0.0, "move": 1.0, "dwell": 1.0}] * 2})
    store.save(paths.routines_dir(), "still", c.routine, c.recipe, stamp())


def landing(b: Bench) -> None:
    from host.calrun import calmarks

    b.mp.setattr(calmarks, "homing_doc", lambda q, px: {"frames": 1})
    b.session.runner.sensor = SimpleNamespace(unlinger=lambda: False)


def doubted(b: Bench) -> None:
    b.session.machine.zeros_unverified = DOUBT


@dataclass
class Act:
    msg: dict
    does: str
    state: str = "on"
    ready: Callable[[Bench], None] = nothing


POSE = HOME.tolist()
SCRIPT = {"type": "script", "name": "routine", "routine": "still"}
ACTS = {
    "power.enable": Act({"type": "power", "action": "enable"}, "power enable", "off"),
    "power.clear": Act({"type": "power", "action": "clear"}, "power clear", "fault"),
    "power.reboot": Act({"type": "power", "action": "reboot", "leg": 2}, "power reboot", "off"),
    "power.inject": Act({"type": "power", "action": "inject"}, "power inject"),
    "power.motor": Act({"type": "power", "action": "motor", "state": "on"}, "power motor on", "off", supply_off),
    "move": Act({"type": "move", "target": POSE}, "a motion"),
    "park": Act({"type": "park"}, "a motion"),
    "mode": Act({"type": "mode", "mode": "balance", "secs": 1.0}, "a motion", ready=balance),
    "stream": Act({"type": "stream", "target": POSE}, "a motion"),
    "script": Act(SCRIPT, "a motion", ready=routine),
    "calrun.vision.check": Act({"type": "calrun", "action": "vision.check"}, "a write", "off", doubted),
    "calrun.vision.apply": Act({"type": "calrun", "action": "vision.apply"}, "a write", "off"),
    "calrun.vision.follow": Act({"type": "calrun", "action": "vision.follow", "on": True}, "Follow"),
    "calrun.recalibrate": Act({"type": "calrun", "action": "recalibrate"}, "power enable", "off"),
    "calrun.current": Act({"type": "calrun", "action": "current", "ma": 900}, "a write", "off"),
    "calrun.current trial": Act({"type": "calrun", "action": "current", "ma": 900, "trial": True}, "a write", "off"),
    "calrun.record h5": Act({"type": "calrun", "action": "record", "step": "h5"}, "power enable", "off"),
    "calrun.record homing": Act({"type": "calrun", "action": "record", "step": "homing"}, "a write", "off", landing),
}


@pytest.mark.parametrize("name", ACTS)
def test_explore(name, tmp_path, monkeypatch):
    import time

    monkeypatch.setenv("SP2_STATE_DIR", str(tmp_path))
    t = time.perf_counter()
    act = ACTS[name]
    path = write_cal_file(tmp_path, monkeypatch)
    b = Bench(monkeypatch, calib.load(path), act.state)
    b.mp = monkeypatch
    act.ready(b)
    try:
        b.send(act.msg)
    finally:
        b.close()
    print("\n==", name, round(time.perf_counter() - t, 3), "s; acts", b.acts(), "sites", len(b.sites))
    print("   said", [m for m in b.said if m.get("type") not in ("frame",)][:6])
    print("   words", [w[0] + str(w[1].get("action", "")) for w in b.daemon.words])
    print("   result", b.live.vision.result, b.live.vision.check, b.live.recal.result)
    for s in b.sites:
        print("   ", " < ".join(f"{f}:{n}" for f, n in s[:4]))
