"""12-07: a G474 present with no motor power recovers by itself when the power comes, over the emulated G474 (host/emu/emulator.py's default start, dark; `--powered` is the other: every
drive gives no read until `fault <leg> mute off`). The session opens connected and waits (open_session unpowered_ok), the Powerup companion looks
again each PERIOD (host/served/realpowerup.py), and the look that finds every leg reading finishes the open: drivable with no reopen. Measured here:
the session object, its link and its twin are the same across the whole wait (no reopen, no reconnect, nothing built again), what the wait costs in
CPU and memory over many looks does not grow, and the power-on to drivable latency stays inside the pace's bound (PERIOD plus a look)."""

from __future__ import annotations

import gc
import os
import time
from typing import Any, cast

import psutil
import pytest

from host.served import sessionopen
from host.emu.process import EmuProcess
from host.served import realpowerup
from host.served.realpowerup import Powerup
from host.served.realsession import Session
from host.machine import motorsupply
from host.served.realtwin import Twin
from host.session import machsel
from tests.emufix import SCALE
from tests.realws import enable_at_rest
from tests.livestub import live_stub

LOOKS = 24  # looks the session waits through before the power comes (each: a status read; the G474 reports the returns, #412)
LATENCY_BOUND = 4.5  # link s from `power motor on` to a drivable session: the drives' power-up (bench 12-11: 3.1-3.2 s to their origins, hwc/motor/emu/world.py UP_*) + the Powerup's period + a margin (#511: was 2.0 when a mute off was the supply)


@pytest.fixture
def waiting_session(tmp_path, monkeypatch):
    monkeypatch.setenv("SP2_STATE_DIR", str(tmp_path / "state"))
    twin = Twin("golf")
    s = sessionopen.open_session(
        machsel.parse("emu"),
        scale=SCALE,
        emu={"plant": "crude", "seed": 3, "unpowered": True},
        prepare=False,
        twin=twin,
        unpowered_ok=True,
        ready_timeout=2.0,
        continuity=True,
        boot_truth=True,  # (as opened_session opens an emulator: its reads at the first full qok are the keeper's reference)
    )
    assert s.supply is not None
    s.supply.ask("off")  # (the wait is the subject: a machine never asked is fed by the hub itself)
    yield s, twin
    s.close()
    twin.close()


def _emulator(s: Session) -> EmuProcess:
    assert s.emulator is not None
    return s.emulator


def _power_on(s: Session) -> None:
    """The supply comes: the host's `power motor on` (the G474's switch closes, the drives power up each at its own time: #511, the bench's dark start)."""
    end = time.monotonic() + 60
    while True:  # (the G474 refuses an ON inside the off-dwell of its boot, FW_MPWR_DWELL_S: the operator's `power motor on` waits it out)
        try:
            with s.runner.lock:
                s.machine.motor_power(motorsupply.LEVEL["on"])
            return
        except ValueError as e:
            if "off-dwell" not in str(e) or time.monotonic() > end:
                raise
            time.sleep(0.2)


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


def _measure_the_wait(s: Session, twin: Twin, looks: list[float]) -> tuple[float, float, tuple[float, float, int]]:
    """LOOKS looks of the Powerup against the unpowered emulator: the session, its link and its twin stay the same and the link never drops.
    -> what the wait costs: the CPU share of the host and of the emulator, and the growth (MB of the host, MB of the emulator, objects)."""
    me, emu = psutil.Process(os.getpid()), psutil.Process(_emulator(s).proc.pid)
    built, link, session_id = twin.built, s.machine.link, id(s)
    assert _wait_for(lambda: len(looks) >= 6, 120)  # warm: the first looks fill the caches
    gc.collect()
    (cpu0, rss0), (ecpu0, ersss0), n0, o0, t0 = (
        _cost(me),
        _cost(emu),
        len(looks),
        len(gc.get_objects()),
        time.monotonic(),
    )
    assert _wait_for(lambda: len(looks) >= n0 + LOOKS, 120), "the looks did not come"
    wall = time.monotonic() - t0
    gc.collect()
    (cpu1, rss1), (ecpu1, ersss1), o1 = _cost(me), _cost(emu), len(gc.get_objects())
    assert (
        s.waiting is not None and id(s) == session_id and s.machine.link is link and twin.built is built
    )  # no reopen, no new twin
    assert (
        s.machine.stats["losses"] == 0 and s.machine.stats["reconnects"] == 0
    )  # the link never dropped across the unanswered looks
    growth = (rss1 - rss0) / 1e6, (ersss1 - ersss0) / 1e6, o1 - o0
    return (cpu1 - cpu0) / wall, (ecpu1 - ecpu0) / wall, growth


def _power_returns(s: Session, twin: Twin) -> float:
    """The motor power comes: the next look finishes the open (same session, link and twin), the G474's own boot ends in off, and
    the operator's Enable from there is as for any session. -> wall s from the power to the finished open."""
    built, link, session_id = twin.built, s.machine.link, id(s)
    on_at = time.monotonic()
    _power_on(s)
    assert _wait_for(lambda: s.waiting is None, 30), "the power came back and the session never finished its open"
    latency = time.monotonic() - on_at
    assert id(s) == session_id and s.machine.link is link and twin.built is built and s.machine.stats["reconnects"] == 0
    assert (
        s.keeper is not None and s.keeper.thread is not None
    )  # the open's remaining step is done: the keeper started with the reads
    assert s.wait("off", 30), (
        s.machine.status()
    )  # (the switch's own boot ends in off: no fault to settle, nothing to release, #511)
    assert s.machine.status().fault is None
    enable_at_rest(s)
    assert s.wait("on", 30), s.machine.status()
    return latency


def _wait_then_power(s: Session, twin: Twin) -> tuple[float, float, tuple[float, float, int], float]:
    """A session that waits for its motor power under a Powerup, then gets it. -> what the wait cost (_measure_the_wait) and the wall s from the
    power to the finished open."""
    assert (
        s.waiting is not None and s.waiting.legs == list(range(6)) and s.machine.lost is None
    )  # (connected: waiting, not absent, not lost)
    assert s.keeper is not None and s.keeper.thread is None  # (the keeper starts with the reads)
    assert s.machine.status().state in ("fault", "off", "booting")
    live = live_stub(snapshot=lambda: (s, None))
    looks: list[float] = []
    real_step = s.power_step
    s.power_step = lambda: looks.append(time.monotonic()) or real_step()  # (counts the looks)
    p = Powerup(cast(Any, live))
    p.start()
    try:
        return *_measure_the_wait(s, twin, looks), _power_returns(s, twin)
    finally:
        p.stop()


def test_the_power_makes_the_waiting_session_drivable_with_no_reopen(waiting_session):
    _wait_then_power(*waiting_session)


@pytest.mark.timing  # a CPU-share and latency claim: oscar's clock, alone (#411)
def test_waiting_costs_no_growth_and_the_power_makes_it_drivable_within_the_bound(waiting_session, capsys):
    host_cpu, emu_cpu, growth, latency = _wait_then_power(*waiting_session)
    with capsys.disabled():
        print(
            f"\nunpowered wait, {LOOKS} looks: host cpu {host_cpu * 100:.1f} %, emulator cpu {emu_cpu * 100:.1f} %; "
            f"rss growth host {growth[0]:+.1f} MB, emulator {growth[1]:+.1f} MB, objects {growth[2]:+d}\n"
            f"power on -> drivable: {latency:.2f} s wall ({latency * SCALE:.2f} s link)"
        )
    assert growth[2] < 2000 and growth[0] < 20 and growth[1] < 20
    assert host_cpu < 0.5  # (the thread asleep between looks: a fraction of one core, bounded)
    assert latency * SCALE + realpowerup.PERIOD < LATENCY_BOUND, (
        latency
    )  # (the G474's recovery is link time, the look's wait is the period)


def test_the_looks_stop_with_the_companion_and_the_session_is_not_reopened_by_them(waiting_session):
    s, _ = waiting_session
    live = live_stub(snapshot=lambda: (s, None))
    p = Powerup(cast(Any, live), period=0.02)
    p.start()
    time.sleep(0.3)
    p.stop()
    assert not p.is_alive() and s.waiting is not None and realpowerup.PERIOD > 0


def test_the_host_asks_no_drive_while_dark_and_reboots_none_when_the_supply_comes(waiting_session):
    """#412, #511: the G474 (the same C core the board runs) is dark until the host's `power motor on`. No power command at all goes out while no drive is
    answering (the old host rebooted six legs a look); once the supply is on, the G474 boots every leg by itself and the host reboots none."""
    s, _ = waiting_session
    sent: list[tuple[str, int | None]] = []

    real_power = s.machine.power

    def power(action, leg=None):
        sent.append((action, leg))
        return real_power(action, leg)

    s.machine.power = power
    assert (
        s.machine.status().back == () and s.waiting is not None and s.waiting.heartbeat
    )  # (the G474 has the heartbeat; no drive is back)
    live = live_stub(snapshot=lambda: (s, None))
    looks: list[float] = []
    real_step = s.power_step
    s.power_step = lambda: looks.append(time.monotonic()) or real_step()
    p = Powerup(cast(Any, live))
    p.start()
    try:
        assert (
            _wait_for(lambda: len(looks) >= 8, 60) and sent == []
        )  # (eight looks of an unpowered machine: nothing asked of any drive)
        _power_on(s)  # (the supply comes: each drive answers at its own time, the G474 reports each as it does)
        assert _wait_for(lambda: s.waiting is None, 60), (s.waiting, s.machine.status())
        assert not any(action == "reboot" for action, _ in sent), (
            sent
        )  # (the switch boots every leg in the G474 by itself: nothing for the host to reboot, #511)
        assert {action for action, _ in sent} <= {"reboot", "stop", "release"}
    finally:
        p.stop()
