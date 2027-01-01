"""fw.log on the emulated G474 (RealMachine.diag over the pty, the reader held): the answer is the core's own text, as the
board's is; a machine that streams (a drive on) refuses it with its code and reads nothing."""

import re
import threading

import pytest

from host.served import sessionopen
from host.session import machsel
from host.machine.machine import DiagRefused
from tests.realws import on_again
from tests.emufix import SCALE, cold_fixture, powered


cold = cold_fixture("cold")


@pytest.fixture(scope="module")
def booted():
    s = sessionopen.open_session(machsel.parse("emu"), scale=SCALE, emu=powered({"booted": True, "seed": 3}))
    try:
        on_again(s)  # (braked at connect: on again)
        yield s
    finally:
        s.close()  # also when on_again fails: the leak check would report a second error


def test_fw_log_on_the_emulator_is_the_cores_text_and_parses(cold):
    got = cold.machine.diag(1.0)
    assert got["complete"] and got["text"].endswith("LOG end\n")
    assert got["text"].startswith("N |reset=0\n")  # a cold start: the power-on reset
    assert re.findall(r"^L (\d+) ", got["text"], re.M) == ["0", "1", "2", "3", "4", "5"]
    assert cold.machine.status().state in (
        "off",
        "stopped",
        "booting",
        "fault",
    )  # the drives are not on: the read was allowed


def _fan_asked_at_once(machine, log_first):
    """A fan command and a `fw log` asked at once, from two threads, `log_first` asked first when true.
    Both answers, as `(fan_state, log)`; either answer's failure is raised here, in the test's thread."""
    asking = threading.Event()
    outcome = {}

    def ask(name, call):
        def run():
            asking.set()
            try:
                outcome[name] = call()
            except Exception as e:  # asserted on below, in this thread
                outcome[name] = e

        return run

    fan = threading.Thread(target=ask("fan", lambda: machine.fan(500)), daemon=True, name="fan-at-once")
    log = threading.Thread(target=ask("log", lambda: machine.diag(1.0)), daemon=True, name="log-at-once")
    first, second = (log, fan) if log_first else (fan, log)
    first.start()
    assert asking.wait(5), "the first ask never started"
    second.start()
    first.join(10)
    second.join(10)
    assert not first.is_alive() and not second.is_alive(), "an answer never came"
    for name in ("fan", "log"):
        if isinstance(outcome[name], Exception):
            raise AssertionError(f"{name} was not answered: {outcome[name]!r}") from outcome[name]
    return outcome["fan"], outcome["log"]


def test_a_command_asked_just_before_fw_log_is_answered(cold):
    fan, got = _fan_asked_at_once(cold.machine, log_first=False)
    assert fan.level == 500
    assert got["complete"] and got["text"].endswith("LOG end\n")


def test_a_command_asked_at_once_after_fw_log_is_answered(cold):
    fan, got = _fan_asked_at_once(cold.machine, log_first=True)
    assert fan.level == 500
    assert got["complete"] and got["text"].endswith("LOG end\n")


def test_a_streaming_machine_refuses_and_reads_nothing(booted):
    assert booted.machine.status().state == "on"
    with pytest.raises(DiagRefused) as e:
        booted.machine.diag(1.0)
    assert e.value.code == "streaming"
