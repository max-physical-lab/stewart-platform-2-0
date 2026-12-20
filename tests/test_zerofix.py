"""Ownership of the zero-check fixture's emulated session."""

from unittest.mock import Mock

import numpy as np
import pytest

from host.emu.process import EmuProcess
from tests import zerofix


@pytest.mark.parametrize("where", ["boot", "seed", "read", "rezero"])
def test_setup_failure_closes_session_and_propagates(tmp_path, monkeypatch, where):
    s = Mock()
    s.machine.status.return_value.q = np.zeros(6)
    boot, seed, write = Mock(), Mock(), Mock()
    error = RuntimeError(where)
    {"boot": boot, "seed": seed, "read": s.machine.status, "rezero": write}[where].side_effect = error
    monkeypatch.setattr(zerofix, "crude_session", lambda: s)
    monkeypatch.setattr(zerofix, "wait_booted", boot)
    monkeypatch.setattr(zerofix, "seed_cal", seed)
    monkeypatch.setattr(zerofix.rezero, "rezero", write)

    with pytest.raises(RuntimeError) as raised:
        zerofix.rezero_once(tmp_path, monkeypatch)
    assert raised.value is error
    s.close.assert_called_once_with()
    if where != "rezero":
        write.assert_not_called()
    else:
        write.assert_called_once()


def test_success_transfers_session_to_caller(tmp_path, monkeypatch):
    s = Mock()
    s.machine.status.return_value.q = np.zeros(6)
    write = Mock()
    monkeypatch.setattr(zerofix, "crude_session", lambda: s)
    monkeypatch.setattr(zerofix, "wait_booted", Mock())
    monkeypatch.setattr(zerofix, "seed_cal", Mock())
    monkeypatch.setattr(zerofix.rezero, "rezero", write)

    got, path = zerofix.rezero_once(tmp_path, monkeypatch)
    assert got is s and path == tmp_path / "cal.json"
    s.close.assert_not_called()
    write.assert_called_once()


def test_setup_error_reaps_the_emulator(tmp_path, monkeypatch):
    launch = zerofix.crude_session
    emulators: list[EmuProcess | None] = []

    def capture_session():
        s = launch()
        emulators.append(s.emulator)
        return s

    def fail_seed(*args):
        raise RuntimeError("seed failure")

    monkeypatch.setattr(zerofix, "crude_session", capture_session)
    monkeypatch.setattr(zerofix, "seed_cal", fail_seed)
    with pytest.raises(RuntimeError, match="seed failure"):
        zerofix.rezero_once(tmp_path, monkeypatch)
    assert len(emulators) == 1
    emulator = emulators[0]
    assert emulator is not None
    assert emulator.proc.poll() is not None
