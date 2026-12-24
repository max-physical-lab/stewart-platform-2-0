"""A waiting machine away from home needs camera evidence even when its IMU agrees."""

import asyncio

import numpy as np
import pytest

from host.served import realturn
from host.served.realreprobe import Waiting
from space.scene import home_pose
from tests.realws import emu_server, run
from tests.test_fault_matrix_emu import client, follow_next, settled, status

pytestmark = pytest.mark.slow


def test_legs_away_from_home_wait_for_camera_even_when_imu_agrees(monkeypatch):
    monkeypatch.setattr(
        realturn, "gated", lambda s: True
    )  # (as on the bench: a read-again leg waits for a witness; an emulator's does not)
    camera = {"q": None}
    monkeypatch.setattr(realturn, "camera_crank", lambda s: camera["q"])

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
            first_reads = None

            def all_read_again(_status) -> bool:
                nonlocal first_reads
                q = s.machine.status().q
                if len(s.turns.unconfirmed) == 6 and np.isfinite(q).all():
                    first_reads = q.copy()
                return first_reads is not None

            await settled(port, s.clock, 30.0, all_read_again)
            assert first_reads is not None, "all six legs must read without camera confirmation"
            await asyncio.sleep(1.0)
            assert s.waiting is not None and not s.turns.verified
            assert not any(e["kind"] == "turns_vouched" for e in s.log.events())
            # Stand-in for a fresh, agreeing camera pose; the emulator has no physical camera.
            camera["q"] = first_reads
            after = await settled(port, s.clock, 30.0, lambda _st: s.waiting is None)
            assert s.waiting is None, (after, s.turns.unconfirmed)
            # The reset left the supply off: the host switches it on after the off-dwell, which boots the G474 again. `off` alone may be before
            # that boot; `next` names Enable only with the supply on.
            ready = await settled(port, s.clock, 30.0, lambda st: st["power"] == "on" or "power enable" in st["next"])
            assert ready["power"] == "on" or "power enable" in ready["next"], ready
            if ready["power"] != "on":
                doc = await client(port, "power enable")
                assert doc["ok"], (doc, await status(port))

    run(go(), timeout=240)
