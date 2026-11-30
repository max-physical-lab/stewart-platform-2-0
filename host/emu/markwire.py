"""The emulator's marker camera (X32): the board's corners the sim's camera sees on the emulated plant, written to the pipe as one row
per frame, for host/emumarkcam.py to read as ident/marker.py MarkFrames (the hub's camera, the same tap the recordings use).

The camera is ident/marker.py's MarkerSensor on the inner Plant (the rig's camera, the corners at their fixed plate positions); the
wire is the same shape as host/emu/camwire.py's ball rows, with the fixed id set in it:

    MARK_ROW "<2d%dd": t, ready (plant s), then the N corners' (u, v) px in ChArUco id order (NaN: not seen)

`MarkWire` is CamWire with the marker sensor: `next_event` and `ball` are CamWire's, so the emulator's serving loop is unchanged."""

from __future__ import annotations

import struct

import numpy as np

from host.emu.camwire import CamWire
from ident.marker import N_IDS, pad

MARK_ROW = struct.Struct(f"<{2 + 2 * N_IDS}d")


def pack_row(t: float, ready: float, px_full: np.ndarray) -> bytes:
    """One frame as a row: px_full (N_IDS, 2) pixels, NaN where a corner is not seen."""
    px = np.asarray(px_full, float).reshape(N_IDS, 2)
    return MARK_ROW.pack(t, ready, *px.ravel())


class MarkWire(CamWire):
    """CamWire with the marker sensor (each frame's corners): plant needs its mujoco model, as CamWire's."""

    FLAG = "--camera-marks"

    def _sensor(self, plant, seed: int):
        from ident.marker import MarkerSensor  # noqa: PLC0415 — the simulator loads only with a camera

        return MarkerSensor(plant, seed=seed)

    def _row(self, f) -> bytes:
        return pack_row(f.t, f.ready, pad(getattr(f, "ids", None), getattr(f, "marks", None)))  # (the marker sensor's: ids and marks)
