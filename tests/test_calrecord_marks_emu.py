"""Recorders on the emulator (camera emu-marks, the emulator's marker rows): the camera stage's still and the platform leg-mapping probe
are pose-hold recordings through the hub; `calrun.record` collect reads each tape in the run-files child (host/calrun/calmarks.py), and the probe's analysis (ident/step_homing.py
analyse_legmap_probe) finds the emulator's wiring, which is the identity (machsel: the emulator's calibration is the identity wiring).
The emulator loads the simulator (Plant: the stale-assets gate, run after the stamp)."""

import numpy as np
import pytest

from kin.crank import CrankIK
from host.calrun import calmarks
from host.calrun.calroutine import holds
from host.served import runbundle
from host import client as hc
from host.cal import legmap_pose
from host.cal.calibrate import HOME
from ident.ctx import Ctx
from ident.step_homing import analyse_legmap_probe
from host.tapes.runlog import RunLog
from tests.realws import emu_server, run
from tests.test_real_client import client_url, enable_when_allowed, move_home, off_loop
from core.rig import rig_of

pytestmark = (
    pytest.mark.slow
)  # 1914 s in CI run 46650451303 (the file's one test): the push gate's -m 'not slow' leaves it out


def _tape(name):
    return runbundle.tape_file(name)


def test_the_camera_still_and_the_leg_probe_record_collect_and_identify_the_identity_wiring(tmp_path, monkeypatch):
    monkeypatch.setenv(
        "SP2_STATE_DIR", str(tmp_path)
    )  # the tapes and the runs dir are read at call time (core/paths.py)

    async def go():
        async with emu_server(booted=True, camera="emu-marks") as (c, hub, live):
            cl = await off_loop(hc.Client, client_url(c))
            try:
                await off_loop(cl.claim)
                await enable_when_allowed(cl)  # a booted emulator may still be coming to rest
                await move_home(cl, live)  # a routine starts from home
                await off_loop(
                    lambda: cl.record(
                        "camera_still",
                        "routine",
                        routine=cl.save_routine("camera", "waypoints", holds([[0.0] * 6], 3.0, 1.5)),
                    )
                )
                await off_loop(cl.wait_recorded, "camera_still", 180.0)
                still = calmarks.collect_holds(str(_tape("camera_still")), tmp_path / "camera_still_holds.npz")
                d = np.load(still)
                assert (
                    d["frames"][0] > 0 and np.isfinite(d["px"][0]).any()
                )  # the still was seen: its corners, in its dwell
                got = await off_loop(
                    cl.ask,
                    {"type": "calrun", "action": "record", "step": "camera", "part": "still", "collect": True},
                    90.0,
                )
                assert (
                    len(RunLog.load(got["file"]).frame_t) > 0
                )  # the whole Run, as ident/step_camera.py reads the still

                ik = CrankIK(rig_of())
                probe = legmap_pose.probe_pose(ik, HOME, legmap_pose.SIGMA_RAD)
                offsets = [[0.0] * 6, (np.asarray(probe, float) - HOME).tolist()]
                await off_loop(
                    lambda: cl.record(
                        "legmap_probe",
                        "routine",
                        routine=cl.save_routine("legmap", "waypoints", holds(offsets, 2.0, 1.5)),
                    )
                )
                await off_loop(cl.wait_recorded, "legmap_probe", 180.0)
                out = (
                    await off_loop(
                        cl.ask, {"type": "calrun", "action": "record", "step": "legmap", "collect": True}, 90.0
                    )
                )["file"]
                ctx = Ctx(dir=tmp_path, mode="real", cal=None)  # type: ignore[arg-type]  # cal=None: the test's input, no calibration file (Ctx types it CalFile)
                o = analyse_legmap_probe(ctx, out)
                assert o.values["leg_of_address"] == list(range(6)), o.values  # the emulator's wiring is the identity
                assert o.values["margin"] >= legmap_pose.MARGIN_MIN
            finally:
                await off_loop(cl.close)

    run(go(), 420)
