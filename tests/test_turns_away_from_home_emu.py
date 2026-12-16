"""#577: a waiting session whose plate rests far from home, with no camera pose, confirms its legs by itself from the last pose and the plate IMU
(realturn.vouch_at_rest), on the emulator's own firmware, plant and IMU. Before that witness the only ways out were a fresh camera pose and a
landing zero at home, which a plate away from home and undrivable could not give: a hub restart was the exit (REAL 2026-12-12)."""

import asyncio

import pytest

from host.served import realturn
from host.served.realreprobe import Waiting
from space.scene import home_pose
from tests.realws import emu_server, run
from tests.test_fault_matrix_emu import client, follow_next, settled, status

pytestmark = pytest.mark.slow


def test_legs_read_again_away_from_home_with_no_camera_are_confirmed_by_the_last_pose_and_the_plate_imu(monkeypatch):
    monkeypatch.setattr(
        realturn, "gated", lambda s: True
    )  # (as on the bench: a read-again leg waits for a witness; an emulator's does not)

    async def go() -> None:
        async with emu_server(scale=1.0) as (c, _hub, live):
            port, s = c.port, live.session
            assert port is not None and s.emulator is not None
            await follow_next(
                port, s.clock, await settled(port, s.clock, 60.0, lambda st: "power enable" in st["next"])
            )
            # a cold machine rests on its blocks: that is where the plate is, and it is not moved
            away = home_pose()[2] - (await status(port))["pose"][2]
            assert away > 20.0, f"the plate is only {away:.1f} mm under home: nothing tested"
            await asyncio.sleep(1.0)  # (the keeper writes the rest: the last pose is this one)
            s.emulator.command("reboot 2")  # the G474 loses its power with the plate there
            await settled(
                port, s.clock, 30.0, lambda st: st["power"] in ("off", "fault")
            )  # (the reboot reads as a fault)
            s.turns.gone.update(
                range(6)
            )  # what an open's looks record of a G474 that had lost power: every leg silent, then read
            s.waiting = Waiting(list(range(6)), "the G474 lost power", None, True)
            after = await settled(port, s.clock, 30.0, lambda _st: s.waiting is None)
            assert s.waiting is None, (after, s.turns.unconfirmed)
            assert any(e["kind"] == "turns_vouched" for e in s.log.events())
            doc = await client(port, "power enable")
            assert doc["ok"], (doc, await status(port))

    run(go(), timeout=240)
