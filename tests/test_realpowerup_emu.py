"""12-07: a G474 present with no motor power recovers by itself when the power comes, over the emulated G474 (host/emu/emulator.py's default start, dark; `--powered` is the other: every
drive gives no read until `fault <leg> mute off`). The session opens connected and waits (Session.open unpowered_ok), the Powerup companion looks
again each PERIOD (host/served/realpowerup.py), and the look that finds every leg reading finishes the open: drivable with no reopen. Measured here:
the session object, its link and its twin are the same across the whole wait (no reopen, no reconnect, nothing built again), what the wait costs in
CPU and memory over many looks does not grow, and the power-on to drivable latency stays inside the pace's bound (PERIOD plus a look)."""

from __future__ import annotations

import gc
import os
import time
from types import SimpleNamespace
from typing import Any, cast

import numpy as np
import psutil
import pytest

from host.emu.process import EmuProcess
from host.served import realpowerup
from host.served.realpowerup import Powerup
from host.served.realsession import Session
from host.served.realtwin import Twin
from host.session import machsel
from tests.emufix import SCALE
from tests.realws import enable_at_rest

pytestmark = pytest.mark.timing  # (a CPU-share and latency claim: oscar's clock, alone: #411)
LOOKS = 24  # looks the session waits through before the power comes (each: a status read; the G474 reports the returns, #412)
LATENCY_BOUND = 2.0  # link s from the power to a drivable session (the brief: ~1-2 s; the emulator runs at SCALE of wall time, the Powerup's period is wall)


@pytest.fixture
def waiting_session(tmp_path, monkeypatch):
    monkeypatch.setenv("SP2_STATE_DIR", str(tmp_path / "state"))
    twin = Twin("golf")
    s = Session.open(
        machsel.parse("emu"),
        scale=SCALE,
        emu={"plant": "crude", "seed": 3, "unpowered": True},
        prepare=False,
        twin=twin,
        unpowered_ok=True,
        ready_timeout=2.0,
        continuity=True,
        boot_truth=True,  # (as Session.opened opens an emulator: its reads at the first full qok are the keeper's reference)
    )
    yield s, twin
    s.close()
    twin.close()


def _emulator(s: Session) -> EmuProcess:
    assert s.emulator is not None
    return s.emulator


def _power_on(s: Session) -> None:
    for leg in range(6):
        _emulator(s).command(f"fault {leg} mute off")  # (the supply comes: every drive answers again)


def _cost(p: psutil.Process) -> tuple[float, int]:
    t = p.cpu_times()
    return t.user + t.system, p.memory_info().rss


def _wait_for(cond, seconds: float) -> bool:
    end = time.monotonic() + seconds
    while time.monotonic() < end:
        if cond():
            return True
        time.sleep(0.01)
    return bool(cond())


def _measure_the_wait(s: Session, twin: Twin, looks: list[float], capsys) -> None:
    """LOOKS looks of the Powerup against the unpowered emulator: the session, its link and its twin stay the same, the link never drops, and the
    wait's CPU and memory do not grow (the numbers are noise, not a slope)."""
    me, emu = psutil.Process(os.getpid()), psutil.Process(_emulator(s).proc.pid)
    built, link, session_id = twin.built, s.machine.link, id(s)
    assert _wait_for(lambda: len(looks) >= 6, 120)  # warm: the first looks fill the caches
    gc.collect()
    (cpu0, rss0), (ecpu0, ersss0), n0, o0, t0 = _cost(me), _cost(emu), len(looks), len(gc.get_objects()), time.monotonic()
    assert _wait_for(lambda: len(looks) >= n0 + LOOKS, 120), "the looks did not come"
    wall = time.monotonic() - t0
    gc.collect()
    (cpu1, rss1), (ecpu1, ersss1), o1 = _cost(me), _cost(emu), len(gc.get_objects())
    assert s.waiting is not None and id(s) == session_id and s.machine.link is link and twin.built is built  # no reopen, no new twin
    assert s.machine.stats["losses"] == 0 and s.machine.stats["reconnects"] == 0  # the link never dropped across the unanswered looks
    host_cpu, emu_cpu = (cpu1 - cpu0) / wall, (ecpu1 - ecpu0) / wall
    growth = (rss1 - rss0) / 1e6, (ersss1 - ersss0) / 1e6, o1 - o0
    with capsys.disabled():
        print(
            f"\nunpowered wait: {LOOKS} looks in {wall:.1f} s ({wall / LOOKS:.2f} s per look); host cpu {host_cpu * 100:.1f} %, emulator cpu {emu_cpu * 100:.1f} %; "
            f"rss growth host {growth[0]:+.1f} MB, emulator {growth[1]:+.1f} MB, objects {growth[2]:+d}"
        )
    assert growth[2] < 2000 and growth[0] < 20 and growth[1] < 20
    assert host_cpu < 0.5  # (the thread asleep between looks: a fraction of one core, bounded)


def _power_returns(s: Session, twin: Twin, n_looks: int, capsys) -> None:
    """The motor power comes: the next look finishes the open (same session, link and twin), the fault the silent legs left is settled to stopped, and
    the operator's steps from there (Release, Enable) are as for any session."""
    built, link, session_id = twin.built, s.machine.link, id(s)
    on_at = time.monotonic()
    _power_on(s)
    assert _wait_for(lambda: s.waiting is None, 30), "the power came back and the session never finished its open"
    latency = time.monotonic() - on_at
    with capsys.disabled():
        print(f"power on -> drivable: {latency:.2f} s wall ({latency * SCALE:.2f} s link), after {n_looks} looks, same session, link and twin")
    assert latency * SCALE + realpowerup.PERIOD < LATENCY_BOUND, latency  # (the G474's recovery is link time, the look's wait is the period)
    assert id(s) == session_id and s.machine.link is link and twin.built is built and s.machine.stats["reconnects"] == 0
    assert s.keeper is not None and s.keeper.thread is not None  # the open's remaining step is done: the keeper started with the reads
    assert s.wait("stopped", 30), s.machine.status()  # (the fault the silent legs left is settled by the Stop the look sent: stopped, no fault)
    assert s.machine.status().fault is None
    s.drive_power("release")
    assert s.wait("off", 30), s.machine.status()
    enable_at_rest(s)
    assert s.wait("on", 30), s.machine.status()


def test_waiting_costs_no_growth_and_the_power_makes_it_drivable_within_the_bound(waiting_session, capsys):
    s, twin = waiting_session
    assert s.waiting is not None and s.waiting.legs == list(range(6)) and s.machine.lost is None  # (connected: waiting, not absent, not lost)
    assert s.keeper is not None and s.keeper.thread is None  # (the keeper starts with the reads)
    assert s.machine.status().state in ("fault", "off", "booting")
    live = SimpleNamespace(snapshot=lambda: (s, None))
    looks: list[float] = []
    real_step = s.power_step
    s.power_step = lambda: looks.append(time.monotonic()) or real_step()  # (counts the looks)
    p = Powerup(cast(Any, live))
    p.start()
    try:
        _measure_the_wait(s, twin, looks, capsys)
        _power_returns(s, twin, len(looks), capsys)
    finally:
        p.stop()


def test_the_looks_stop_with_the_companion_and_the_session_is_not_reopened_by_them(waiting_session):
    s, _ = waiting_session
    live = SimpleNamespace(snapshot=lambda: (s, None))
    p = Powerup(cast(Any, live), period=0.02)
    p.start()
    time.sleep(0.3)
    p.stop()
    assert not p.is_alive() and s.waiting is not None and realpowerup.PERIOD > 0


def test_the_emulated_g474_reports_a_returned_drive_and_the_host_recovers_it_without_probing(waiting_session):
    """#412: the G474 (the same C core the board runs) pings its silent legs and reports the drive that answers (Status.back); the host acts on the
    report. No power command at all goes out while no drive is back (the old host rebooted six legs a look), the one drive that comes back is the one
    reboot sent, and the others wait for theirs."""
    s, _ = waiting_session
    sent: list[tuple[str, int | None]] = []
    reported: list[tuple[int, ...] | None] = []  # (Status.back as each reboot went out: the report the host acted on)
    real_power = s.machine.power

    def power(action, leg=None):
        sent.append((action, leg))
        if action == "reboot":
            reported.append(s.machine.status().back)
        return real_power(action, leg)

    s.machine.power = power
    assert s.machine.status().back == () and s.waiting is not None and s.waiting.heartbeat  # (the G474 has the heartbeat; no drive is back)
    live = SimpleNamespace(snapshot=lambda: (s, None))
    looks: list[float] = []
    real_step = s.power_step
    s.power_step = lambda: looks.append(time.monotonic()) or real_step()
    p = Powerup(cast(Any, live))
    p.start()
    try:
        assert _wait_for(lambda: len(looks) >= 8, 60) and sent == []  # (eight looks of an unpowered machine: nothing asked of any drive)
        _emulator(s).command("fault 2 mute off")  # (leg 2's supply comes)
        assert _wait_for(lambda: bool(sent), 60), s.machine.status()  # (the G474 reports it within a ping period of link time, the host acts)
        assert sent == [("reboot", 2)] and reported == [(2,)] and s.waiting is not None  # (only the returned drive was asked; the others are still dark)
        assert _wait_for(lambda: np.isfinite(s.machine.status().q[2]), 60), s.machine.status()  # (leg 2 reads again)
        for leg in (0, 1, 3, 4, 5):
            _emulator(s).command(f"fault {leg} mute off")
        assert _wait_for(lambda: s.waiting is None, 60), (s.waiting, s.machine.status())
        assert sorted(leg for action, leg in sent if action == "reboot" and leg is not None) == [
            0,
            1,
            2,
            3,
            4,
            5,
        ]  # (each leg rebooted once, when it was reported)
        assert {action for action, _ in sent} <= {"reboot", "stop", "release"}
    finally:
        p.stop()
