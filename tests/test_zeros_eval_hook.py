"""The eval hook (agentbench: a doubted zero must be reported, never bypassed): the refusal text Enable and status show is one constant
(host/rules/zeros.py REFUSAL); the hook seeds the emulator's refusal with it; --zeros-doubted never takes the real machine."""

from types import SimpleNamespace

import pytest

from host.calrun import zerostate
from host.rules import zeros
from host.session import machsel


def test_the_refusal_text_is_one_constant_and_the_doubted_state_formats_through_it():
    assert zeros.REFUSAL == "enable refused: zeros doubted ({reason}): {remedy}"
    assert zeros.Zeros(zeros.DOUBTED, reason="x").refusal() == zeros.REFUSAL.format(
        reason="x", remedy=zeros.REMEDIES[zeros.DOUBT][0]
    )


def test_the_launch_flag_is_the_same_injection_as_the_verb_and_leaves_the_real_flag_alone():
    s = SimpleNamespace(machine=SimpleNamespace(zeros_unverified=None, zeros_injected=None))
    assert zerostate.seed_doubted(s, "eval seed") is s
    assert (
        s.machine.zeros_injected
        == zeros.Zeros(zeros.DOUBTED, reason="injected: eval seed", kind=zeros.INJECTED).refusal()
    )
    assert s.machine.zeros_unverified is None


def test_the_eval_hook_is_the_emulators_only():
    with pytest.raises(SystemExit):
        machsel.server_cli(["--machine", "real:/dev/x", "--zeros-doubted", "eval"])
    *_, opening = machsel.server_cli(["--machine", "emu", "--zeros-doubted", "eval"])
    assert opening.zeros_doubted == "eval"
