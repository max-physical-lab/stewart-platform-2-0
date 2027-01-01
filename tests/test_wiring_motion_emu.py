"""The wiring check's motion tier (ident/wiring_motion.py) on the emulator, through the hub: the identity wiring passes every leg; two drive
IDs exchanged (--addr) fail exactly their two legs, named by ID. The calibration file is written here (identity, rev 1) and must keep its rev."""

import json

import pytest

from host.served import sessionopen
from core import paths
from host.session import machsel
from ident import wiring_motion as WM
from tests.emufix import SCALE, powered
from tests.realws import emu_server, enable_on, home_on, next_msg, run, until
from tests.test_real_client import client_url, off_loop

pytestmark = (
    pytest.mark.slow
)  # two emulator starts, each a full probe recording: the push gate's -m 'not slow' leaves it out


def _identity_calibration(path):
    s = sessionopen.open_session(machsel.parse("emu"), scale=SCALE, emu=powered({"booted": True, "seed": 3}))
    try:
        calib = s.calib
    finally:
        s.close()
    path.write_text(json.dumps({**calib.to_json(), "rev": 1}))


def _motion(out, addr=None):
    async def go():
        async with emu_server(booted=True, camera="emu-marks", addr=addr) as (c, hub, live):
            ws = await c.ws_connect(
                "/ws"
            )  # (a booted machine rests at pose 0; the probe starts from home and refuses anywhere else: #575)
            me = (await next_msg(ws, "hello"))["you"]
            await ws.send_str(json.dumps({"type": "claim"}))
            await until(lambda: hub.lease.holder == me)
            await enable_on(ws, live, 30)
            await home_on(ws, live)
            await ws.send_str(
                json.dumps({"type": "power", "action": "stop"})
            )  # (the probe enables the machine itself: stopped at home)
            await until(lambda: live.session.status().state == "stopped", 30)
            await ws.close()  # (the lease is the probe's now)
            return await off_loop(WM.run, client_url(c), out, 60.0)

    return run(go(), 600)


def test_the_identity_wiring_passes_and_a_swap_of_two_ids_fails_their_legs(tmp_path, monkeypatch):
    monkeypatch.setenv("SP2_STATE_DIR", str(tmp_path))  # the tapes are read at call time (core/paths.py)
    path = tmp_path / "calibration.json"
    _identity_calibration(path)
    monkeypatch.setattr(paths, "calibration_path", lambda: path)
    rev_before = json.loads(path.read_text())["rev"]

    lines, code = _motion(tmp_path / "identity")
    print("identity:", [(x["name"], x["ok"], x["value"]) for x in lines])
    assert code == WM.PASS, [(x["name"], x["value"]) for x in lines if not x["ok"]]
    assert sum(x["name"].startswith("leg ") for x in lines) == 6

    lines, code = _motion(tmp_path / "swap", addr=[1, 2, 3, 5, 4, 6])
    bad = {x["name"]: x["value"] for x in lines if not x["ok"]}
    print("swap 4,5:", [(x["name"], x["ok"], x["value"]) for x in lines])
    assert code == WM.FAIL, sorted(bad)
    assert set(bad) == {"leg 3 (ID 4)", "leg 4 (ID 5)"}, sorted(bad)

    assert json.loads(path.read_text())["rev"] == rev_before  # the motion tier writes no calibration rev
