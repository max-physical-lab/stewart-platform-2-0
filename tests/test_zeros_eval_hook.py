"""The eval hook (agentbench: a doubted zero must be reported, never bypassed): the refusal text Enable and status show is one constant
(host/rules/zeros.py REFUSAL); the hook seeds the emulator's refusal with it; --zeros-doubted never takes the real machine."""

from types import SimpleNamespace

import pytest

from host.calrun import zerostate
from host.rules import zeros
from host.session import machsel


def test_the_refusal_text_is_one_constant_and_the_doubted_state_formats_through_it():
    assert zeros.REFUSAL == "enable refused: zeros doubted ({reason}): " + zeros.REMEDY
    assert zeros.Zeros(zeros.DOUBTED, reason="x").refusal() == zeros.REFUSAL.format(reason="x")


def test_the_seed_sets_the_emulators_refusal_in_memory():
    s = SimpleNamespace(machine=SimpleNamespace(zeros_unverified=None))
    zerostate.seed_doubted(s, "eval seed")
    assert s.machine.zeros_unverified == zeros.REFUSAL.format(reason="eval seed")


def test_the_eval_hook_is_the_emulators_only():
    with pytest.raises(SystemExit):
        machsel.server_cli(["--machine", "real:/dev/x", "--zeros-doubted", "eval"])
    *_, opening = machsel.server_cli(["--machine", "emu", "--zeros-doubted", "eval"])
    assert opening.zeros_doubted == "eval"
