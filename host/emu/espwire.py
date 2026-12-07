"""The emulated ESP32-C3 on the G474's USART3, with its plate IMU (firmware/esp32c3-link: main.cpp, imu.cpp): the sim's plate IMU feeds the
same host code as the bench's (host/machine/realesp.py, host/calrun/imuturn.py), through the firmware's own AUX tunnel (fw_aux.c, fw_app.c).

What it says, as the firmware does: `$ESP,<seq>,<up_ms>` at HEARTBEAT_HZ; an answer to each host line (`ping`, `imu`, `imu cfg a g d`,
`imu N`, `status`, else `? <line>`); and, at the asked rate, `imu ax ay az gx gy gz temp stamp` samples of the plate it rides on. A sample
is the plate's specific force at rest (gravity, in the sensor's axes: host/sense/imumount.py sensor_axes, the bench's frame) and its rate
(from the attitude's change since the last sample), with the MPU-6500's white noise; not modelled: the plate's linear acceleration, the
lever arm, the sensor's scale, bias and mounting error (the bench's are measured: host/cal/imudyn.py). The ESP's clock is the plant's."""

from __future__ import annotations

import math

import numpy as np
from scipy.spatial.transform import Rotation

from host.sense import imumount as IM

HEARTBEAT_HZ = 50  # the ESP's `$ESP` lines (main.cpp)
RATE_MAX = 1000  # imu.cpp RATE_MAX
NOISE_G, NOISE_RAD = 0.002, math.radians(0.02)  # per sample, 1 σ: the 12-04 holds' at-rest spread (0.014 °/s gyro, ~2 mg accel)
TEMP_C = 30.0
EZ = np.array([0.0, 0.0, 1.0])


def nmea(body: str) -> bytes:
    """`$<body>*HH\\r\\n` (firmware/common/nmea_line.h)."""
    x = 0
    for c in body.encode():
        x ^= c
    return f"${body}*{x:02X}\r\n".encode()


def lines(buf: bytearray) -> list[str]:
    """The checksummed bodies complete in `buf` (taken from it); a bad line is dropped, as nmea_rx does."""
    out = []
    while (end := buf.find(b"\n")) >= 0:
        raw = bytes(buf[: end + 1]).strip()
        del buf[: end + 1]
        if raw.startswith(b"$") and len(raw) >= 4 and raw[-3:-2] == b"*" and nmea(raw[1:-3].decode("ascii", "replace")).strip() == raw:
            out.append(raw[1:-3].decode())
    return out


class EspWire:
    """`board` (host/emu/board.py Board): its firmware's AUX bytes and the plant's plate. A wire of the emulator (next_event, pump)."""

    def __init__(self, board, seed: int = 0, axes: np.ndarray | None = None):
        self.board, self.rng = board, np.random.default_rng(seed + 0xE5)
        self.axes = IM.sensor_axes() if axes is None else axes
        self.cfg, self.rate, self.seq = IM.Range(), 0, 0
        self.rx = bytearray()
        self.next_beat = self.next_sample = 0.0
        self.last: tuple[float, Rotation] | None = None

    @property
    def t(self) -> float:
        return self.board.world.p.t

    def next_event(self) -> float:
        return min(self.next_beat, self.next_sample if self.rate else math.inf)

    def pump(self) -> None:
        app, t = self.board.app, self.t
        if not app.esp:  # (a rebooted firmware is a new AppC: the link is said again)
            app.set_esp(True)
        self.rx += app.aux_out()
        for body in lines(self.rx):
            if not body.startswith("G474,"):  # (the G474's own 1 Hz line: counted by the real ESP, not answered)
                self._say(app, t, self.answer(body))
        if t + 1e-12 >= self.next_beat:
            self._say(app, t, f"ESP,{self.seq},{int(t * 1000)}")
            self.seq += 1
            self.next_beat = t + 1 / HEARTBEAT_HZ
        if self.rate and t + 1e-12 >= self.next_sample:
            self._say(app, t, self.sample(t))
            self.next_sample = max(self.next_sample + 1 / self.rate, t)

    def _say(self, app, t: float, body: str) -> None:
        app.aux_rx(t, nmea(body))

    def answer(self, c: str) -> str:
        fixed = {
            "ping": lambda: f"pong {int(self.t * 1e6)}",
            "status": lambda: f"tx={self.seq} good=0 bad=0 g474=0",
            "imu": lambda: self.sample(self.t),
            "imu id": lambda: "imu id 0x70 mpu6500",
        }
        if c in fixed:
            return fixed[c]()
        w = c.split()
        if w[:1] == ["imu"] and all(x.isdigit() for x in w[2 if w[1:2] == ["cfg"] else 1 :]):
            return self._cfg(*(int(x) for x in w[2:])) if w[1:2] == ["cfg"] and len(w) == 5 else self._rate(int(w[1])) if len(w) == 2 else f"? {c[:40]}"
        return f"? {c[:40]}"

    def _cfg(self, a: int, g: int, f: int) -> str:
        if a > 3 or g > 3 or f > 6:
            return "? imu cfg <accel 0-3> <gyro 0-3> <dlpf 0-6>"
        self.cfg = IM.Range(a, g, f)
        return f"ok imu accel={2 << a}g gyro={250 << g}dps dlpf={f}"

    def _rate(self, hz: int) -> str:
        self.rate, self.next_sample, self.last = min(hz, RATE_MAX), self.t, None
        return f"ok imu rate={self.rate}"

    def sample(self, t: float) -> str:
        pose = self.board.world.p.plant.pose()  # mm, deg from pose 0 (plant/plant.py)
        R = Rotation.from_euler("ZYX", pose[[5, 4, 3]], degrees=True)
        f = self.axes.T @ (R.inv().apply(EZ)) + self.rng.normal(0, NOISE_G, 3)
        w = np.zeros(3)
        if self.last is not None and t > self.last[0]:
            w = self.axes.T @ ((self.last[1].inv() * R).as_rotvec() / (t - self.last[0]))  # (the body rate, plate axes -> the sensor's)
        self.last = (t, R)
        w = w + self.rng.normal(0, NOISE_RAD, 3)
        a = np.clip(np.rint(f / self.cfg.g_per_count), -32768, 32767).astype(int)
        g = np.clip(np.rint(w / self.cfg.rad_per_count), -32768, 32767).astype(int)
        temp = round((TEMP_C - IM.TEMP_0) * IM.TEMP_LSB)
        return f"imu {a[0]} {a[1]} {a[2]} {g[0]} {g[1]} {g[2]} {temp} {int(t * 1e5) % 10_000_000:07d}"
