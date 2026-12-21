"""#1493: an emulated machine creates its state directory when it opens, so its motor supply reads as wanted on with no ERROR on a fresh
SP2_STATE_DIR. A real machine's missing directory is not created: it is the unknown that host/safety/supplywant.py reports."""

from __future__ import annotations

import logging

from host.safety.supplywant import SupplyWant
from host.served import realsession


def test_a_fresh_emulated_state_dir_is_created_and_reads_on_without_an_error(tmp_path, monkeypatch, caplog):
    state = tmp_path / "fresh"
    monkeypatch.setenv("SP2_STATE_DIR", str(state))
    assert not state.exists()
    realsession.ensure_emulated_state_dir()
    assert state.is_dir()
    with caplog.at_level(logging.DEBUG):
        want = SupplyWant(realsession.own_file("motor_supply", False))
    assert want.want == "on"
    assert not [r for r in caplog.records if r.levelno >= logging.ERROR]


def test_a_real_machines_missing_state_dir_is_not_created(tmp_path, monkeypatch):
    state = tmp_path / "unmounted"
    monkeypatch.setenv("SP2_STATE_DIR", str(state))
    realsession.own_file("motor_supply", False)
    assert not state.exists()
