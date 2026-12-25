"""`sense`: anyone reads the plate IMU at any time, while another client drives and with the drives off: the daemon keeps its stream on."""

import asyncio
import json
import time

from host.camera import camproxy
from host.client.api import Client
from tests.realws import emu_server, rested, run

TILT = [0.0, 0.0, 36.0, 5.0, -3.0, 0.0]  # x y z mm, roll pitch yaw deg


def test_sense_reads_the_tilt_while_another_client_drives_and_after_the_release(monkeypatch):
    monkeypatch.setattr(
        camproxy, "CAMD", "http://127.0.0.1:1"
    )  # (no camera: a camd on this machine is not the emulator's)

    def session(url: str) -> tuple:
        with Client(url, who="driver") as a, Client(url, who="watcher") as b:
            a.claim()
            assert a.wait_for(rested(), 60.0)
            a.power("enable")
            plan = a.move(TILT, 1.0, False, 30.0)
            a.finish_move(plan, TILT, 30.0, a.frame()["t"])
            time.sleep(1.5)  # (at rest: the accelerometer reads gravity)
            got = [b.ask({"type": "sense"}, 15.0) for _ in range(3)]
            assert b.frame()["driver"] != b.you  # (the reader took no lease)
            a.power("release", timeout=30.0)
            return got, b.ask({"type": "sense"}, 15.0)

    async def body() -> tuple:
        async with emu_server(booted=True, scale=1.0, camera="emu") as (c, _hub, _live):
            return await asyncio.to_thread(session, f"http://127.0.0.1:{c.port}")

    got, released = run(body(), timeout=300)
    for one in got:
        assert set(one["took_ms"]) == {"imu", "ball", "camera"} and one["took_ms"]["imu"] < 5000, one["took_ms"]
        imu = one["imu"]
        assert "why" not in imu, imu
        roll, pitch = imu["tilt_deg"]
        assert abs(roll - 5.0) < 0.5 and abs(pitch + 3.0) < 0.5, json.dumps(imu)
        assert abs(sum(v * v for v in imu["accel_g"]) ** 0.5 - 1.0) < 0.02
        assert imu["age_ms"] < 200 and one["camera"]["camera"] == "down"
        ball = one["ball"]  # (the emulator's camera: its frames come through the tick as camd's do)
        assert "why" not in ball and 0 <= ball["age_ms"] < 500, json.dumps(ball)
    assert "why" not in released["imu"]
