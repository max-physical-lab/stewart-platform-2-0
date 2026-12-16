"""The plate's IMU as built (cad/imu.step, the user's 12-04 Shapr3D export) and its lines in physical units.

Where it is: twin/imu.py measures the CAD (cad/imu.step) in the build, which stores it in the rig JSON's `imu` section, read here by `plate_frame`.
The lever arm `r` is the module's centroid: the chip's place on the board is not in the CAD (±10 mm), which is what the dynamic fit
refines (host/cal/imudyn.py: the centripetal and tangential accelerations see the lever arm).

How it is turned. The MPU-6500 family's z is the chip's normal (here ± radial) and its x, y lie in the board (here up and tangential,
in some order and sign): eight right-handed frames (`candidates`). The CAD cannot say which (the chip's side and its turn on the module
are not modelled); the first still did (12-04: +1.04 g on x at rest: x up). `pick` chooses among them by what the IMU reads.

A line. `imu ax ay az gx gy gz t ts` (firmware/esp32c3-link/src/imu.cpp): counts at the ranges `imu cfg` set (accel ±2·2^a g, gyro
±250·2^g dps over the int16 range), the die's temperature (MPU-6500: count / 333.87 + 21 °C), and the ESP's clock in 10 µs units mod
100 s (host/machine/realesp.py Heard unwraps it)."""

from __future__ import annotations

from dataclasses import dataclass
from itertools import product

import numpy as np

from core.rig import rig_of
from twin import imu as IMU  # the mount's azimuth: from the rig alone (its STEP loader is never called here)

# The die's temperature, the one place for it: the MPU-6500's transfer (datasheet §4.17: counts per °C, °C at count 0). The bench's chip is a
# clone (WHO_AM_I 0x72) whose own transfer is not measured: its counts of 12-05..12-12 (63 records, 1792..3862) read 26..33 °C by this, indoor
# air plus self-heating, and 42..48 °C by the MPU-6050's (340, 36.53), which would take some 20 °C of self-heating (#481). Nothing compensates by it.
TEMP_LSB, TEMP_0 = 333.87, 21.0
G0 = 9.80665  # m/s² per g


@dataclass(frozen=True)
class Mount:
    r: np.ndarray  # (3,) mm: the module's centroid in the plate's frame (home: level, origin the rig's platform.center)
    radial: np.ndarray  # (3,) unit: the board's normal, outward, in the plate's frame
    up: np.ndarray  # (3,) unit: the plate's z
    note: str


def plate_frame(rig: dict | None = None) -> Mount:
    """The module's place and normal in the plate's frame, from the rig JSON's `imu` section (written by the build, twin/build.py). No process that
    asks loads the STEP: reading it brings in OpenCASCADE, which held a live hub for 23 s on the first `cal status` after a restart (#807)."""
    rig = rig_of() if rig is None else rig
    if "imu" not in rig:
        raise RuntimeError("the rig JSON has no imu section: run `npm run build`")
    s = rig["imu"]
    return Mount(np.asarray(s["r_mm"], float), np.asarray(s["radial"], float), np.array([0.0, 0.0, 1.0]), s["note"])


def lever(rig: dict | None = None) -> np.ndarray:
    """mm: the IMU's centroid in the plate's frame (plate_frame's r)."""
    return plate_frame(rig).r


FRAME = 0  # the bench's: x up, z radial out (12-04 c1204d and c1204e holds: 0.8-1.1° rms against the encoders, every other frame ≥ 9°)


def sensor_axes(rig: dict | None = None) -> np.ndarray:
    """The sensor's axes in the plate's frame (FRAME of `candidates`): from the rig alone (its direction needs no CAD, only the azimuth)."""
    rig = rig_of() if rig is None else rig
    a = IMU.azimuth(rig)
    return candidates(Mount(np.zeros(3), np.array([np.cos(a), np.sin(a), 0.0]), np.array([0.0, 0.0, 1.0]), "rig"))[
        FRAME
    ]


def candidates(m: Mount) -> list[np.ndarray]:
    """The eight right-handed sensor frames (3×3, the sensor's axes as columns in the plate's frame) with z = ±radial and x along ±up or
    ±tangential (y = z × x)."""
    tang = np.cross(m.up, m.radial)
    out = []
    for sz, (xv, sx) in product((1.0, -1.0), ((m.up, 1.0), (m.up, -1.0), (tang, 1.0), (tang, -1.0))):
        z, x = sz * m.radial, sx * xv
        out.append(np.column_stack([x, np.cross(z, x), z]))
    return out


def pick(frames: list[np.ndarray], up_plate: np.ndarray, f: np.ndarray) -> tuple[int, np.ndarray]:
    """Which frame explains the stills: `up_plate` (k, 3) the vertical in the plate's frame at each (the encoders' attitude), `f` (k, 3)
    the IMU's mean specific force there (any units: directions are compared). -> (index, each frame's rms angle, rad). Gravity alone
    cannot tell z's sign at a level plate (it reads nothing on z): the stills must tilt toward the IMU's side."""
    fu = np.asarray(f, float) / np.linalg.norm(f, axis=1, keepdims=True)
    err = np.array(
        [
            np.sqrt(
                np.mean(np.arccos(np.clip(np.einsum("ij,ij->i", (np.asarray(up_plate, float) @ A), fu), -1, 1)) ** 2)
            )
            for A in frames
        ]
    )
    return int(np.argmin(err)), err


@dataclass(frozen=True)
class Range:
    """`imu cfg <a> <g> <dlpf>`: the full scales (the sensor's reset: ±2 g, ±250 dps)."""

    accel: int = 0
    gyro: int = 0
    dlpf: int = 0

    @property
    def command(self) -> str:
        """The ESP line that sets these ranges (answered `ok imu accel=…`, parse_cfg)."""
        return f"imu cfg {self.accel} {self.gyro} {self.dlpf}"

    @property
    def g_per_count(self) -> float:
        return (2 << self.accel) / 32768.0

    @property
    def rad_per_count(self) -> float:
        return np.radians(250 << self.gyro) / 32768.0

    @property
    def gyro_bw_hz(self) -> float:
        """The gyro's filter bandwidth (register 0x1A DLPF_CFG: the MPU-6500 register map). The accelerometer's filter is set only when `imu cfg` gets
        a fourth word (firmware/esp32c3-link/src/imu.cpp: 0x1D; otherwise the reset, 460 Hz), so at a rate under ~1 kHz its noise above Nyquist folds in
        unless `imu avg` or that filter is used (12-12: the 50-100 Hz band falls 30 % with avg 5, 40-60 % with the filter at 41-92 Hz)."""
        return (250.0, 184.0, 92.0, 41.0, 20.0, 10.0, 5.0)[self.dlpf]


RESET = Range()  # the sensor's own full scales at power-up
# The ranges every recording and campaign runs the sensor at (#490): ±4 g (gravity and the rim's 0.6 g at 4 Hz, ±5°, with room), ±500 dps, gyro
# filter 41 Hz (under the 200 Hz stream's Nyquist)
RANGE = Range(1, 1, 3)


def parse(text: str, cfg: Range = RESET) -> tuple[np.ndarray, np.ndarray, float, float] | None:
    """An `imu` sample line -> (specific force (3,) g, rate (3,) rad/s, °C, the ESP's stamp s mod 100); None if it is no sample."""
    f = text.split()
    if len(f) != 9 or f[0] != "imu" or len(f[8]) != 7 or not f[8].isdigit():
        return None
    try:
        v = [int(x) for x in f[1:8]]
    except ValueError:
        return None
    return (
        np.array(v[0:3], float) * cfg.g_per_count,
        np.array(v[3:6], float) * cfg.rad_per_count,
        v[6] / TEMP_LSB + TEMP_0,
        int(f[8]) * 1e-5,
    )


def parse_cfg(text: str) -> Range | None:
    """`ok imu accel=2g gyro=250dps dlpf=3` (the answer to `imu cfg`) -> its Range; None if it is not one."""
    f = dict(kv.split("=", 1) for kv in text.split()[2:] if "=" in kv) if text.startswith("ok imu accel=") else {}
    try:
        return Range(
            int(f["accel"].rstrip("g")).bit_length() - 2,
            (int(f["gyro"].rstrip("dps")) // 250).bit_length() - 1,
            int(f["dlpf"]),
        )
    except (KeyError, ValueError):
        return None
