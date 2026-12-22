"""The Routine: a planned motion as numbers. `samples` is an (n, 6) table of offsets about home (x y z mm, roll pitch yaw deg), in whole
micro-units (int32, 1e-6 mm or deg) at an even spacing of `dt_us` microseconds; the first row is zero (a routine starts from home: the
way home that precedes a script ends there, and nothing checks a step at its start). Between rows the path is a clamped cubic spline
(scipy CubicSpline, zero velocity at both ends): the host's own samples are C² there, where a straight line would hand the acceleration check a
velocity step at every row.

Whole numbers and a hash of them make the table's identity exact: `Routine.id` = sha256(n ‖ dt_us ‖ the int32 bytes), the same on every platform, and a
different spacing of the same rows is a different table. A SAVED routine is a compiled one (host/routines/compiled.py): its own id covers this table and the
conditions it was compiled under, so the same table compiled for another setup is another routine. The recipe (generator and parameters) that made a routine is not part of it and is never read
to run it: the samples are the routine, so a generator that changes later does not change a routine that was saved."""

from __future__ import annotations

import hashlib
import struct
import time
from dataclasses import dataclass
from functools import cached_property

import numpy as np
from scipy.interpolate import CubicSpline

from host.base.refused import is_int
from host.routines import compiled
from host.rules.scriptmath import Script

SCHEMA = "sp2.routine/2"
SCHEMA_V1 = "sp2.routine/1"  # a routine saved before routines carried their conditions: listed, judged at its first run
UNIT = 1_000_000  # micro-units per mm or deg
AXES = ("x", "y", "z", "roll", "pitch", "yaw")
DT_MIN_US, DT_MAX_US = 1_000, 100_000  # the spacing a routine may have
MAX_N = 1_000_000  # rows (24 MB of samples)
MAX_DURATION_S = 600.0
PREVIEW_POINTS = 64
PLOT_BINS = 800  # the envelope's columns: more than a plot is wide, so a fast sweep still shows its swing
INT32_MAX = 2**31 - 1


class RoutineError(ValueError):
    """A routine (or its file) that is not valid, with the reason."""


@dataclass(frozen=True, eq=False)
class Routine:
    samples: np.ndarray  # (n, 6) int32 micro-units, read-only
    dt_us: int

    def __post_init__(self):
        s = self.samples
        if not (isinstance(s, np.ndarray) and s.dtype == np.dtype("<i4") and s.ndim == 2 and s.shape[1] == 6):
            got = f"{s.dtype} {s.shape}" if isinstance(s, np.ndarray) else type(s).__name__
            raise RoutineError(f"samples: want an (n, 6) little-endian int32 array, not {got}")
        if not 2 <= len(s) <= MAX_N:
            raise RoutineError(f"samples: {len(s)} rows, want 2 … {MAX_N}")
        if not is_int(self.dt_us) or not DT_MIN_US <= self.dt_us <= DT_MAX_US:
            raise RoutineError(f"dt_us {self.dt_us!r}: want an integer in {DT_MIN_US} … {DT_MAX_US}")
        if self.duration_us > MAX_DURATION_S * 1e6:
            raise RoutineError(f"a routine of {self.duration:g} s: the longest is {MAX_DURATION_S:g} s")
        if s[0].any():
            raise RoutineError(f"the first row is {(s[0] / UNIT).tolist()}: a routine starts at home (all zero)")
        s.flags.writeable = False  # (the caller's array: from_offsets and the store hand over arrays they own)

    @property
    def n(self) -> int:
        return len(self.samples)

    @property
    def duration_us(self) -> int:
        return (self.n - 1) * self.dt_us

    @property
    def duration(self) -> float:
        return self.duration_us / 1e6

    @cached_property
    def id(self) -> str:
        return hashlib.sha256(struct.pack("<QQ", self.n, self.dt_us) + self.samples.tobytes()).hexdigest()

    @cached_property
    def offsets(self) -> np.ndarray:
        """(n, 6) mm and deg."""
        return self.samples / UNIT

    @cached_property
    def spline(self) -> CubicSpline:
        return CubicSpline(np.arange(self.n) * (self.dt_us / 1e6), self.offsets, axis=0, bc_type="clamped")

    def at(self, t) -> np.ndarray:
        """The offset (6, mm and deg) at `t` s, or (m, 6) for an array of times; clamped to the routine's span (it rests on its last row after the end)."""
        return self.spline(np.clip(t, 0.0, self.duration))

    def script(self, label: str | None = None) -> Script:
        """The routine as a Script (host/rules/scriptmath.py), which is what the hub's run path and certification take."""
        return Script(
            label or f"routine {self.id[:8]}",
            lambda t: np.asarray(self.at(float(t)), float),
            self.duration,
            many=self.at,
        )

    def peak(self) -> list[float]:
        """The largest absolute offset of each axis over the rows (mm, deg)."""
        return np.abs(self.offsets).max(axis=0).tolist()


def from_offsets(offsets, dt_us: int) -> Routine:
    """A Routine from (n, 6) offsets in mm and deg: quantized to whole micro-units. RoutineError: not finite, out of the int32 range, bad shape."""
    a = np.asarray(offsets, float)
    if a.ndim != 2 or a.shape[1] != 6 or len(a) < 2:
        raise RoutineError(f"offsets: want shape (n, 6) with at least 2 rows, not {a.shape}")
    if not np.isfinite(a).all():
        raise RoutineError(
            "offsets: finite numbers (a NaN or infinity at row %d)" % int(np.argmax(~np.isfinite(a).all(axis=1)))
        )
    big = np.abs(a).max() * UNIT
    if big > INT32_MAX:
        raise RoutineError(
            f"offsets: {np.abs(a).max():g} mm or deg is beyond the table's range (±{INT32_MAX / UNIT:g})"
        )
    return Routine(np.rint(a * UNIT).astype("<i4"), dt_us)


def preview(r: Routine) -> dict:
    """About PREVIEW_POINTS rows spread over the routine ({t: s, v: mm and deg per axis}), for a list's small plot; not the routine."""
    idx = np.unique(np.linspace(0, r.n - 1, PREVIEW_POINTS).round().astype(int))
    return {"t": np.round(idx * (r.dt_us / 1e6), 6).tolist(), "v": np.round(r.offsets[idx], 4).tolist()}


def plot(r: Routine, bins: int = PLOT_BINS) -> dict:
    """The routine's envelope for a page's plot: per column of `bins` the lowest and highest row of each axis ({t: s at the column's start, end: the duration in s,
    lo, hi: mm and deg per axis}). A sweep that turns many times in a column shows as its swing, which a spread of 64 points would alias away."""
    off = r.offsets
    edges = np.unique(np.linspace(0, r.n, min(bins, r.n) + 1).round().astype(int))
    cols = [(a, b) for a, b in zip(edges[:-1], edges[1:], strict=True)]
    # (a column ends on the next one's first row, so the envelope has no gap between columns)
    lo = np.array([off[a : min(b + 1, r.n)].min(axis=0) for a, b in cols])
    hi = np.array([off[a : min(b + 1, r.n)].max(axis=0) for a, b in cols])
    step = r.dt_us / 1e6
    return {
        "t": np.round(edges[:-1] * step, 6).tolist(),
        "end": round(float(r.duration), 6),
        "lo": np.round(lo, 4).tolist(),
        "hi": np.round(hi, 4).tolist(),
    }


def meta_of(name: str, r: Routine, recipe: dict | None, stamp: dict, now: float | None = None) -> dict:
    """The compiled routine's document (everything but the samples): what the store writes beside them and a catalogue lists. `id` is the compiled
    routine's (host/routines/compiled.py id_of: the table's hash and `stamp`), `table` the table's alone."""
    return {
        "schema": SCHEMA,
        "name": name,
        "id": compiled.id_of(r.id, stamp),
        "table": r.id,
        "compiled": stamp,
        "n": r.n,
        "dt_us": r.dt_us,
        "duration_us": r.duration_us,
        "created": int(time.time() if now is None else now),
        "peak": [round(x, 4) for x in r.peak()],
        "recipe": recipe,
        "preview": preview(r),
    }


def _check_fields(doc: dict) -> None:
    """The fields every schema's document has, each of the kind it is read as (RoutineError with the reason)."""
    for key in ("n", "dt_us", "duration_us"):
        if not is_int(doc.get(key)):
            raise RoutineError(f"{key} {doc.get(key)!r}: want an integer")
    if not is_int(doc.get("created")):
        raise RoutineError(f"created {doc.get('created')!r}: want an integer (seconds)")
    if not DT_MIN_US <= doc["dt_us"] <= DT_MAX_US:
        raise RoutineError(f"dt_us {doc['dt_us']}: want {DT_MIN_US} … {DT_MAX_US}")
    if not (isinstance(doc.get("id"), str) and len(doc["id"]) == 64 and isinstance(doc.get("name"), str)):
        raise RoutineError("the routine document has no name or no 64-character id")
    if doc["n"] < 2 or doc["n"] > MAX_N or doc["duration_us"] != (doc["n"] - 1) * doc["dt_us"]:
        raise RoutineError(f"n {doc['n']}, dt_us {doc['dt_us']}, duration_us {doc['duration_us']} do not agree")


def check_meta(doc) -> dict:
    """A routine document read from a file, checked before anything trusts it: the schema's major (an unknown one is refused, a key added
    later is ignored) and the fields the loader needs, each of the kind it is read as. RoutineError with the reason."""
    if not isinstance(doc, dict):
        raise RoutineError("the routine document is not an object")
    schema = doc.get("schema")
    if schema not in (SCHEMA, SCHEMA_V1):
        raise RoutineError(f"schema {schema!r}: this host reads {SCHEMA!r}")
    _check_fields(doc)
    if schema == SCHEMA_V1:  # (its id is its table's; it has no conditions: `compiled` None)
        return {**doc, "table": doc["id"], "compiled": None}
    if not (isinstance(doc.get("table"), str) and len(doc["table"]) == 64):
        raise RoutineError("the routine document has no 64-character table id")
    if (problem := compiled.problem_of(doc.get("compiled"))) is not None:
        raise RoutineError(f"compiled: {problem}")
    return doc
