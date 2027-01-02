"""The moving-gyro alarm (rtcore machines/stewart/core/gyro.rs, #1617) on the emulated plate IMU (host/emu/espwire.py, #1670): a driven SIM hold, and a driven
move with a turn, longer than the alarm's window, do not trip it, and its residual stays well under the threshold. The daemon is sp2-daemon on the
emulated G474 (tests/test_trip_doubt_daemon_emu.py's harness), and it is the one that keeps the ESP's IMU stream on (imu_range.rs)."""

from __future__ import annotations

from pathlib import Path

import numpy as np
import pytest

from host.served import sessionopen
from host.base.rigdata import FK_STARTS
from host.machine import espaux
from host.sense import imumount as IM
from host.served.realsession import Session
from host.session import machsel
from kin.crank import forward_unique
from tests.emufix import SCALE, crude_session, powered
from tests.rtstub import sp2_daemon_binary

# The alarm trips at 1.875 deg over its 0.5 s window (rtcore machines/stewart/core/gyro.rs). A driven SIM plate may show a quarter of that at most: the count's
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
    s = sessionopen.open_session(
        machsel.parse("emu"), scale=SCALE, emu=powered({"booted": True, "seed": 3}), prepare=False
    )
    try:
        s.clock.sleep(3.0)
        s.drive_power("enable")  # (the alarm is armed only while driven)
        assert s.wait_driving()

        hold_worst, _ = _watch(s, HOLD_S)
        assert hold_worst < MAX_RESID_DEG, ("hold", hold_worst)

        client = s.machine.client
        assert client is not None
        q_now = np.asarray(s.machine.status().q, float) + s.calib.zero_error
        start = forward_unique(s.host.ik, q_now, FK_STARTS)
        q0 = np.asarray(s.machine.status().q, float)
        client.load_trajectory(1, MOVE_DT, _move_poses(start))
        client.rpc("start_trajectory", {"traj_id": 1})
        move_worst, moved = _watch(s, MOVE_S + 0.5, q0)
        assert moved > np.radians(0.1), ("the move did not move the cranks", moved)
        assert move_worst < MAX_RESID_DEG, ("move", move_worst)
    finally:
        s.close()


def test_the_daemon_keeps_the_stream_on_with_nobody_asking(tmp_path: Path, monkeypatch) -> None:
    """rtcore imu_range.rs: on at the connect, and on again within RETRY_S (2 s) of its silence: anyone's `imu 0` leaves the ESP as a power cut
    does whose `boot` line was lost."""
    monkeypatch.setenv("SP2_STATE_DIR", str(tmp_path / "state"))
    s = sessionopen.open_session(
        machsel.parse("emu"), scale=SCALE, emu=powered({"booted": True, "seed": 3}), prepare=False
    )
    try:
        s.clock.sleep(3.0)
        assert espaux.flowing(s.machine) and espaux.stream_ranges(s.machine) == IM.RANGE
        s.machine.esp("imu 0", 0.0)
        s.clock.sleep(1.0)
        assert not espaux.flowing(s.machine)
        s.clock.sleep(2.0)
        assert espaux.flowing(s.machine) and espaux.stream_ranges(s.machine) == IM.RANGE
    finally:
        s.close()


def test_with_no_esp_the_daemons_asks_write_no_row_in_the_hubs_log(tmp_path: Path, monkeypatch) -> None:
    monkeypatch.setenv("SP2_STATE_DIR", str(tmp_path / "state"))
    s = crude_session()
    try:
        s.clock.sleep(2.0)
        with pytest.raises(ValueError, match="no ESP link"):
            s.machine.esp("ping", 0.0)
        before = len(s.log.events())
        s.clock.sleep(5.0)  # (two asks or three, each refused by the G474)
        assert s.log.events()[before:] == []
    finally:
        s.close()
