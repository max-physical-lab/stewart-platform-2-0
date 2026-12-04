"""calrun.zero.apply{source:"imu"} (#311): the whole turns of legs a boot or a relabel left in doubt, chosen by the plate IMU's gravity.

A boot labels each crank with its encoder's residue plus the calibration's whole turn (firmware/g474/core/fw_turn.c): right only near the
calibration's pose, so a plate at rest elsewhere can read a turn off on a leg, which the continuity check holds Enable for
(host/safety/lastpose.py) and, until now, a person resolved. The IMU measures the plate's attitude on its own (gravity in the sensor's
frame, host/sense/imumount.py), independent of the reads and of the last-pose file: each choice of whole turns {−1, 0, +1} on the doubted
legs gives a pose by the FK, and its vertical, seen through the sensor's axes, is compared with the one the IMU reads. A turn moves the
plate by degrees (one leg's 22.5° crank: ≥ 7.7° of tilt on the bench, 12-04), the IMU and the FK agree to ~1° (the zeros, backlash, the
base's level), so a choice is taken only when it alone fits: the best within OK_DEG and every other at least APART_DEG off.
Nothing moves: the result is the truth a re-zero applies (keep_fraction: only the whole turns change)."""

from __future__ import annotations

import math
import time
from itertools import product

import numpy as np

from host.base.refused import Refused
from host.link.calmodel import TURN
from host.sense import imumount as IM

OK_DEG, APART_DEG = 2.5, 5.0  # the best's tilt against the IMU at most; every other choice's at least
CFG = "imu cfg 1 1 3"  # ±4 g, ±500 dps, gyro filter 41 Hz (host/analysis/imurec.py RANGE)
STREAM_HZ, SECS, MIN_SAMPLES = 100, 1.0, 50  # Hz, s of gravity read at rest, samples it needs
EZ = np.array([0.0, 0.0, 1.0])


def gravity(machine) -> np.ndarray:
    """The plate IMU's mean specific force at rest, a unit vector in the sensor's frame (SECS link s of samples; the stream stopped after)."""
    machine.esp(CFG)
    try:  # (the stream's first sample follows the answer at once, then one each 1/STREAM_HZ s: the listen's 50 ms quiet never ends it early)
        got = machine.esp(f"imu {STREAM_HZ}", wait=SECS)["lines"]
    finally:
        machine.esp("imu 0")
    return mean_gravity([ln["text"] for ln in got])


def mean_gravity(texts: list[str]) -> np.ndarray:
    """The unit mean of the IMU samples among `texts` (lines of the ESP); Refused under MIN_SAMPLES."""
    f = [s[0] for s in (IM.parse(t, IM.Range(1, 1, 3)) for t in texts) if s is not None]
    if len(f) < MIN_SAMPLES:
        raise Refused(f"zero.apply imu: {len(f)} IMU samples in {SECS} s (≥ {MIN_SAMPLES} wanted): is the ESP's IMU there?")
    m = np.mean(f, axis=0)
    return m / np.linalg.norm(m)


def tilt(ik, q: np.ndarray, axes: np.ndarray, f: np.ndarray) -> float:
    """deg between the vertical the FK of `q` (crank rad, calibrated) puts in the sensor's frame and the IMU's `f`; inf: no pose closes."""
    from scipy.spatial.transform import Rotation  # lazy: scipy

    try:
        pose = ik.forward(q, np.zeros(6), chord=False)
    except ValueError:
        return math.inf
    R = Rotation.from_euler("ZYX", pose[[5, 4, 3]], degrees=True).as_matrix()
    return float(np.degrees(np.arccos(np.clip((R.T @ EZ) @ axes @ f, -1.0, 1.0))))


def choose(ik, q: np.ndarray, legs: list[int], axes: np.ndarray, f: np.ndarray) -> tuple[np.ndarray, list[tuple[float, tuple[int, ...]]]]:
    """The calibrated angles with the whole turns of `legs` the IMU alone fits, and every choice's tilt (deg, sorted). Refused when no
    choice fits within OK_DEG or two are closer than APART_DEG."""
    q = np.asarray(q, float)
    table = []
    for ks in product((-1, 0, 1), repeat=len(legs)):
        qq = q.copy()
        qq[legs] += np.asarray(ks) * TURN
        table.append((tilt(ik, qq, axes, f), ks))
    table.sort()
    best, nxt = table[0][0], table[1][0] if len(table) > 1 else math.inf
    if not (best <= OK_DEG and nxt >= APART_DEG):
        raise Refused(f"zero.apply imu: no whole turns fit alone (best {best:.2f}°, next {nxt:.2f}°; want ≤ {OK_DEG}° and ≥ {APART_DEG}°): {table[:4]}")
    out = q.copy()
    out[legs] += np.asarray(table[0][1]) * TURN
    return out, table


def truth(s, legs: list[int]) -> np.ndarray:
    """The session's calibrated reads with the doubted legs' whole turns the IMU chooses (all six: the others as read)."""
    st = s.machine.status()
    q = np.asarray(st.q, float) + s.calib.zero_error
    out, table = choose(s.host.ik, q, legs, IM.sensor_axes(), gravity(s.machine))
    if s.log is not None:
        s.log.add("imu_turns", legs=legs, table=[(round(a, 2), k) for a, k in table[:5]], at=time.time())
    return out
