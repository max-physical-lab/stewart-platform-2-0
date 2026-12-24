"""Two follow faults in one run of the emulated machine: each diagnosis reaches the link log (#1866), also when a CONFIG of another working
current went to the released board between them (firmware/g474/core/fw_config.c starts the core over for it)."""

import json
from dataclasses import replace

import pytest

from host.served.realsession import Session
from host.session import machsel
from host.session.host import Hold
from tests import test_follow_diag_record as record
from tests.emufix import powered


def _release(s: Session) -> None:
    """The hung drive taken back and every drive released (asked again while a shaft still runs, as tests/test_emu_hang.py does)."""
    assert s.emulator is not None
    s.emulator.command(f"fault {record.LEG} frozen_f5 off")
    with s.runner.lock:
        s.host.mode = Hold(s.host.setpoint)
    for _ in range(10):
        try:
            s.drive_power("release")
        except ValueError:
            pass
        s.clock.sleep(0.5)
        if s.status().state == "off" and set(s.status().drives) == {"off"}:
            return
    raise AssertionError(s.status())


@pytest.mark.parametrize("config", [False, True], ids=["released", "released and configured"])
def test_the_second_fault_has_its_row_too(tmp_path, monkeypatch, config):
    log = tmp_path / "link.jsonl"
    s = Session.open(
        machsel.parse("emu"),
        scale=record.SCALE,
        log_path=str(log),
        emu=powered({"booted": True, "seed": 5}),
        prepare=False,
    )
    try:
        assert "does not follow F5" in record.hang(s)
        _release(s)
        if config:
            c = s.machine.calib
            s.machine.set_calib(replace(c, current_ma=tuple(int(x) - 100 for x in c.current_ma)))
        s.clock.sleep(4.0)
        assert s.wait("off", 30), s.status()
        s.clock.sleep(1.0)
        wait = s.wait
        monkeypatch.setattr(s, "wait", lambda state, t: wait("off" if state == "stopped" else state, t))
        assert "does not follow F5" in record.hang(s)
        s.clock.sleep(2.5)  # past two resends
    finally:
        s.close()
    rows = [json.loads(line) for line in log.read_text().splitlines()]
    assert len([r for r in rows if r["kind"] == "follow_diag"]) == 2
