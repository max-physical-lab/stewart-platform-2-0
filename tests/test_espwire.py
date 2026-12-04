"""host/emu/espwire.py: the emulated ESP's lines are the firmware's (checksummed, its answers' words), and its IMU reads the plate it rides on."""

from types import SimpleNamespace

import numpy as np
from scipy.spatial.transform import Rotation

from host.emu import espwire as E
from host.sense import imumount as IM


class App:
    def __init__(self):
        self.esp, self.down, self.up = False, bytearray(), []

    def set_esp(self, on):
        self.esp = on

    def aux_out(self):
        out, self.down[:] = bytes(self.down), b""
        return out

    def aux_rx(self, t, data):
        self.up.append(data)


def board(pose):
    p = SimpleNamespace(t=0.0, plant=SimpleNamespace(pose=lambda: np.asarray(pose, float)))
    return SimpleNamespace(app=App(), world=SimpleNamespace(p=p))


def said(b) -> list[str]:
    buf = bytearray(b"".join(b.app.up))
    b.app.up.clear()
    return E.lines(buf)


def test_a_line_is_checksummed_and_a_bad_one_dropped():
    buf = bytearray(E.nmea("imu 100") + b"$imu 5*00\r\n" + E.nmea("ping"))
    assert E.lines(buf) == ["imu 100", "ping"] and not buf


def test_the_wire_attaches_the_link_beats_and_answers():
    b = board(np.zeros(6))
    w = E.EspWire(b, axes=np.eye(3))
    b.app.down += E.nmea("G474,1") + E.nmea("imu cfg 1 1 3") + E.nmea("bogus")
    w.pump()
    assert b.app.esp and said(b) == ["ok imu accel=4g gyro=500dps dlpf=3", "? bogus", "ESP,0,0"]
    assert w.next_event() == 1 / E.HEARTBEAT_HZ  # (no stream: the next beat)


def test_a_sample_is_the_plates_gravity_in_the_sensors_axes():
    pose = [0, 0, 0, 6.0, -4.0, 10.0]
    b = board(pose)
    axes = IM.sensor_axes()
    w = E.EspWire(b, axes=axes)
    b.app.down += E.nmea("imu cfg 1 1 3") + E.nmea("imu 100")
    w.pump()
    got = [IM.parse(s, IM.Range(1, 1, 3)) for s in said(b)]
    f = next(x[0] for x in got if x is not None)
    R = Rotation.from_euler("ZYX", np.asarray(pose)[[5, 4, 3]], degrees=True)
    assert np.allclose(f, axes.T @ R.inv().apply([0, 0, 1]), atol=5 * E.NOISE_G)
    assert w.next_event() == 0.01  # (the next sample, 1/100 s on)
