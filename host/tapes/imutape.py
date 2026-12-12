"""The plate IMU's samples in a tape: its `aux` events (host/served/realrecord.py `_aux`, written by host/tapes/tapeout.py), read by one path for
the simulated and the real machine alike (#423).

The emulated ESP (host/emu/espwire.py) sends its lines through the same firmware tunnel as the real one, so a SIM tape and a REAL tape hold
the same text: `imu ax ay az gx gy gz t ts` lines and `ok imu accel=… gyro=… dlpf=…` range answers. Each sample is parsed by
host/sense/imumount.py `parse` at the ranges in force: the tape's `meta.imu_cfg` (the last range answer before the recording: none, the
sensor's reset ranges), then each later range answer in the tape's order. A line that does not parse is not a sample.

What a tape does not hold: the calibration. The samples are the raw sensor's (its counts at the ranges, in sensor axes); host/cal/imucal.py
says what corrects them, and the simulated machine's are the ideal ones (unit gain, no bias, no delay)."""

from __future__ import annotations

from dataclasses import dataclass

import numpy as np

from host.sense import imumount as IM
from host.tapes import tape as _tape


@dataclass(frozen=True)
class Imu:
    t: np.ndarray  # (n,) link s: the line's arrival (the aux event's t)
    seq: np.ndarray  # (n,) int: the G474's AUX count of the line
    f: np.ndarray  # (n, 3) g: the specific force in the sensor's axes, at the ranges in force
    w: np.ndarray  # (n, 3) rad/s: the body rate in the sensor's axes
    temp: np.ndarray  # (n,) °C: the die's temperature
    stamp: np.ndarray  # (n,) s: the ESP's clock, mod 100 (IM.parse)
    simulated: bool  # the tape's machine is the simulated one (its samples are the twin's)
    assumed: bool = False  # a REAL tape that holds no range answer and was given none: its samples are decoded at the reset ranges, a guess (#490)

    def __len__(self) -> int:
        return len(self.t)


def read(path, cfg: IM.Range | None = None) -> Imu:
    """The IMU samples of the tape at `path` (host/tapes/tape.py read)."""
    return of(_tape.read(str(path)), cfg)


def of(rec: _tape.TapeFile, cfg: IM.Range | None = None) -> Imu:
    """The IMU samples of a read tape: its aux events in order, the ranges as above. `cfg`: the ranges the recording began in when the tape
    does not say (its answer preceded the recording: the 12-07 and 12-11 sweep tapes, #490); the tape's own answer wins. A REAL tape with neither
    is decoded at the reset ranges and marked `assumed`: the scale is a guess (half, when the sensor ran at 4 g / 500 dps)."""
    machine = str(rec.header.get("machine", ""))
    simulated = machine.split(":")[0] == "emu"
    known = IM.parse_cfg(str(_tape.run_meta(rec.header).get("imu_cfg") or "")) or cfg
    assumed = known is None and not simulated  # (the emulated ESP starts at the reset ranges: its default is its truth)
    cfg = known or IM.RESET
    rows = []
    for e in rec.events:
        if e.get("type") != "aux":
            continue
        text = e["text"]
        if (new := IM.parse_cfg(text)) is not None:  # a range answer: the ranges of the lines after it
            cfg = new
            continue
        s = IM.parse(text, cfg)
        if s is not None:
            rows.append((e["t"], e["seq"], *s))
    t = np.array([r[0] for r in rows], float)
    seq = np.array([r[1] for r in rows], int)
    f = np.array([r[2] for r in rows], float).reshape(-1, 3)
    w = np.array([r[3] for r in rows], float).reshape(-1, 3)
    temp = np.array([r[4] for r in rows], float)
    stamp = np.array([r[5] for r in rows], float)
    return Imu(t, seq, f, w, temp, stamp, simulated, assumed)
