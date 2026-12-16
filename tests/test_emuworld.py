"""The hand's ball actions on the emulated machine (host/emu/emuworld.py, host/emu/camwire.py): world.ball on the emulator's plant, the
wire its runner (a push ends on its schedule), each command answered (what it let go, or why not). End to end: the emulator with
its camera (lane n = 2) refuses a flick with no ball, previews a drop without letting it go, sets one down, and a flick moves it as the SIM's does (FLICK sideways)."""

import itertools
import math
import os
import threading
import time
from types import SimpleNamespace
from typing import Any, cast

import numpy as np
import pytest

from host.emu import emuworld
from host.world import world
from host.emu.camwire import TRUTH, CamWire
from host.emu.process import launch
from host.link.linkio import Clock
from tests.livestub import live_stub

SCALE = float(os.environ.get("SP2_EMU_SCALE", "0.25"))  # link s per wall s (as tests/test_emucam.py)


def _wire(t=0.0):
    w = CamWire.__new__(CamWire)  # (no camera: only the hand's schedule)
    w.plant, w.due, w._n = SimpleNamespace(t=t), [], itertools.count()
    w.sensor = cast(
        Any, SimpleNamespace(idle_until=lambda: (9.0, 9.0), update=lambda: [])
    )  # (a sensor that never exposes)
    return w


def test_a_push_ends_on_the_wires_schedule_and_the_world_stops_there():
    w = _wire(1.0)
    w.plant.placed, w.plant.ball, w.plant.push = True, SimpleNamespace(mass=0.046, k=0.4, radius=0.02), np.zeros(3)
    w.plant.hits, w.plant.table = (
        np.full(3, np.inf),
        0.0,
    )  # (the ball never reaches the table: host/world/world.py fell)
    assert world.ball(w.plant, w, np.random.default_rng(0), "push") is None
    assert np.linalg.norm(w.plant.push) > 0 and w.next_event() == pytest.approx(
        1.0 + world.PUSH_S
    )  # the world advances no further
    w.plant.t = 1.0 + world.PUSH_S - 1e-6
    w.pump()
    assert np.linalg.norm(w.plant.push) > 0
    w.plant.t = 1.0 + world.PUSH_S
    w.pump()
    assert not w.plant.push.any() and w.due == []


def test_a_drop_is_told_to_every_page_as_the_sims_and_a_refusal_is_the_handlers():
    out = []
    emu = SimpleNamespace(ball_kind="golf", ball=lambda act, **m: {"release": [0, 0, 0]} if act == "drop" else None)
    live = live_stub(session=SimpleNamespace(emulator=emu, clock=Clock()), _out=out.append, throws=0, throw=None)
    emuworld.ball(live, 3, {"type": "sim", "action": "place"})
    assert out == []
    emuworld.ball(live, 3, {"type": "sim", "action": "drop", "xy": [0, 0]})
    assert out[0]["type"] == "throw" and out[0]["throw"]["id"] == 1 and out[0]["throw"]["kind"] == "golf"
    live.session.emulator = None
    with pytest.raises(ValueError, match="no emulator"):
        emuworld.ball(live, 3, {"type": "sim", "action": "place"})


def test_a_page_stamped_ball_command_is_not_refused_for_its_ask():
    """The page stamps every command with its `ask` (web/control/proto/cmd.js); world.ball refuses a field it does not take, so the
    hand must not pass it on (red since 45ec53365: every Place/Drop/Throw/Flick/Push/Remove/Preview of Pitcher was refused `unknown ask`)."""
    from host.world.actions import BALL_KEYS, check_fields

    emu = SimpleNamespace(ball_kind="golf", ball=lambda act, **m: check_fields(act, m))
    live = live_stub(session=SimpleNamespace(emulator=emu, clock=Clock()), _out=lambda m: None, throws=0, throw=None)
    for act in BALL_KEYS:
        fn = emuworld.preview if act == "preview" else emuworld.ball
        fn(live, 3, {"type": "sim", "action": act, "ask": 7})


def test_a_preview_is_told_to_the_asking_page_only_and_throws_nothing():
    out, asked = [], []
    emu = SimpleNamespace(ball=lambda act, **m: asked.append((act, m)) or {"landing": None})
    live = live_stub(session=SimpleNamespace(emulator=emu), _out=out.append, throws=0, throw=None)
    emuworld.preview(live, 4, {"type": "sim", "action": "preview", "v": [0, 0, 1]})
    assert asked == [("preview", {"v": [0, 0, 1]})] and out == [
        {"type": "preview", "to": 4, "throw": {"landing": None}}
    ]
    assert live.throws == 0 and live.throw is None


def _after(rows: list, t: float, timeout: float = 60.0) -> tuple:
    """The first camera row exposed at or after plant time `t` (row[0]): plant seconds, not wall ones (a loaded machine's emulator runs
    behind its clock: after a wall sleep of 0.3/SCALE at load 29 the flicked ball had moved 47 mm, not the > 60 asked)."""
    end = time.monotonic() + timeout
    while not rows or rows[-1][0] < t:  # (t from _now: rows has one)
        assert time.monotonic() < end, f"no camera row at plant {t:.3f} s (last {rows[-1][0] if rows else None})"
        time.sleep(0.01)
    return next(x for x in rows if x[0] >= t)


def _now(rows: list, timeout: float = 60.0) -> float:
    """Plant s of the latest camera row, once there is one (the camera's first frame can come after a call returns)."""
    end = time.monotonic() + timeout
    while not rows:
        assert time.monotonic() < end, "no camera row yet"
        time.sleep(0.01)
    return rows[-1][0]


def test_the_emulators_hand_refuses_sets_down_and_flicks():
    r, w = os.pipe()
    emu = launch(booted=True, seed=3, timescale=SCALE, camera_fd=w, camera_truth=True)
    os.close(w)
    rows, stop = [], threading.Event()

    def drain():  # (the pipe blocks the emulator when full: read it all the time)
        buf = b""
        while not stop.is_set() and (b := os.read(r, 4096)):
            buf += b
            n = len(buf) // TRUTH.size
            rows.extend(TRUTH.unpack(buf[i * TRUTH.size : (i + 1) * TRUTH.size]) for i in range(n))
            buf = buf[n * TRUTH.size :]

    threading.Thread(target=drain, daemon=True).start()
    try:
        with pytest.raises(ValueError, match="no ball on the plate"):
            emu.ball("flick")
        pv = emu.ball(
            "preview", xy=[0, 0], height=50, v=[0, 0]
        )  # (a preview throws nothing: the flick below still has no ball)
        assert pv is not None and pv["landing"]["onPlate"], pv
        with pytest.raises(ValueError, match="no ball on the plate"):
            emu.ball("flick")
        assert isinstance(emu.ball("drop", xy=[0, 0], height=0, v=[0, 0]), dict)  # (set down: what it let go)
        at = _after(rows, _now(rows) + 0.5)[5:7]  # 0.5 plant s: at rest
        assert emu.ball("flick") is None
        t0 = _now(rows)
        moved = math.dist(_after(rows, t0 + 0.3)[5:7], at)
        assert moved > 0.5 * world.FLICK * 0.3, (
            at,
            rows[-1][5:7],
        )  # 400 mm/s sideways for 0.3 s: well over half of its 120 mm
    finally:
        stop.set()
        emu.close()
        os.close(r)


def test_a_hit_on_the_emulators_plate_is_tracked_as_the_sims_and_its_world_is_reported():
    """tests/test_host_disturb.py's hit, on the booted emulator (holding pose 0): the event is in its world report, its response
    is sampled against the pose the drives are told and closes survived and settled; an unknown event is refused, the emulator goes on."""
    emu = launch(booted=True, seed=5, timescale=SCALE)
    try:
        end = time.monotonic() + 60
        while emu.world is None and time.monotonic() < end:
            time.sleep(0.05)
        assert emu.world is not None and emu.world["ball"] is None and len(emu.world["load"]) == 6
        time.sleep(0.3 / SCALE)  # the baseline window (host/world/disturb.py WINDOW)
        eid = emu.disturb(
            {"type": "sim", "action": "disturb", "kind": "hit", "size": 0.08, "point": [90, -30], "dir": [0, 0, -1]}
        )
        assert eid == 1
        ev, end = None, time.monotonic() + 4 / SCALE
        while time.monotonic() < end:
            if (evs := emu.world["disturb"]["events"]) and (ev := evs[-1])["metrics"][
                "done"
            ]:  # (a report from before it has none)
                break
            time.sleep(0.1)
        assert ev is not None and ev["id"] == 1 and ev["kind"] == "hit", ev
        m = ev["metrics"]
        assert m["done"] and m["survived"] and m["peakMm"] > 0.005 and m["settle"] is not None and m["fault"] is None, m
        with pytest.raises(ValueError, match="no live stream event 9"):
            emu.disturb({"type": "sim", "action": "stream", "id": 9, "vec": [1, 0, 0]})
    finally:
        emu.close()
