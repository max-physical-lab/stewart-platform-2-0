"""The plate IMU's samples in a tape: its `aux` events (host/served/realrecord.py `_aux`, written by host/tapes/tapeout.py), read by one path for
the simulated and the real machine alike (#423).

The emulated ESP (host/emu/espwire.py) sends its lines through the same firmware tunnel as the real one, so a SIM tape and a REAL tape hold
the same text: `imu ax ay az gx gy gz t ts` lines and `ok imu accel=… gyro=… dlpf=…` range answers. Each sample is parsed by
host/sense/imumount.py `parse` at the ranges in force: the tape's `meta.imu_cfg` (the last range answer before the recording), then each
later range answer in the tape's order; a REAL tape with samples that no answer speaks for is read at the ranges gravity shows. A line that does not parse is not a sample.

What a tape does not hold: the calibration. The samples are the raw sensor's (its counts at the ranges, in sensor axes); host/cal/imucal.py
says what corrects them, and the simulated machine's are the ideal ones (unit gain, no bias, no delay)."""

from __future__ import annotations

import itertools
from collections.abc import Iterable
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
    assumed: bool = False  # a REAL tape with samples before any range answer and no range given: their ranges are inferred from gravity (#490)

    def __len__(self) -> int:
        return len(self.t)


def read(path, cfg: IM.Range | None = None) -> Imu:
    """The IMU samples of the tape at `path` (host/tapes/tape.py read)."""
    return of(_tape.read(str(path)), cfg)


def by_gravity(samples: list) -> IM.Range:
    """The ranges of `imu` samples no answer spoke for, read at the reset ranges: a plate reads 1 g, so half a g says the sensor ran at
    IM.RANGE (twice the scale; the only other ranges anything here sets). The 12-12 ball tapes: 0.49 g."""
    g = float(np.median([np.linalg.norm(s[0]) for s in samples])) if samples else 1.0
    return IM.RANGE if 0.4 < g < 0.6 else IM.RESET


def _begin(rec: _tape.TapeFile, aux: list[dict], cfg: IM.Range | None, simulated: bool) -> tuple[IM.Range, bool]:
    """The ranges the tape's first samples are read at, and whether gravity had to say them: the tape's own `meta.imu_cfg`, else `cfg`, else what
    the samples before the first range answer read (`_by_gravity`). The emulated ESP starts at the reset ranges: its default is its truth."""
    known = IM.parse_cfg(str(_tape.run_meta(rec.header).get("imu_cfg") or "")) or cfg
    if known is not None or simulated:
        return known or IM.RESET, False
    head = itertools.takewhile(lambda e: IM.parse_cfg(e["text"]) is None, aux)
    unspoken = [x for e in head if (x := IM.parse(e["text"])) is not None]
    return by_gravity(unspoken), bool(unspoken)


def samples(lines: Iterable[tuple[float, int, str]], cfg: IM.Range) -> list[tuple]:
    """(t, seq, f, w, temp, stamp) of every sample among `lines` of (t, seq, text), in their order, read at `cfg` until a range answer among them
    says other ranges. The one turn of ESP lines into samples: a tape's aux events and imurec's imu.jsonl go through it."""
    rows = []
    for t, seq, text in lines:
        if (new := IM.parse_cfg(text)) is not None:  # a range answer: the ranges of the lines after it
            cfg = new
        elif (s := IM.parse(text, cfg)) is not None:
            rows.append((t, seq, *s))
    return rows


def of(rec: _tape.TapeFile, cfg: IM.Range | None = None) -> Imu:
    """The IMU samples of a read tape: its aux events in order, the ranges as above. `cfg`: the ranges the recording began in when the tape
    does not say (its answer preceded the recording, #490); the tape's own answer wins. Samples of a REAL tape that neither speaks for are read at
    the ranges gravity shows (`by_gravity`) and the tape is marked `assumed`."""
    machine = str(rec.header.get("machine", ""))
    simulated = machine.split(":")[0] == "emu"
    aux = [e for e in rec.events if e.get("type") == "aux"]
    cfg, assumed = _begin(rec, aux, cfg, simulated)
    rows = samples(((e["t"], e["seq"], e["text"]) for e in aux), cfg)
    t = np.array([r[0] for r in rows], float)
    seq = np.array([r[1] for r in rows], int)
    f = np.array([r[2] for r in rows], float).reshape(-1, 3)
    w = np.array([r[3] for r in rows], float).reshape(-1, 3)
    temp = np.array([r[4] for r in rows], float)
    stamp = np.array([r[5] for r in rows], float)
    return Imu(t, seq, f, w, temp, stamp, simulated, assumed)
