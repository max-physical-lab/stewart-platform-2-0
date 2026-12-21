"""fw.log on the emulated G474 (RealMachine.diag over the pty, the reader held): the answer is the core's own text, parsed by
host/link/fwdiag.py exactly as the board's is; a machine that streams (a drive on) refuses it with its code and reads nothing."""

import os

import pytest

from host.session import machsel
from host.link.fwdiag import parse_log
from host.machine.machine import DiagRefused
from host.served.realsession import Session
from tests.realws import on_again
from tests.emufix import cold_fixture, powered

SCALE = float(os.environ.get("SP2_EMU_SCALE", "0.25"))


cold = cold_fixture("cold")


@pytest.fixture(scope="module")
def booted():
    s = Session.open(machsel.parse("emu"), scale=SCALE, emu=powered({"booted": True, "seed": 3}))
    try:
        on_again(s)  # (braked at connect: on again)
        yield s
    finally:
        s.close()  # also when on_again fails: the leak check would report a second error


def test_fw_log_on_the_emulator_is_the_cores_text_and_parses(cold):
    got = cold.machine.diag(1.0)
    assert got["complete"] and got["text"].endswith("LOG end\n")
    fields = parse_log(got["text"])
    assert fields["reset"] == 0  # a cold start: the power-on reset
    assert [leg["leg"] for leg in fields["legs"]] == [0, 1, 2, 3, 4, 5]
    assert cold.machine.status().state in (
        "off",
        "stopped",
        "booting",
        "fault",
    )  # the drives are not on: the read was allowed


def test_a_streaming_machine_refuses_and_reads_nothing(booted):
    assert booted.machine.status().state == "on"
    with pytest.raises(DiagRefused) as e:
        booted.machine.diag(1.0)
    assert e.value.code == "streaming"
