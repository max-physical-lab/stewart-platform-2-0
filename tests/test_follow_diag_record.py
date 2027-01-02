"""What the board reads at a follow fault (firmware/g474/core/fw_follow_diag.c, #1866) as the link log keeps it: one `follow_diag` row a diagnosis, every register with its
leg, whether it answered, when it was asked and answered, and the bytes the drive sent. The whole path on the emulated machine: the firmware's core, the USB
frame, sp2-daemon, the host's row. The way the fault itself goes is tests/test_emu_hang.py's."""

import json
import re
from dataclasses import replace
from pathlib import Path

import numpy as np
import pytest

from host.served import sessionopen
from tests.poses import HOME
from host.rules.excite import FULL, excite
from host.served.realsession import Session
from host.session import machsel
from hwc.serve.machine.modes import Follow
from tests.emufix import SCALE, powered
from tests.realws import enable_at_rest


AMP = 0.25 / FULL
LEG = 4
REGISTERS = ["0x39", "0x35", "0x32", "0x3E", "0x34", "0x90"]  # in the order the firmware asks


def _hang(s: Session) -> str:
    """`s` enabled and swinging, then leg LEG's drive hung: the fault text once the machine has faulted and the diagnosis is over."""
    assert s.wait(("stopped", "off"), 60), s.status()  # (braked at connect; off once released)
    enable_at_rest(s)
    assert s.wait("on", 10), s.status()
    while s.host.power != "on":
        s.clock.sleep(0.01)
    s.clock.sleep(0.1)
    with s.runner.lock:
        h = s.host
        q0 = h.q.copy()
        qh, _ = h.ik.reach(HOME, h.q)
        last = [HOME.copy()]

        def stream(tau):
            q, _ = h.ik.reach(excite(tau % 2.5, AMP), qh)
            last[0] = h.ik.forward(q0 + (q - qh), last[0])
            return last[0]

        h.mode = Follow(stream, 30.0)
    s.clock.sleep(1.0)
    assert s.status().state == "on", s.status()
    assert s.emulator is not None
    s.emulator.command(f"fault {LEG} frozen_f5")
    assert s.wait("fault", 5), s.status()
    end = s.clock.now() + 2.0
    while "held after" not in (s.status().fault or "") and s.clock.now() < end:
        s.clock.sleep(0.02)
    s.clock.sleep(0.5)
    return s.status().fault or ""


def _open(log: Path) -> Session:
    return sessionopen.open_session(
        machsel.parse("emu"), scale=SCALE, log_path=str(log), emu=powered({"booted": True, "seed": 5}), prepare=False
    )


def _diag_rows(log: Path) -> list[dict]:
    rows = [json.loads(line) for line in log.read_text().splitlines()]
    return [r for r in rows if r["kind"] == "follow_diag"]


def _diagnosed(log: Path) -> tuple[list[dict], str, float]:
    """The run: the `follow_diag` rows its link log holds, the fault text, and the crank angle (deg) the hung leg reads."""
    s = _open(log)
    try:
        fault = _hang(s)
        q = float(np.degrees(s.status().q[LEG]))
    finally:
        s.close()
    return _diag_rows(log), fault, q


def _release(s: Session) -> None:
    """The hung drive taken back and every drive released (asked again while a shaft still runs, as tests/test_emu_hang.py does)."""
    assert s.emulator is not None
    s.emulator.command(f"fault {LEG} frozen_f5 off")
    with s.runner.lock:
        s.runner.orders.hold()
    for _ in range(10):
        try:
            s.drive_power("release")
        except ValueError:
            pass
        s.clock.sleep(0.5)
        if s.status().state == "off" and set(s.status().drives) == {"off"}:
            return
    raise AssertionError(s.status())


def test_every_register_read_at_a_follow_fault_is_in_the_link_log(tmp_path):
    diag, fault, q = _diagnosed(tmp_path / "link.jsonl")
    said = re.search(rf"leg {LEG}: drive does not follow F5.*0x39 error (-?[\d.]+) deg", fault)
    assert said is not None, fault
    (d,) = diag  # sent again each second while the fault stands: one row
    assert (d["leg"], d["end"], d["hold"]) == (LEG, "complete", "held"), d
    assert [(r["reg"], r["status"]) for r in d["reads"]] == [(reg, "answered") for reg in REGISTERS], d

    # each asked after the one before it was answered, all within the wait the firmware gives them (FW_DIAG_CAP, 80 ms)
    times = [0, *(t for r in d["reads"] for t in (r["asked_ms"], r["answered_ms"])), d["done_ms"], 80]
    assert times == sorted(times), d

    err, origin, *rest = d["reads"]
    assert abs(err["value"] - float(said[1])) <= 0.005 + 1e-9, (err, fault)
    assert abs(d["read_deg"] - q) < 0.1 and abs(origin["value"] - q) < 0.1, (d, q)  # the drive stands where it hung
    # the command swings about it (its exact value: firmware/g474/test/ut_diag_record.c)
    assert abs(d["command_deg"] - d["read_deg"]) < 2.0, d
    # (0x32 is the emulated motor's speed rounded to 1 rpm: a drive that stands reads 0, sometimes 1. 0x90 is unsupported on it: hwc/motor/emu/world.py
    # _config_read)
    speed, *still = rest
    assert abs(speed["value"]) <= 2 and [r["raw"] for r in still] == ["00", "00", "ffff"], d


@pytest.mark.parametrize("config", [False, True], ids=["released", "released and configured"])
def test_the_second_fault_has_its_row_too(tmp_path, config):
    """Also when a CONFIG of another working current went to the released board between the two: the firmware's core starts over for it
    (firmware/g474/core/fw_config.c)."""
    log = tmp_path / "link.jsonl"
    s = _open(log)
    try:
        assert "does not follow F5" in _hang(s)
        _release(s)
        if config:
            c = s.machine.calib
            s.machine.set_calib(replace(c, current_ma=tuple(int(ma) - 100 for ma in c.current_ma)))
        s.clock.sleep(4.0)  # (the CONFIG boots every drive again)
        assert s.wait("off", 30), s.status()
        s.clock.sleep(1.0)
        assert "does not follow F5" in _hang(s)
        s.clock.sleep(2.5)  # past two resends
    finally:
        s.close()
    assert [(d["n"], d["leg"]) for d in _diag_rows(log)] == [(1, LEG), (2, LEG)]
