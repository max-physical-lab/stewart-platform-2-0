"""The moving-gyro alarm (rtcore engine/gyro.rs, #1617) on the emulated plate IMU (host/emu/espwire.py, #1670): a driven SIM hold, and a driven
move with a turn, longer than the alarm's window, do not trip it, and its residual stays well under the threshold. The daemon is sp2-daemon on the
emulated G474 (tests/test_trip_doubt_daemon_emu.py's harness); the ESP's IMU stream is started as a recording starts it (host/served/recimu.py)."""

from __future__ import annotations

from pathlib import Path

import numpy as np

from host.base.rigdata import FK_STARTS
from host.machine import espaux
from host.sense import imumount as IM
from host.served import realhold
from host.served.reallive import WATCH_HZ
from host.served.realsession import ON_SETTLE_S, Session
from host.session import machsel
from kin.crank import forward_unique
from tests.emufix import SCALE, powered
from tests.livestub import real_live
from tests.rtstub import sp2_daemon_binary

# The alarm trips at 1.875 deg over its 0.5 s window (rtcore engine/gyro.rs). A driven SIM plate may show a quarter of that at most: the count's
# rounding and the noise are far below it, so anything above is the phantom rotation of a gyro that reads no bias.
MAX_RESID_DEG = 0.5
HOLD_S = 2.0  # a hold, longer than one window, before the move
MOVE_S = 4.0  # s: a move, longer than the window several times over
MOVE_DT = 1.0 / 200.0  # s: the poses' spacing


def _move_poses(start: np.ndarray) -> list[list[float]]:
    """Poses (mm, deg) of a move from `start`, the pose the encoders say the plate is at: z rises 5 mm and falls back, and the roll bumps
    3° and back. Both profiles have zero speed at the ends, so the first sample is no step in the commanded cranks (the accel guard's limit
    is 5000 deg/s²)."""
    t = np.arange(round(MOVE_S / MOVE_DT) + 1) * MOVE_DT
    bump = 1.0 - np.cos(2.0 * np.pi * t / MOVE_S)
    z, roll = 2.5 * bump, 1.5 * bump
    return [list(start + np.array([0.0, 0.0, zi, ri, 0.0, 0.0])) for zi, ri in zip(z, roll, strict=True)]


def _enable_with_stream(s: Session) -> None:
    """The ESP's ranges confirmed and its stream on, then the drives enabled: the alarm is armed only while driven."""
    confirmed = s.machine.esp(IM.RANGE.command, 0.5)["lines"]
    assert any(ln["text"] == "ok imu accel=4g gyro=500dps dlpf=3" for ln in confirmed), confirmed
    assert s.machine.esp("imu 200", 0.5)["lines"], "the ESP did not answer the stream"
    s.drive_power("enable")
    assert s.wait_driving()


def _watch(s: Session, secs: float, q0: np.ndarray | None = None) -> tuple[float, float]:
    """Over `secs` of clock time: the largest residual the alarm showed, and (with `q0`) the largest crank change from it (rad). No trip is
    allowed, and the alarm must be watching at the end."""
    worst, moved = 0.0, 0.0
    end = s.clock.now() + secs
    while s.clock.now() < end:
        st = s.machine.stats
        assert st["trips"] == 0, (st, s.runner.tripped)
        if st["gyro_resid_deg"] is not None:
            worst = max(worst, st["gyro_resid_deg"])
        if q0 is not None:
            moved = max(moved, float(np.abs(np.asarray(s.machine.status().q, float) - q0).max()))
        s.clock.sleep(0.05)
    assert s.machine.stats["gyro_state"] == "watching", s.machine.stats
    return worst, moved


def test_a_driven_hold_and_a_driven_move_with_a_turn_do_not_trip_the_gyro_alarm(tmp_path: Path, monkeypatch) -> None:
    monkeypatch.setenv("SP2_STATE_DIR", str(tmp_path / "state"))
    monkeypatch.setenv("SP2_CALIBRATION", str(tmp_path / "cal.json"))
    sp2_daemon_binary()
    s = Session.open(machsel.parse("emu"), scale=SCALE, emu=powered({"booted": True, "seed": 3}), prepare=False)
    try:
        s.clock.sleep(3.0)
        _enable_with_stream(s)

        hold_worst, _ = _watch(s, HOLD_S)
        assert hold_worst < MAX_RESID_DEG, ("hold", hold_worst)

        client = s.machine.client
        assert client is not None
        q_now = np.asarray(s.machine.status().q, float) + s.calib.zero_error
        start = forward_unique(s.host.ik, q_now, FK_STARTS)
        q0 = np.asarray(s.machine.status().q, float)
        client.load_trajectory(1, MOVE_DT, _move_poses(start))
        client.rpc("start_trajectory")
        move_worst, moved = _watch(s, MOVE_S + 0.5, q0)
        assert moved > np.radians(0.1), ("the move did not move the cranks", moved)
        assert move_worst < MAX_RESID_DEG, ("move", move_worst)
    finally:
        s.close()


def test_an_enable_with_no_recording_starts_the_stream_so_the_alarm_watches_within_a_second(
    tmp_path: Path, monkeypatch
) -> None:
    """#1673: the Enable holds the ESP's stream (host/served/driveimu.py), so the alarm watches with no recording running, within a second of the
    Enable; the Release gives the stream up again (nothing else holds it)."""
    monkeypatch.setenv("SP2_STATE_DIR", str(tmp_path / "state"))
    monkeypatch.setenv("SP2_CALIBRATION", str(tmp_path / "cal.json"))
    sp2_daemon_binary()
    s = Session.open(machsel.parse("emu"), scale=SCALE, emu=powered({"booted": True, "seed": 3}), prepare=False)
    try:
        s.clock.sleep(3.0)
        assert espaux.stream_state(s.machine) == espaux.OFF, "a stream is running before any Enable"
        t0 = s.clock.now()
        s.drive_power("enable")
        assert s.wait_driving()
        while s.machine.stats["gyro_state"] != "watching" and s.clock.now() - t0 < 2.0:
            s.clock.sleep(0.02)
        elapsed = s.clock.now() - t0
        assert s.machine.stats["gyro_state"] == "watching" and elapsed <= 1.0, (elapsed, s.machine.stats)
        assert espaux.stream_state(s.machine) == espaux.FLOWING
        s.drive_power("release")
        end = s.clock.now() + 2.0
        while espaux.stream_state(s.machine) != espaux.OFF and s.clock.now() < end:
            s.clock.sleep(0.02)
        assert espaux.stream_state(s.machine) == espaux.OFF, "the stream is still held after the Release"
    finally:
        s.close()


def test_a_fault_after_an_enable_with_no_recording_drops_the_drive_hold_and_the_stream(
    tmp_path: Path, monkeypatch
) -> None:
    """#1673: the Enable's hold ends when the machine faults with no Release and no Stop. On the served path nothing clears the Enable's
    `enable_until`, so the watchdog's pass (realhold.watch) judges the host's word against the clock: the hold drops on the first pass after
    the host stops saying `on`, and the stream goes off with it, since no recording holds it. The fault is the daemon's own jump guard, as in
    tests/test_trip_doubt_daemon_emu.py."""
    monkeypatch.setenv("SP2_STATE_DIR", str(tmp_path / "state"))
    monkeypatch.setenv("SP2_CALIBRATION", str(tmp_path / "cal.json"))
    sp2_daemon_binary()
    s = Session.open(machsel.parse("emu"), scale=SCALE, emu=powered({"booted": True, "seed": 3}), prepare=False)
    try:
        s.clock.sleep(3.0)
        s.drive_power("enable")
        assert s.wait_driving()
        live = real_live(s, lambda msg: None)
        end = s.clock.now() + 2.0
        while espaux.stream_state(s.machine) != espaux.FLOWING and s.clock.now() < end:
            s.clock.sleep(0.02)
        assert espaux.stream_state(s.machine) == espaux.FLOWING, "the Enable did not start the stream"

        client = s.machine.client
        assert client is not None
        client.load_trajectory(1, 1.0 / 400.0, [[0.0, 0.0, 10.0, 0.0, 0.0, 0.0]] * 20)
        client.rpc("start_trajectory")
        down_at: float | None = None
        end = s.clock.now() + ON_SETTLE_S + 10.0
        while espaux.stream_state(s.machine) != espaux.OFF and s.clock.now() < end:
            realhold.watch(live)
            if down_at is None and s.host.power not in ("on", "enabling"):
                down_at = s.clock.now()
            s.clock.sleep(1 / WATCH_HZ)
        assert down_at is not None, ("the machine never left on", s.host.power, s.machine.stats)
        assert espaux.stream_state(s.machine) == espaux.OFF, ("the fault kept the hold", s.host.power)
        late = s.clock.now() - down_at
        assert late <= ON_SETTLE_S + 1 / WATCH_HZ, ("the hold outlived the fault", late)
    finally:
        s.close()
