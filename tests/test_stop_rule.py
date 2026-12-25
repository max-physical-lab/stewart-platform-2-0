"""The rule: a command admitted before a Stop never moves, energizes or writes after it, whichever moment the Stop comes at.

One row per command that acts (`ACTS`); every other command of the hub is in `NOT_ACTS`, with why it needs no row. Each row's command goes through the hub
(tests/stopbench.py) once with no Stop, which shows what it does and the moments it passes through, then once for each of those moments with a Stop just
before it: nothing it does may come after."""

from __future__ import annotations

import math
import shutil
from collections.abc import Callable
from dataclasses import dataclass
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import numpy as np
import pytest

from core import paths
from host.cal import calib
from host.cal.calstore import CalStore
from host.calrun import calmarks
from host.contract import verbs
from host.link.calmodel import TURN
from host.routines import compile as routine_compile
from host.routines import store
from host.rules import zeros
from host.served import realmodes
from host.served.realmodes import Plan, Request
from host.session import automodes, modectx
from host.session.modegate import Snapshot
from tests.calfixtures import GOOD, write_cal_file
from tests.helpers import stamp
from tests.stopbench import CRANKS, HOME, LAST, PAGE, STOPS, Bench

POSE = HOME.tolist()
CAL = GOOD | {"turns": [math.floor(q / TURN) for q in CRANKS]}  # (the turns its board holds)
OFF = tuple(GOOD["zero"])
STILL = {"x": 0.0, "y": 0.0, "z": 0.0, "roll": 0.0, "pitch": 0.0, "yaw": 0.0, "move": 1.0, "dwell": 1.0}


def nothing(b: Bench) -> None:
    pass


def supply_off(b: Bench) -> None:
    b.daemon.supply = False
    b.session.machine.motor_power(0)


class Ball(SimpleNamespace):
    """The balance mode, with a policy that only notes its target."""

    label = "balance"

    def pose(self, t: float, host: Any) -> np.ndarray:
        return HOME.copy()


def balance(b: Bench) -> None:
    p = Plan(Request("balance", 1.0, 0.25, None, "home"), "S1", 0.25)
    policy = SimpleNamespace(
        r=np.zeros(2), check_path=nothing, set_path=nothing, set_target=lambda xy: b.asked.append("the ball's target")
    )
    b.mp.setattr(realmodes.modegate, "snapshot", lambda live: Snapshot(kind="real", sig="sig"))
    b.mp.setattr(realmodes, "plan", lambda snap, msg: p)
    b.mp.setattr(modectx, "from_real", lambda live, scale, ctl=None: SimpleNamespace(level=np.zeros(6), base=HOME))
    b.mp.setattr(automodes, "build", lambda ctx, mode, way: Ball(policy=policy))
    b.mp.setattr(automodes, "rebase", lambda mode, t: None)
    b.mp.setattr(automodes, "limits", lambda mode: {})


def routine(b: Bench) -> None:
    c = routine_compile.compile_routine("waypoints", {"points": [STILL, STILL]})
    store.save(paths.routines_dir(), "still", c.routine, c.recipe, stamp())


def landing(b: Bench) -> None:
    b.mp.setattr(calmarks, "homing_doc", lambda q, px: {"frames": 1})
    b.session.runner.sensor = SimpleNamespace(unlinger=lambda: False)


def left_alone(b: Bench) -> None:
    b.live.lease.leave(PAGE)


def after(*msgs: dict, ready: Callable[[Bench], None] = nothing) -> Callable[[Bench], None]:
    def go(b: Bench) -> None:
        ready(b)
        for msg in msgs:
            b.first(msg)

    return go


@dataclass
class Act:
    """A command, what it does when no Stop comes, the state of the drives it is sent in, and what must be there first. `doubted`: the file doubts its
    zeros; `zero`: how far they are off (rad); `stops`: the Stops it is tried with (tests/stopbench.py STOPS); `may`: what it may still do; `again`: its
    power word may follow a Stop, which is then said again behind it."""

    msg: dict
    does: str
    drives: str = "on"
    ready: Callable[[Bench], None] = nothing
    doubted: bool = False
    zero: tuple[float, ...] = (0.0,) * 6
    stops: tuple[str, ...] = ("stop",)
    again: bool = False
    may: str = ""


EARLY = (("admitted",), ("stamped",), ("queued",))  # (the moments before it runs)
STARTS = ("stop", "stopScript")  # (a command that installs a mode)
DRIVES = (*STARTS, "stop, run late")  # (one that speaks to a mode that drives already)
BALANCE = {"type": "mode", "mode": "balance", "secs": 1.0}
SCRIPT = {"type": "script", "name": "routine", "routine": "still"}
STREAM = {"type": "stream", "target": POSE}
CURRENT = {"type": "calrun", "action": "current", "ma": 900}
ACTS = {
    "power.enable": Act({"type": "power", "action": "enable"}, "power enable", "off", after(STOPS["stop"])),
    "power.clear": Act({"type": "power", "action": "clear"}, "power clear", "fault"),
    "power.reboot": Act({"type": "power", "action": "reboot", "leg": 2}, "power reboot", "off"),
    "power.motor": Act(
        {"type": "power", "action": "motor", "state": "on"}, "power motor on", "off", supply_off, again=True
    ),
    "move": Act({"type": "move", "target": POSE}, "a path", ready=after(STOPS["stopScript"]), stops=STARTS),
    "park": Act({"type": "park"}, "a path", stops=STARTS),
    "park, out of a stream": Act({"type": "park"}, "a path", ready=after(STREAM), stops=STARTS),
    "mode": Act(BALANCE, "a pose", ready=balance, stops=STARTS),
    "target": Act({"type": "target", "x": 5, "y": 5}, "the ball's target", ready=after(BALANCE, ready=balance)),
    "stream": Act(STREAM, "a pose", stops=STARTS),
    "stream, the next target": Act(STREAM, "a stream target", ready=after(STREAM), stops=DRIVES),
    "park, by itself": Act({"type": "park", "after": 0}, "a path", ready=left_alone, stops=STARTS),
    "script": Act(SCRIPT, "a pose", ready=routine, stops=STARTS),
    "script.resume": Act(
        {"type": "script", "action": "resume"},
        "a pose",
        ready=after(SCRIPT, {"type": "script", "action": "pause"}, ready=routine),
        stops=DRIVES,
    ),
    "calrun.vision.check": Act({"type": "calrun", "action": "vision.check"}, "a write", "off", doubted=True),
    "calrun.vision.apply": Act({"type": "calrun", "action": "vision.apply"}, "a write", "off", after(STOPS["stop"])),
    "calrun.vision.follow": Act({"type": "calrun", "action": "vision.follow", "on": True}, "Follow"),
    "calrun.recalibrate": Act(
        {"type": "calrun", "action": "recalibrate"}, "power enable, a path, a write", "off", zero=OFF
    ),
    "calrun.restore": Act(
        {"type": "calrun", "action": "restore", "rev": 2, "expect_rev": 3}, "a write", "off", after(CURRENT)
    ),
    "calrun.current": Act(CURRENT, "a write", "off"),
    "calrun.current, a trial": Act(CURRENT | {"trial": True}, "a write", "off"),
    "calrun.record, h5": Act(  # (the repeat it has made is noted, a Stop or not)
        {"type": "calrun", "action": "record", "step": "h5"}, "power enable", "off", may="a write: runs"
    ),
    "calrun.record, homing": Act({"type": "calrun", "action": "record", "step": "homing"}, "a write", "off", landing),
}


# Every other command of the hub, by why no Stop can be passed by it.
NOT_ACTS = {
    "it only reads": "readiness.get sense job ladder.status ranges routines.get routines.list runs.list esp.lines fan.get light.get "
    "cal.status cal.history cal.diff cal.job cal.wiring cal.next cal.vision cal.vision.measure cal.vision.still cal.vision.live fw.log",
    "it says who has the machine": "claim claim.take hold hold.renew hold.release",
    "it ends work, or turns the drives off": "power.stop power.release stopScript script.pause calrun.job.stop camd.stop fw.settle",
    "it records, or keeps a file of its own": "rec.start rec.end rec.auto camd.record camd.profile calrun.lens.record routines.compile routines.save "
    "routines.delete runs.delete calrun.step.run calrun.fit calrun.adopt",
    "it turns no drive: a lamp, a fan, the IMU's board": "light.set fan.set esp.send esp.hold esp.release esp.flash",
    "it raises, or answers, an alarm": "power.inject calrun.zeros.inject calrun.zeros.clear calrun.dismiss calrun.tilt.watch",
    "the simulated world, not the machine": "sim.pause sim.timescale sim.preview sim.place sim.drop sim.throw sim.flick sim.push sim.remove sim.reset "
    "sim.kind sim.disturb sim.stream",
}


def test_every_command_of_the_hub_has_a_row_or_a_reason():
    """A new command goes red here until somebody has said which it is."""
    rows = [name.split(",")[0] for name in ACTS]
    others = [name for names in NOT_ACTS.values() for name in names.split()]
    assert sorted({*rows, *others}) == sorted(v.name for v in verbs.rows())
    assert len(others) == len({*others}) and not {*rows} & {*others}


@pytest.fixture
def machine(tmp_path, monkeypatch):
    """A fresh hub, calibration and state for each run of a command: `machine(act, ...)` -> the bench after it, with what it did in `did` and what it left
    in `done`. `whole`: what a run with no Stop left; `stop_at`, `how`: the Stop (tests/stopbench.py send)."""
    count, seeds = iter(range(1000)), {}

    def seed(act: Act) -> Path:
        """The state folder a run begins with, written once (a durable write is most of a run's time)."""
        key = (act.doubted, act.zero)
        if key not in seeds:
            seeds[key] = tmp_path / f"seed{len(seeds)}"
            seeds[key].mkdir()
            file = write_cal_file(seeds[key], monkeypatch, CAL | {"zero": list(act.zero)})
            z = (
                zeros.Zeros(zeros.DOUBTED, reason="a test's")
                if act.doubted
                else zeros.Zeros(zeros.TRUSTED, zeros.VISION, 2)
            )
            CalStore(file).update("host:zerocheck", "a test's", lambda d: d.update(zeros=z.to_doc()))
        return seeds[key]

    def run(act: Act, whole: dict | None = None, stop_at: tuple | None = None, how: str = "stop") -> Bench:
        at = tmp_path / str(next(count))
        shutil.copytree(seed(act), at)
        with monkeypatch.context() as mp:
            mp.setenv("SP2_STATE_DIR", str(at))
            mp.setenv("SP2_CALIBRATION", str(at / "calibration.json"))
            b = Bench(mp, calib.load(at / "calibration.json"), act.drives)
            try:
                act.ready(b)
                b.send(act.msg, stop_at, how)
                b.done, b.did = b.kept(), b.acts(whole, act.again and stop_at not in EARLY)
            finally:
                b.close()
        return b

    return run


@pytest.mark.parametrize("name", ACTS)
def test_nothing_a_command_does_comes_after_a_stop(name, machine):
    act = ACTS[name]
    alone = machine(act)
    for does in act.does.split(", "):
        assert any(did.startswith(does) for did in alone.did), f"with no Stop it does {does}: {alone.did}, {alone.said}"
    assert (LAST,) in alone.sites or act.stops != STARTS, "a start did not come by its last check"
    after_it = []
    for how in act.stops:
        for moment in alone.sites:
            b = machine(act, alone.done, moment, how)
            did = [d for d in b.did if d != act.may] if b.stopped else "the command did not come by here again"
            if did:
                after_it.append(f"{how}, just before {moment[:4]}: {did}")
    assert not after_it, "after a Stop\n" + "\n".join(after_it)
