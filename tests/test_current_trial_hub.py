"""The emulated machine through the server: a client killed while it drives on a trial current (host/calrun/calcurrent.py) leaves nothing
behind. The hub releases the drives, publishes the file's current again, and the G474 holds that configuration (#821)."""

import json
import socket

import pytest

from tests.realws import emu_server, enable_on, next_msg, run, until


@pytest.mark.usefixtures("patient_emulator")
def test_a_client_killed_mid_trial_leaves_the_drives_released_on_the_files_current():
    async def go():
        async with emu_server() as (c, hub, live):
            a = await c.ws_connect("/ws")
            you = (await next_msg(a, "hello", 120))["you"]
            machine = live.session.machine
            file_calib = live.session.calib
            await a.send_str(json.dumps({"type": "claim"}))
            await until(lambda: hub.lease.holder == you)
            if machine.status().state != "off":
                await a.send_str(json.dumps({"type": "power", "action": "release"}))
                await until(lambda: machine.status().state == "off", 30)
            await a.send_str(json.dumps({"type": "calrun", "action": "current", "ma": 800, "trial": True}))
            await until(lambda: live.current_trial is not None, 30)
            trial_crc = live.session.calib.config().crc
            assert trial_crc != file_calib.config().crc
            await until(lambda: machine.msg.cfg == trial_crc and machine.status().state == "off", 60)
            await enable_on(a, live, 60)

            sock = a.get_extra_info("socket")
            assert sock is not None
            sock.shutdown(socket.SHUT_RDWR)  # killed: the TCP goes with no close frame, no release, no end of the trial

            await until(lambda: live.current_trial is None, 60)
            assert live.session.calib.current_ma == file_calib.current_ma
            # (the status reads "fault: sending it again" until the G474 echoes the new CONFIG, so the state is waited for, not read here)
            await until(lambda: machine.msg.cfg == file_calib.config().crc and machine.status().state == "off", 60)

    run(go())
