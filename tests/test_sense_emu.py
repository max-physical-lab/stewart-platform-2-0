"""`sense`: anyone reads the plate IMU at any time, while another client drives; the sample asked for is no stream (a recording that begins
just after must still start its own). A driven machine's stream runs already, held by the drive (host/served/driveimu.py): `sense` takes no
hold on it, and with the drives off it leaves none running."""

import asyncio
import json
import time

from host.camera import camproxy
from host.client.api import Client
from host.machine import espaux
from tests.realws import emu_server, rested, run

TILT = [0.0, 0.0, 36.0, 5.0, -3.0, 0.0]  # x y z mm, roll pitch yaw deg


def test_sense_reads_the_tilt_while_another_client_drives_and_starts_no_stream(monkeypatch):
    monkeypatch.setattr(
        camproxy, "CAMD", "http://127.0.0.1:1"
    )  # (no camera: a camd on this machine is not the emulator's)

    def session(url: str, machine) -> tuple:
        with Client(url, who="driver") as a, Client(url, who="watcher") as b:
            a.claim()
            assert a.wait_for(rested(), 60.0)
            a.power("enable")
            plan = a.move(TILT, 1.0, False, 30.0)
            a.finish_move(plan, TILT, 30.0, a.frame()["t"])
            time.sleep(1.5)  # (at rest: the accelerometer reads gravity)
            heard = espaux.heard(machine)
            assert heard is not None
            share = heard.share
            assert espaux.streaming(machine) is True and share.n == 1  # (the drive's hold)
            got = [b.ask({"type": "sense"}, 15.0) for _ in range(3)]
            assert b.frame()["driver"] != b.you and share.n == 1  # (the reader took no lease and no hold)
            a.power("release", timeout=30.0)
            assert b.wait_until(lambda: espaux.streaming(machine) is False, 30.0)  # (the drive's hold went with it)
            return got, b.ask({"type": "sense"}, 15.0), espaux.streaming(machine)

    async def body() -> tuple:
        async with emu_server(booted=True, scale=1.0, camera="emu") as (c, _hub, live):
            assert live.tilt is not None
            live.tilt.set(False)  # (the tilt watch takes the stream for a window of its own every few seconds)
            return await asyncio.to_thread(session, f"http://127.0.0.1:{c.port}", live.session.machine)

    got, released, streaming = run(body(), timeout=300)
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
    assert "why" not in released["imu"] and streaming is False
