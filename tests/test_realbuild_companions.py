"""host/served/realbuild.py `companions`: the hub's own companions (the vision calibration, the collision wall, the wait for the motor power, the unplug
watch) are the same whether its first session has a device behind it or not. 12-07, felix REAL: a platform hub that started absent never had them
(`absent` added none, `adopt` only the crank rig's), so after the device came back `cal.vision` said "this machine has no vision calibration" and the
zeros could not be verified. The parts live for the hub's lifetime on the platform rig (a session adopted later runs with them, a demote and an adopt
again leave them as they are); the crank rig's engine holds its session, so it is made again for each adopted one (realbuild.adopt_rig). Real
companions; the session is a stand-in, nothing is started."""

from __future__ import annotations

from types import SimpleNamespace
from typing import Any

import numpy as np
import pytest

from host.camera import visioncal
from host.contract import verbs
from host.base.linkvocab import Status
from host.rules.opening import Opening
from host.served import realbuild, relink as relink_mod
from host.served import reallive
from host.served.reallive import RealLive
from host.served.realtwin import Twin
from host.served.realpowerup import Powerup
from host.served.realwall import RealWall
from host.session import machsel
from host.session.basicmodes import Hold
from tests.livestub import resting_machine, session_stub

REAL = machsel.MachineSpec("real", "/dev/cu.usbmodem9", "D6B0C1")


@pytest.fixture(autouse=True)
def fakes(tmp_path, monkeypatch):
    monkeypatch.setenv("SP2_STATE_DIR", str(tmp_path / "state"))
    monkeypatch.setenv("SP2_CALIBRATION", str(tmp_path / "cal.json"))
    monkeypatch.setattr(
        RealLive, "hold", lambda self, why=None, label="idle": None
    )  # (the stand-in session has no runner)
    monkeypatch.setattr(relink_mod, "LOOK", 3600.0)  # (no try is made: the hub is never started)
    monkeypatch.setattr(
        reallive.certify, "planner", lambda signature: None
    )  # (the warm-up an adoption starts: no child here)


def _names(live) -> list[str]:
    return [type(c).__name__ for c in live.companions]


def _fake_session(**fields: Any) -> Any:
    return session_stub(close=lambda stop=True: None, ready=lambda: (SimpleNamespace(signature="sig"),), **fields)


def _absent_hub() -> RealLive:
    return realbuild.absent(
        REAL,
        Opening(),
        lambda m: None,
        None,
        machsel.NoDevice("no USB device with serial 'D6B0C1' is plugged in"),
        Twin("golf"),
    )


def _close(live: RealLive) -> None:
    live.end.stop_each(list(live.companions))
    assert live.twin is not None
    live.twin.close()  # (never built here)


def test_a_platform_hub_that_started_absent_has_its_parts_and_serves_cal_vision():
    live = _absent_hub()
    try:
        assert isinstance(live.vision, visioncal.VisionCal) and isinstance(live.wall, RealWall)
        names = _names(live)
        for want in (
            "VisionCal",
            "RealWall",
            "Powerup",
            "Unplug",
            "Relink",
            "_Judge",
            "TiltWatch",
        ):  # the tilt watch runs on REAL (#992, #1030)
            assert names.count(want) == 1, names
        assert (
            live.tilt is not None and live.tilt in live.companions
        )  # (a platform hub's watch is attached: not only its class exists)
        assert "SlipWatch" not in names  # (one IMU detector on the hub: the slip sentinel is gone)
        assert live.rig_kind == "platform" and live.rig_parts and all(c in live.companions for c in live.rig_parts)
        assert isinstance(
            visioncal.verb(live, {"action": "vision"}), dict
        )  # served: the refusal was "this machine has no vision calibration"
    finally:
        _close(live)


def test_a_platform_hub_doubts_its_zeros_on_three_looks_over_the_threshold_and_refuses_enable(monkeypatch):
    """#1033: the tilt watch runs on the hub it is attached to. A plate that disagrees with its encoders by 10° in three looks in a row doubts the zeros,
    Enable is refused and the frame says so. With the attach removed `live.tilt` is None and this fails."""
    import dataclasses

    from kin.crank import CrankIK

    from host.cal import imucal, zerogate
    from host.calrun import tiltwatch
    from host.machine import realesp
    from tests.built import fresh_rig

    r = fresh_rig()
    ik, cal = (
        CrankIK(r),
        dataclasses.replace(imucal.ideal(r), r_mm=np.zeros(3)),
    )  # (the lever arm is stored: the look needs it)
    q_enc = np.zeros(6)
    q_plate = q_enc.copy()
    q_plate[0] = np.radians(10.0)
    g = np.linalg.inv(cal.A) @ imucal.plate_vertical(ik, cal.up, q_plate)
    machine = resting_machine(status=lambda: Status(np.zeros(6), q_enc, state="stopped"), motor_supply=lambda: "off")
    live = _absent_hub()
    try:
        fake = _fake_session(  # (session_stub's surface; the plate, its IMU and the encoders are the fields the watch reads)
            mode="idle",
            machine=machine,
            calib=SimpleNamespace(zero_error=np.zeros(6)),
            host=SimpleNamespace(ik=ik, cad=ik, mode=Hold()),
        )
        hub: Any = live  # (the hub's type does not admit a stand-in session: it is set through Any)
        hub.session = fake
        monkeypatch.setattr(tiltwatch, "store", lambda s: SimpleNamespace(read=lambda: {}, history=lambda: []))
        monkeypatch.setattr(tiltwatch.imucal, "of", lambda doc: cal)
        monkeypatch.setattr(tiltwatch.imucal, "stale", lambda history: False)
        monkeypatch.setattr(
            tiltwatch, "samples", lambda m, between=None: (np.linspace(0.0, 1.0, 100), np.tile(g, (100, 1)))
        )
        monkeypatch.setattr(realesp, "streaming", lambda m: False)
        monkeypatch.setattr(realesp, "stream_gate", lambda m: None)
        monkeypatch.setattr(
            tiltwatch.zerocheck, "owe", lambda s, why: setattr(s.machine, "zeros_unverified", why)
        )  # (the file write is zerocheck's)
        tilt = live.tilt
        assert tilt is not None  # (the attach: without it the hub has no watch and this fails here)
        assert [tilt.sample() for _ in range(3)] == ["suspect", "suspect", "doubt"]
        assert "tilt watch" in str(zerogate.gate(live))  # Enable is refused on the zeros the watch doubted
        assert (
            tilt.snapshot()["status"] == "doubt"
        )  # (the frame's cal block carries this snapshot, and the page's alarm reads it)
    finally:
        _close(live)


def test_the_hubs_stage_cap_is_its_openings_and_the_readiness_reads_it():
    """#453: --stage-max (SP2_STAGE_MAX) is the hub's cap for its lifetime; a hub opened without one has none (modegate refuses every stage mode)."""
    from host.session import modegate

    for opening, want in ((Opening(stage_max="S2"), "S2"), (Opening(), None)):
        live = realbuild.absent(
            REAL,
            opening,
            lambda m: None,
            None,
            machsel.NoDevice("no USB device with serial 'D6B0C1' is plugged in"),
            Twin("golf"),
        )
        try:
            as_live: Any = live  # (the readiness protocol's view of it)
            assert live.stage_max == want and modegate.snapshot(as_live).stage_max == want
        finally:
            _close(live)


def test_an_adopted_session_runs_with_the_hubs_parts_and_a_demote_and_an_adopt_again_add_none():
    live = _absent_hub()
    try:
        before, vision, wall = sorted(_names(live)), live.vision, live.wall
        for _ in range(3):
            live.adopt(_fake_session(), REAL, None)
            assert (
                sorted(_names(live)) == before and live.vision is vision and live.wall is wall
            )  # (the Relink stays until a demote swaps it)
            assert isinstance(
                visioncal.verb(live, {"action": "vision"}), dict
            )  # a hub that started absent and adopted: cal.vision is served (#413)
            live.demote("the cable was pulled (test)")
            assert sorted(_names(live)) == before and live.vision is vision and live.wall is wall
        assert len([c for c in live.companions if isinstance(c, Powerup)]) == 1
    finally:
        _close(live)


def test_the_crank_rigs_parts_are_made_again_for_each_adopted_session_and_the_old_ones_stopped(monkeypatch):
    """The crank rig's Engine holds its session: an adoption makes a new set (started once the hub runs) and stops the one before it; a demote and an
    adopt again leave one set, never two."""
    monkeypatch.setenv("SP2_RIG", "crank-level")
    made: list[list] = []

    class Part:
        def __init__(self) -> None:
            self.started = self.stopped = 0

        def start(self) -> None:
            self.started += 1

        def stop(self) -> None:
            self.stopped += 1

    def attach(live, kind, runs):
        parts = [Part(), Part()]
        live.companions.extend(parts)
        made.append(parts)
        return parts

    monkeypatch.setattr(realbuild, "attach", attach)
    live = _absent_hub()
    try:
        assert made == [] and live.rig_kind == verbs.CRANK  # (an absent crank hub has no session for its engine)
        live.thread = SimpleNamespace(is_alive=lambda: True)  # type: ignore[assignment]  # (a hub that is running: the new parts are started)
        for n in range(3):
            live.adopt(_fake_session(), REAL, None)
            assert len(made) == n + 1 and [p.started for p in made[n]] == [1, 1]
            assert [p for p in live.companions if isinstance(p, Part)] == made[n]  # one set
            if n:
                assert [p.stopped for p in made[n - 1]] == [1, 1]
            live.demote("the cable was pulled (test)")
    finally:
        live.thread = SimpleNamespace(is_alive=lambda: False)  # type: ignore[assignment]  # (a stand-in: no thread was started)
        live.companions = [c for c in live.companions if not isinstance(c, Part)]
        _close(live)


def test_a_powerup_whose_look_outlives_the_stop_wait_says_it_did_not_stop():
    """realend.py stop_each: a companion's stop() that returns False is pending (the port claim stays); None counts as stopped. A look still
    inside the hub's session after the join used to return None, and the claim was let go under it."""
    import threading
    from types import SimpleNamespace
    from typing import Any, cast

    inside, release = threading.Event(), threading.Event()

    def snapshot():
        inside.set()
        release.wait(5.0)  # (a look that does not come back)
        return (SimpleNamespace(supply=None, waiting=None), None)

    p = Powerup(cast(Any, SimpleNamespace(snapshot=snapshot)), period=0.01)
    p.start()
    try:
        assert inside.wait(2.0)
        assert p.stop() is False and p.is_alive()
    finally:
        release.set()
        p.join(2.0)
    assert p.stop() is True
