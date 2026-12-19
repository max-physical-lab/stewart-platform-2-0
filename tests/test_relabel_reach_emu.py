"""#1516: one STATUS whose read of a leg the G474 relabelled a whole turn, with the drives on, reaches the relabel detector and stops the drives,
on either runner: the Python link's (host/link/turnjump.py) and sp2-daemon's (rtcore sp2-core safety/turnjump.rs). The relabel is the
emulator's `fault <leg> relabel <k>` (host/emu/emulator.py relabelled, tests/test_emu_relabel.py): the frame is changed on its way to the pty,
with no step in the drive's count, so the firmware's restart check never sees it and nothing races the detector (the `fault N turn k` race,
max-physical-lab/stewart-platform-2-0#1492). The keeper's doubt differs by design: the daemon's trip doubts every leg (#1282), the Python link
the leg that jumped; both doubt leg 0."""

from __future__ import annotations

from pathlib import Path

import pytest

from host.calrun import rezero
from host.served.realsession import Session
from host.session import machsel
from tests.calfixtures import verify_zeros
from tests.emufix import SCALE, powered
from tests.rtstub import sp2_daemon_binary
from tests.waiting import wait_until


@pytest.mark.parametrize("rtcore", ["0", "1"], ids=["python", "daemon"])
def test_one_relabelled_status_under_drive_reaches_the_detector_and_stops_the_drives(
    rtcore: str, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("SP2_RTCORE", rtcore)
    monkeypatch.setenv("SP2_STATE_DIR", str(tmp_path / "state"))
    monkeypatch.setenv("SP2_CALIBRATION", str(tmp_path / "cal.json"))
    if rtcore == "1":
        sp2_daemon_binary()
    s = Session.open(
        machsel.parse("emu"), scale=SCALE, emu=powered({"booted": True, "seed": 3}), prepare=False, continuity=True
    )
    try:
        keeper = s.keeper
        assert s.emulator is not None and keeper is not None
        s.clock.sleep(3.0)
        assert s.wait(("stopped", "off"), 60.0), s.machine.status()
        # the reference where the legs stand (the continuity gate's last pose)
        rezero.rezero(s, s.machine.status().q.copy(), range(6))
        verify_zeros(s)
        s.clock.sleep(0.3)
        s.drive_power("enable")
        assert s.wait_driving()
        before = s.machine.jumps
        s.emulator.command("fault 0 relabel 1")
        wait_until(lambda: s.machine.jumps > before, 10.0, "the relabel at the detector", clock=s.clock)
        assert s.wait("stopped", 10.0), (s.status().state, s.status().fault)
        wait_until(lambda: 0 in keeper.doubted, 10.0, "leg 0 doubted", clock=s.clock)
        # the board stopped, not faulted (its restart check would have faulted it: the leg loses its angle). The daemon's status names its
        # engine's trip (sp2-core safety/accel.rs); the Python runner's guard stops the board and its status says the board's, no fault.
        fault = s.status().fault
        if rtcore == "1":
            assert fault is not None and "whole turn under drive (leg 0 " in fault, fault
        else:
            assert fault is None, fault
    finally:
        s.close()
