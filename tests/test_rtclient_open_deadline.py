"""#1530: how long RtMachine.open waits for sp2-daemon's first telemetry, per machine kind (host/rtclient/machine.py open_telemetry_s). The
first frame leaves after TELEM_STRIDE ticks of link time; the real machine's link time is the wall, the emulator's its clock file's, held
while its world lags up to HOLD_MAX."""

from __future__ import annotations

import re
from pathlib import Path

import pytest

from host.base.clock import HOLD_MAX, Clock
from host.base.fwcfg import const
from host.rtclient.daemonmachine import TELEM_STRIDE, open_telemetry_s

RT_LOOP = Path(__file__).resolve().parents[1] / "rtcore" / "crates" / "sp2-daemon" / "src" / "rt_loop.rs"


def test_the_stride_is_the_daemons() -> None:
    m = re.search(r"const TELEM_STRIDE: u64 = (\d+);", RT_LOOP.read_text())
    assert m is not None and int(m.group(1)) == TELEM_STRIDE == 16


def test_the_real_machine_waits_its_stride_on_the_wall_and_the_boards_host_silence_budget() -> None:
    assert const("USB_QUIET") == 0.25
    assert open_telemetry_s(800.0, Clock()) == pytest.approx(16 / 800 + 0.25)
    assert open_telemetry_s(400.0, Clock()) == pytest.approx(16 / 400 + 0.25)


def test_the_emulator_waits_its_stride_at_the_clocks_scale_and_a_held_clock_up_to_hold_max(tmp_path: Path) -> None:
    slow = Clock(scale=0.25, path=str(tmp_path / "slow.clock"))
    fast = Clock(scale=4.0, path=str(tmp_path / "fast.clock"))
    assert open_telemetry_s(800.0, slow) == pytest.approx(16 / 800 / 0.25 + HOLD_MAX)
    assert open_telemetry_s(800.0, fast) == pytest.approx(16 / 800 / 4.0 + HOLD_MAX)
    assert HOLD_MAX == 8.0
