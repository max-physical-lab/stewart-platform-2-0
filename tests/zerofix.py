"""Fixtures for the zeros-check tests (host/calrun/zerocheck.py): a served emulated session after one re-zero, and the still
rows and machine carrier the check tests drive it with."""

import threading
import time
from contextlib import ExitStack
from types import MethodType, SimpleNamespace

import numpy as np

from host.cal.calstore import CalStore
from host.calrun import rezero, zerocheck
from host.rtclient.machine import RtMachine
from host.rules import zeros
from host.link.calmodel import TURN
from tests.calfixtures import check_vc, seed_cal
from tests.livestub import live_stub
from tests.emufix import crude_session, wait_booted


def rezero_once(tmp_path, monkeypatch):
    """(session, calibration path): booted, its calibration file seeded, and leg 0 re-zeroed by one whole turn (the zeros are unsafe and unverified)."""
    path = tmp_path / "cal.json"
    monkeypatch.setenv("SP2_CALIBRATION", str(path))
    s = crude_session()
    with ExitStack() as cleanup:
        cleanup.callback(s.close)
        wait_booted(s)
        seed_cal(s.calib, path)
        q0 = s.machine.status().q.copy()
        rezero.rezero(s, q0 + np.array([1, 0, 0, 0, 0, 0]) * TURN, [0])
        cleanup.pop_all()
    return s, path


def carrier(s) -> None:
    """The rtcore machine carries the turns-proven state (host/rules/zeros.py TurnsProvenHolder); the emulated one given the same fields, turns_writes
    (no origin or set_calib in flight) included, and the rtcore machine's own end and proof (RtMachine.end_turns_proven, RtMachine.prove_turns), so these
    tests can read what the check does to the state. Production sets none of them on the emulator (it never takes the state)."""
    s.machine.turns_proven = False
    s.machine.turns_epoch = 0
    s.machine.turns_writes = 0
    s.machine.end_turns_proven = MethodType(RtMachine.end_turns_proven, s.machine)
    s.machine.turns_lock = threading.Lock()
    s.machine.prove_turns = MethodType(RtMachine.prove_turns, s.machine)


def still_row(s, e_deg, plate, later_deg=0.0):
    """A trusted still's row: its camera-minus-read `e_deg`, its plate pose, its calibrated crank read: the machine's own (the same pose as the
    re-zero) moved `later_deg` on leg 0 (a later pose)."""
    read = np.degrees(s.machine.status().q + s.calib.zero_error) + np.array([later_deg, 0, 0, 0, 0, 0])
    return {
        "at": time.time(),
        "e_deg": list(e_deg),
        "ok": True,
        "trusted": True,
        "plate": None if plate is None else list(plate),
        "read_deg": list(read),
    }


def run_check(monkeypatch, s, row, ok: bool = True) -> dict:
    """The zero check on this camera still -> its answer. `ok`: whether it goes through; one that does not do as said fails with its words."""
    monkeypatch.setattr(zerocheck, "trusted_still", lambda _vc, label: row)
    out = zerocheck.run(check_vc(s))
    print("ZCK_OUT", out, flush=True)  # temporary (#1976 reproduction)
    assert out["ok"] is ok, out["msg"]
    return out


def reads_now(s) -> np.ndarray:
    """Each leg's calibrated crank read now (degrees): the machine's encoder angle plus the zero the calibration holds."""
    return np.degrees(np.asarray(s.machine.status().q, float) + s.calib.zero_error)


def zeros_of(path) -> zeros.Zeros:
    """The zeros state the file holds, read as the machine reads it (host/rules/zeros.py)."""
    return zeros.Zeros.from_doc(CalStore(path).read())


def dark_still(monkeypatch):
    def no_still(_vc, label):
        raise ValueError(f"{label}: no trusted still in 3 tries (the board is off the plate)")

    monkeypatch.setattr(zerocheck, "trusted_still", no_still)


def session_live(s):
    return live_stub(session=s, stops=SimpleNamespace(commit=lambda _epoch, _lock, fn: fn()), admitted_epoch=lambda: 0)


def proof_intact(s, epoch) -> bool:
    return bool(s.machine.turns_proven) and zeros.turns_epoch(s.machine) == epoch
