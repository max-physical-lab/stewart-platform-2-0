"""The real machine's calibration file: what the host must know before it drives hardware.

One JSON file, written by the bring-up flow (docs/bringup.md §1-2; the orchestrator, ident/), read here.
The host refuses to start the real machine without it (host/session/machsel.py): a wrong leg map or sign drives
the wrong leg or the right one the wrong way, and a wrong turn count swings a crank 22.5° (§1.1).

    {"version": 1,
     "legmap": [1, 2, 3, 4, 5, 6],        # legmap[i]: the CAN address (1-6) of leg i      (§1: ident/legmap.py)
     "sign":   [1, -1, 1, -1, 1, -1],     # sign[i]: +1 if +q (crank rad) turns leg i's motor forward, else -1
     "turns":  [0, 0, 0, 0, 0, 0],        # turns[i]: the whole crank turns (2π/N each) leg i's boot residue is off (§1.1: ident/turns.py)
     "zero":   [0.0, 0.0, 0.0, 0.0, 0.0, 0.0],   # zero[i]: leg i's encoder zero error, crank rad (§2: host/cal/homing.py -> Host.cal)
     "current_ma": [3000, 3000, 3000, 3000, 3000, 3000],  # optional, default 3000: leg i's drive working current, mA (100-3000)
     "meta":   {...}}                     # optional: who/when/how it was measured. Read: `fw` (the firmware hash
                                          # the G474 must report: an int or "0x…"; another is refused)

`legmap`, `sign`, `turns` and `current_ma` go to the G474 in a CONFIG frame at every connect (host/link/wire.py: the firmware
applies them; it reports the CRC it holds, and the host refuses to drive a G474 that holds another); `zero`
is the host's own (Host.cal). A leg that reads wrong by whole turns (moved while the G474 was off, or calibrated by eye) is re-zeroed live,
in any state, by host/calrun/rezero.py (ORIGIN: nothing moves; it saves `turns` and `zero`). To change the working current: edit `current_ma`, Release the machine (off), reconnect:
the host sends the new CONFIG to the off G474, whose boot provisions every drive again (0x83, RAM only: each drive's
flash is never written, so a drive power-cycled on its own comes back at the flash value until the G474 boots it). Where it lives: SP2_CALIBRATION, else <state>/calibration.json.
`write_host` writes through host/cal/calstore.py (one writer: read, change their keys, write back under a lock, as a new rev with a snapshot).
"""

from __future__ import annotations

import json
from dataclasses import replace
from pathlib import Path

from core import paths
from ..link.calmodel import FIELDS, MAX_ZERO, Calib, CalibrationError, validate
from .calstore import CalStore
from .calrules import HOST_KEYS


def default_path() -> Path:
    return paths.calibration_path()


def load(path: str | Path | None = None, *, data: bytes | None = None) -> Calib:
    """The calibration at `path` (default: default_path()); CalibrationError if there is none or it does not validate. `data`: the file's
    bytes when the caller has read them already (the gate checks the geometry stamp on the same read, not a second one)."""
    path = Path(path) if path else default_path()
    if not path.is_file():
        steps = "\n".join(f"  - {k}: {v}" for k, v in FIELDS.items())
        raise CalibrationError(
            f"no calibration at {path}. The real machine is not driven without one: run the bring-up flow that writes it (its steps, in order):\n{steps}"
        )
    try:
        blob = path.read_bytes() if data is None else data
        raw = json.loads(blob.decode("utf-8"))
    except (OSError, ValueError) as e:
        raise CalibrationError(f"{path}: cannot be read ({e})") from e
    try:
        c = validate(raw)
    except CalibrationError as e:
        raise CalibrationError(f"{path}: {e}") from e
    return c if c.rev is not None else replace(c, rev=0)  # (a file no store has written: rev 0)


def adopt(base: Calib, doc: dict, zero) -> Calib:
    """Memory after a write: the file's host keys and rev (a writer the guard did not name may have moved turns). `zero` is given, not read:
    a trim beyond MAX_ZERO runs the trimmed zero while the file keeps its last one in range."""
    return replace(
        base,
        legmap=tuple(doc["legmap"]),
        sign=tuple(doc["sign"]),
        turns=tuple(doc["turns"]),
        zero=tuple(zero),
        current_ma=tuple(doc.get("current_ma", base.current_ma)),
        rev=doc["rev"],
    )


def trim_put(zero, at: str):
    """The store edit that saves a trimmed zero (crank rad, all six legs): within MAX_ZERO the file's zero; beyond it the file keeps its last
    zero in range and `trim_pending` holds all six (a restart only reports it, applying it would enable the machine; a re-zero clears it)."""
    zero = [float(z) for z in zero]
    out = [j for j, z in enumerate(zero) if abs(z) > MAX_ZERO]

    def put(doc: dict) -> None:
        if out:
            doc["trim_pending"] = {"zero": zero, "legs": out, "at": at, "base_rev": doc.get("rev")}
        else:
            doc["zero"] = zero
            doc.pop("trim_pending", None)

    return put


def store_write(
    base: Calib,
    actor: str,
    reason: str,
    put,
    guard: tuple[str, ...],
    path: str | Path | None = None,
    *,
    lock_timeout: float = 10.0,
    geom: dict | None = None,
    origin: dict | None = None,
) -> dict:
    """`put(doc)` changes the keys `actor` owns, under the store's lock. `base.rev` guards `guard` against a writer that came since
    (Conflict); a file that is not there yet is created whole from `base`. `geom`: the rig's geometry (host/link/calgeom.py geom_of) the
    numbers are made for; the store stamps it on a host write. -> the file as written."""
    path = Path(path) if path else default_path()

    def fn(doc: dict) -> None:
        if not doc:
            doc.update(base.to_json())
        put(doc)

    return CalStore(path, geom, lock_timeout=lock_timeout).update(
        actor, reason, fn, expect_rev=base.rev, guard=guard, create=not path.exists(), origin=origin
    )


def write_host(
    calib: Calib,
    keys: tuple[str, ...],
    actor: str,
    reason: str,
    path: str | Path | None = None,
    *,
    lock_timeout: float = 10.0,
    geom: dict | None = None,
) -> Calib:
    """Write `keys` of `calib` (validated first) through the store (store_write): every other section of the file stays as it is.
    -> calib at its new rev."""
    validate(calib.to_json())
    mine = calib.to_json()
    doc = store_write(
        calib,
        actor,
        reason,
        lambda d: d.update({k: mine[k] for k in keys}),
        tuple(k for k in keys if k in HOST_KEYS),
        path,
        lock_timeout=lock_timeout,
        geom=geom,
    )
    return replace(calib, rev=doc["rev"])
