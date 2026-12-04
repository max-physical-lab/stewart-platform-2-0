"""The plate's IMU as built (cad/imu.step, the user's 12-04 Shapr3D export) and its lines in physical units.

Where it is. cad/imu.step holds three solids: the plate ("主體 193", Ø280 × 6 mm, centred on the STEP's z axis), the printed support,
and the "IMU module" (a 21.2 × 16.4 × 1.6 mm board standing on edge below the plate's rim, its face normal radial). The STEP's own
frame is the plate's turned about z: the user mounted it on the side of legs 4 and 5 (CAN ids 5 and 6, 12-04), so the STEP's azimuth
of the module is taken to the azimuth of those legs' plate joints (the rig), and its height to the plate frame through the plate's top
face (the camera model's acrylic slab, the rig's camera.acrylic: the plate frame's origin is 43 mm below it). The lever arm `r` is the
module's centroid: the chip's place on the board is not in the CAD (±10 mm), which is what the dynamic fit refines
(host/cal/imudyn.py: the centripetal and tangential accelerations see the lever arm).

How it is turned. The MPU-6500 family's z is the chip's normal (here ± radial) and its x, y lie in the board (here up and tangential,
in some order and sign): eight right-handed frames (`candidates`). The CAD cannot say which (the chip's side and its turn on the module
are not modelled); the first still did (12-04: +1.04 g on x at rest: x up). `pick` chooses among them by what the IMU reads.

A line. `imu ax ay az gx gy gz t ts` (firmware/esp32c3-link/src/imu.cpp): counts at the ranges `imu cfg` set (accel ±2·2^a g, gyro
±250·2^g dps over the int16 range), the die's temperature (MPU-6500: count / 333.87 + 21 °C), and the ESP's clock in 10 µs units mod
100 s (host/machine/realesp.py Heard unwraps it)."""

from __future__ import annotations

from dataclasses import dataclass
from functools import cache
from itertools import product
from pathlib import Path

import numpy as np

from core.rig import rig_of

STEP = Path(__file__).resolve().parents[2] / "cad" / "imu.step"
MODULE, PLATE = "IMU module", "主體"  # the STEP's body names (Shapr3D's)
LEGS = (4, 5)  # the legs the IMU sits beside (the user, 12-04)
TEMP_LSB, TEMP_0 = 333.87, 21.0  # MPU-6500 datasheet §4.17: counts per °C, °C at count 0
G0 = 9.80665  # m/s² per g


@dataclass(frozen=True)
class Mount:
    r: np.ndarray  # (3,) mm: the module's centroid in the plate's frame (home: level, origin the rig's platform.center)
    radial: np.ndarray  # (3,) unit: the board's normal, outward, in the plate's frame
    up: np.ndarray  # (3,) unit: the plate's z
    note: str


def plate_frame(step: Path = STEP, rig: dict | None = None) -> Mount:
    """The module's place and normal in the plate's frame (see the module's docstring)."""
    rig = rig_of() if rig is None else rig
    return _measure(str(step), _azimuth(rig), _plate_top(rig))


def _azimuth(rig: dict) -> float:
    """rad: the azimuth of legs LEGS's plate joints (their mean direction)."""
    u = np.array([rig["legs"][i]["upper"][:2] for i in LEGS], float)
    u /= np.linalg.norm(u, axis=1, keepdims=True)
    m = u.sum(axis=0)
    return float(np.arctan2(m[1], m[0]))


def _plate_top(rig: dict) -> float:
    """mm: the plate's top face above the plate frame's origin (hw/camera.py Camera.plate_top)."""
    return float(rig["camera"]["acrylic"]["slabs_home_z"][1][1] - rig["platform"]["center"][2])


@cache
def _measure(step: str, azimuth: float, top: float) -> Mount:
    from twin.step_parts import load_parts  # lazy: OCP

    parts = load_parts(Path(step))
    mod = [p for p in parts if p.body == MODULE]
    plate = [p for p in parts if p.body.startswith(PLATE)]
    if len(mod) != 1 or len(plate) != 1:
        raise ValueError(f"{step}: want one {MODULE!r} and one {PLATE!r}…, found {[p.body for p in parts]}")
    c = np.array(tuple(mod[0].solid.center()), float)
    pb = plate[0].solid.bounding_box()
    centre = np.array([(pb.min.X + pb.max.X) / 2, (pb.min.Y + pb.max.Y) / 2, pb.max.Z])
    d = c - centre  # the module from the plate's top centre, the STEP's axes
    turn = azimuth - float(np.arctan2(d[1], d[0]))
    cz, sz = np.cos(turn), np.sin(turn)
    Rz = np.array([[cz, -sz, 0.0], [sz, cz, 0.0], [0.0, 0.0, 1.0]])
    r = Rz @ d + np.array([0.0, 0.0, top])
    radial = np.array([np.cos(azimuth), np.sin(azimuth), 0.0])
    note = (
        f"{Path(step).name}: module {np.hypot(d[0], d[1]):.1f} mm out, {d[2]:+.1f} mm from the plate's top, "
        f"STEP azimuth {np.degrees(np.arctan2(d[1], d[0])):.1f}° taken to legs {LEGS}' {np.degrees(azimuth):.1f}°"
    )
    return Mount(r, radial, np.array([0.0, 0.0, 1.0]), note)


FRAME = 0  # the bench's: x up, z radial out (12-04 c1204d and c1204e holds: 0.8-1.1° rms against the encoders, every other frame ≥ 9°)


def sensor_axes(rig: dict | None = None) -> np.ndarray:
    """The sensor's axes in the plate's frame (FRAME of `candidates`): from the rig alone (its direction needs no CAD, only the azimuth)."""
    rig = rig_of() if rig is None else rig
    a = _azimuth(rig)
    return candidates(Mount(np.zeros(3), np.array([np.cos(a), np.sin(a), 0.0]), np.array([0.0, 0.0, 1.0]), "rig"))[FRAME]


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
    err = np.array([np.sqrt(np.mean(np.arccos(np.clip(np.einsum("ij,ij->i", (np.asarray(up_plate, float) @ A), fu), -1, 1)) ** 2)) for A in frames])
    return int(np.argmin(err)), err


@dataclass(frozen=True)
class Range:
    """`imu cfg <a> <g> <dlpf>`: the full scales (the sensor's reset: ±2 g, ±250 dps)."""

    accel: int = 0
    gyro: int = 0
    dlpf: int = 0

    @property
    def g_per_count(self) -> float:
        return (2 << self.accel) / 32768.0

    @property
    def rad_per_count(self) -> float:
        return np.radians(250 << self.gyro) / 32768.0

    @property
    def gyro_bw_hz(self) -> float:
        """The gyro's filter bandwidth (register 0x1A DLPF_CFG: the MPU-6500 register map). The accelerometer's filter is not set by
        firmware/esp32c3-link/src/imu.cpp (0x1D left at reset: 460 Hz), so at a rate under ~1 kHz its noise above Nyquist folds in."""
        return (250.0, 184.0, 92.0, 41.0, 20.0, 10.0, 5.0)[self.dlpf]


RESET = Range()  # the sensor's own full scales at power-up


def parse(text: str, cfg: Range = RESET) -> tuple[np.ndarray, np.ndarray, float, float] | None:
    """An `imu` sample line -> (specific force (3,) g, rate (3,) rad/s, °C, the ESP's stamp s mod 100); None if it is no sample."""
    f = text.split()
    if len(f) != 9 or f[0] != "imu" or len(f[8]) != 7 or not f[8].isdigit():
        return None
    try:
        v = [int(x) for x in f[1:8]]
    except ValueError:
        return None
    return (np.array(v[0:3], float) * cfg.g_per_count, np.array(v[3:6], float) * cfg.rad_per_count, v[6] / TEMP_LSB + TEMP_0, int(f[8]) * 1e-5)


def parse_cfg(text: str) -> Range | None:
    """`ok imu accel=2g gyro=250dps dlpf=3` (the answer to `imu cfg`) -> its Range; None if it is not one."""
    f = dict(kv.split("=", 1) for kv in text.split()[2:] if "=" in kv) if text.startswith("ok imu accel=") else {}
    try:
        return Range(int(f["accel"].rstrip("g")).bit_length() - 2, (int(f["gyro"].rstrip("dps")) // 250).bit_length() - 1, int(f["dlpf"]))
    except (KeyError, ValueError):
        return None
