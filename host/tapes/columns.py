"""Columns for the taps (host/tapes/runlog.py's Recorder): what a tap keeps per tick and per camera frame.

A tap that held a tuple (or a dict) per tick or per frame held a Python object per sample: the collector walks the containers it can
see, and a run's save copied and packed every one of them on the hub's thread (#486, #504). These hold the numbers in buffers instead:
`Floats` is one `array('d')` per field (a row is its bytes, appended whole), and `Frames` is the camera frames as columns, the pixels
and the plate poses ragged over one buffer each (`_Ragged`: per frame a row count, -1 for none). A run reads them as numpy arrays
(copies) and as sequences of the per-frame arrays, so consumers keep the list they were given.
"""

from __future__ import annotations

import math
from array import array
from collections.abc import Sequence
from typing import Any

import numpy as np

PX_COLS = 2  # a camera frame's pixels: rows of (u, v) (a marker row, or the ball's one row)
POSE_LEN = 6  # a frame's plate pose: 6 numbers (mm and deg, the host's frame)


class Floats:
    """Numbers filled as they come, in an `array` ('d': 8 bytes each): a row is its bytes, appended whole. `arr(width)` is the run's copy,
    shaped (n, width) for a row column (width 0: flat)."""

    def __init__(self) -> None:
        self.a = array("d")

    def add(self, x) -> None:
        self.a.frombytes(np.asarray(x, float).tobytes())  # (one number, or a row: the caller's column width)

    def arr(self, width: int = 0) -> np.ndarray:
        out = np.array(self.a, float)
        return out.reshape(-1, width) if width else out

    def __len__(self) -> int:
        return len(self.a)


class _Ragged(Sequence):
    """Per item an array (or None): `counts[i]` rows of `width` columns in `flat` (-1: None), read as a 2-D copy of the rows; or, with
    `vector`, the item's one row as a flat vector (a plate pose: shape (6,), as the tapes and the sim's frames take it)."""

    def __init__(self, counts: np.ndarray, flat: np.ndarray, width: int, *, vector: bool = False) -> None:
        self.counts = counts
        self.flat = flat
        self.width = width
        self.vector = vector
        rows = np.where(counts > 0, counts, 0)
        self.start = np.concatenate(
            ([0], np.cumsum(rows) * width)
        )  # (the start of item i in `flat`; the end of the last)

    def __len__(self) -> int:
        return len(self.counts)

    def __getitem__(self, i: Any) -> Any:  # (an int: the item's array or None; a slice: a list of them)
        if isinstance(i, slice):
            return [self[k] for k in range(*i.indices(len(self)))]
        n = int(self.counts[i])
        if n < 0:
            return None
        at = int(self.start[i])
        if self.vector:
            return self.flat[at : at + self.width].copy()
        return self.flat[at : at + n * self.width].reshape(n, self.width).copy()


DET = (
    "d_px",
    "conf",
    "acquire",
    "drop_q",
    "drop_drv",
    "drop_tap",
    "det_ms",
)  # a frame's detection columns, NaN: not said (`mode` is kept as acquire 1 / track 0)
_NO_DET = (math.nan,) * len(DET)


def det_row(d_px: float | None, conf: float | None, det: dict | None) -> tuple[float, ...]:
    said = det or {}
    mode = said.get("mode")
    counts = (said.get(k) for k in ("drop_q", "drop_drv", "drop_tap", "det_ms"))
    values = (d_px, conf, None if mode is None else mode == "acquire", *counts)
    return tuple(math.nan if v is None else float(v) for v in values)


def det_columns(a: np.ndarray) -> np.ndarray:
    """A saved run's detection rows as DET's columns: a file from before a column was added says nothing there (NaN)."""
    return np.pad(a, ((0, 0), (0, len(DET) - a.shape[1])), constant_values=math.nan)


class Frames:
    """The camera frames of a recording as columns: per frame the host time it arrived (`ready`), its exposure (`exp`), its pixels (rows of
    PX_COLS, or none) and its plate pose (POSE_LEN, or none). `add` takes what a frame carries, `view()` the run's pixels and poses."""

    def __init__(self) -> None:
        self.ready, self.exp = Floats(), Floats()
        self._px_rows, self._px = array("q"), Floats()
        self._pose_rows, self._pose = array("q"), Floats()
        self.det = Floats()

    def __len__(self) -> int:
        return len(self.ready)

    def add(self, ready: float, px, t_exp: float, pose, det: tuple[float, ...] = _NO_DET) -> None:
        self.det.add(det)
        self.ready.add(ready)
        self.exp.add(t_exp)
        if px is None:
            self._px_rows.append(-1)
        else:
            a = np.asarray(px, float).reshape(-1, PX_COLS)
            self._px_rows.append(len(a))
            self._px.add(a)
        if pose is None:
            self._pose_rows.append(-1)
        else:
            self._pose_rows.append(1)
            self._pose.add(np.asarray(pose, float).reshape(POSE_LEN))

    def has_pose(self) -> bool:
        return any(n >= 0 for n in self._pose_rows)

    def view(self) -> tuple[_Ragged, _Ragged]:
        """(pixels, poses) of the frames so far, as copies (the tap may go on taking frames)."""
        px = _Ragged(np.array(self._px_rows, np.int64), self._px.arr(), PX_COLS)
        pose = _Ragged(np.array(self._pose_rows, np.int64), self._pose.arr(), POSE_LEN, vector=True)
        return px, pose
