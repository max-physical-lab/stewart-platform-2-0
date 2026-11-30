"""X32 homing on the emulator (camera emu-marks): the plate released to its blocks (drives off), the landing read for the homing tap's 3 s
(host/cal/calhoming.py), and homing.json written with the encoders' crank angles and the board's corners that ident/step_homing.py reads.
The emulator loads the simulator (Plant: the stale-assets gate; X2: after the stamp, by the x2-rerun runner removed in 3417ee79)."""

import json

import numpy as np

from host.cal import calhoming
from host import paths
from host.cal.calmarks import MIN_FRAMES
from tests.realws import emu_server, run
from tests.test_real_client import off_loop


def test_the_landing_state_is_written_as_homing_json(tmp_path, monkeypatch):
    monkeypatch.setattr(paths, "calibration_path", lambda: tmp_path / "calibration.json")

    async def go():
        async with emu_server(booted=True, camera="emu-marks") as (c, hub, live):
            # the drives off: the plate falls to its blocks, as after H5. Uncalibrated, the reads say it is tilted (the legs' zero errors): a
            # release by hand (force), asked again while the platform still settles from the stop at connect (the firmware's at_rest)
            assert await off_loop(lambda: live.session.release_retry(tries=40, wait=0.25, force=True))
            got = await off_loop(calhoming.homing, live, None, {})
            assert got["frames"] >= MIN_FRAMES
            doc = json.loads((tmp_path / "runs" / "homing.json").read_text())
            assert len(doc["q_read_rad"]) == 6 and np.asarray(doc["px"]).shape == (88, 2)
            assert np.isfinite(np.asarray(doc["px"], float)).any()  # the board's corners were seen at the landing
    run(go(), 240)
