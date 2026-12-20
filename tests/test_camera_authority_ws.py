"""Retired zero and trim commands are refused at the public WebSocket boundary."""

import json

import numpy as np
import pytest

from tests.realws import emu_server, next_msg, pumping, run


@pytest.mark.usefixtures("patient_emulator")
def test_old_raw_verbs_cannot_change_calibration():
    async def go():
        async with emu_server(booted=True) as (client, hub, _):
            pumping(client)
            ws = await client.ws_connect("/ws?role=agent")
            await next_msg(ws, "hello", 120)
            await ws.send_str(json.dumps({"type": "claim"}))
            session = hub.live.session
            before = session.calib
            running = None if session.host.cal is None else np.asarray(session.host.cal).copy()
            for action, source in (
                ("zero.apply", "manual"),
                ("zero.apply", "landing"),
                ("zero.apply", "vision"),
                ("zero.apply", "imu"),
                ("zero.apply", "slip"),
                ("trim", None),
            ):
                msg = {
                    "type": "calrun",
                    "action": action,
                    "source": source,
                    "legs": "all",
                    "truth_deg": [9.0] * 6,
                    "leg": 0,
                    "deg": 1.0,
                }
                await ws.send_str(json.dumps(msg))
                reply = await next_msg(ws, "refused", 30)
                assert reply["re"] == "calrun" and reply["action"] == action
                assert session.calib == before
                assert (session.host.cal is None) if running is None else np.array_equal(session.host.cal, running)
            await ws.close()

    run(go(), 240)
