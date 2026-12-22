"""The injected zeros doubt (calrun.zeros.inject, cal zeros-inject): it refuses exactly as a real doubt does, shows as injected in frames, the zero
gate and readiness, writes no store, and only its own clear lifts it. A clear never writes trusted: a real doubt still refuses after it. Each kind
of doubt names its own remedy, and the injected one names the clear."""

from __future__ import annotations

from types import SimpleNamespace

from host.cal import zerogate
from host.calrun import zerocheck, zerostate
from host.machine.machine import zeros_refusal
from host.rules import zeros
from host.session import modegate


def _doubt(reason: str, kind: str = zeros.DOUBT) -> str:
    refusal = zeros.Zeros(zeros.DOUBTED, reason=reason, kind=kind).refusal()
    assert refusal is not None  # a doubted state always refuses
    return refusal


REAL = _doubt("a real still doubt")
INJECTED = _doubt(zeros.INJECTED, zeros.INJECTED)


def _session(real: str | None = None, injected: str | None = None) -> SimpleNamespace:
    return SimpleNamespace(machine=SimpleNamespace(zeros_unverified=real, zeros_injected=injected))


def test_each_kind_of_doubt_names_its_own_remedy_and_only_the_injected_one_names_the_clear():
    assert REAL.endswith(zeros.REMEDIES[zeros.DOUBT][0]) and "stickers" in REAL and "zeros-clear" not in REAL
    assert (
        INJECTED.endswith(zeros.REMEDIES[zeros.INJECTED][0])
        and "cal zeros-clear" in INJECTED
        and "vision" not in INJECTED
    )
    assert zeros.REMEDIES[zeros.DOUBT][1] == "uv run python -m host.client cal recalibrate"
    assert zeros.REMEDIES[zeros.INJECTED][1] == "uv run python -m host.client cal zeros-clear"


def test_readiness_hints_each_kind_with_its_own_remedy_command():
    for doubt, kind in ((REAL, zeros.DOUBT), (INJECTED, zeros.INJECTED)):
        miss = modegate.missing(modegate.Snapshot(kind="real", power="on", zeros=doubt, zeros_kind=kind), "balance")
        assert miss[0]["code"] == "zeros" and miss[0]["hint"] == zeros.REMEDIES[kind][1]
    assert all(x["code"] != "zeros" for x in modegate.missing(modegate.Snapshot(kind="real", power="on"), "balance"))


def test_the_kind_of_the_refusal_follows_the_real_doubt_first():
    assert modegate.zeros_kind_of(REAL, INJECTED) == zeros.DOUBT
    assert modegate.zeros_kind_of(None, INJECTED) == zeros.INJECTED
    assert modegate.zeros_kind_of(None, None) is None


def test_an_injection_refuses_exactly_as_a_doubt_with_the_reason_injected():
    s = _session()
    out = zerostate.inject(s)
    assert s.machine.zeros_injected == INJECTED
    assert out == {"ok": True, "msg": INJECTED, "legs": [0, 1, 2, 3, 4, 5]}
    assert zeros_refusal(s.machine.zeros_unverified, s.machine.zeros_injected) == INJECTED


def test_an_injection_keeps_its_detail_and_its_legs_and_never_touches_the_real_flag():
    s = _session()
    out = zerostate.inject(s, "rests off level", legs=(2,))
    assert s.machine.zeros_unverified is None
    assert s.machine.zeros_injected == _doubt("injected: rests off level", zeros.INJECTED)
    assert out["legs"] == [2]


def test_a_clear_lifts_an_injection_and_leaves_the_zeros_trusted_when_there_is_no_real_doubt():
    s = _session()
    zerostate.inject(s)
    out = zerostate.clear(s)
    assert out == {"ok": True, "msg": "injected doubt cleared", "refusal": None}
    assert s.machine.zeros_injected is None and s.machine.zeros_unverified is None


def test_a_clear_with_no_injection_does_nothing():
    s = _session(real=REAL)
    out = zerostate.clear(s)
    assert out["ok"] is False and out["refusal"] == REAL
    assert s.machine.zeros_unverified == REAL


def test_a_clear_never_trusts_a_real_doubt():
    s = _session(real=REAL)
    zerostate.inject(s)
    out = zerostate.clear(s)
    assert out["refusal"] == REAL
    assert s.machine.zeros_unverified == REAL


def test_the_real_doubt_is_the_refusal_when_both_are_set_and_the_injection_when_only_it_is():
    assert zeros_refusal(REAL, INJECTED) == REAL
    assert zeros_refusal(None, INJECTED) == INJECTED
    assert zeros_refusal(None, None) is None


def test_frames_show_an_injection_as_injected():
    s = _session()
    zerostate.inject(s)
    block = zerocheck.frame_block(SimpleNamespace(session=s, vision=None))
    assert block == {
        "stage": "unconfirmed",
        "next": "cal zeros-clear",
        "unverified": True,
        "reason": INJECTED,
        "injected": True,
        "legs": [],
    }


def test_the_zero_gate_refuses_an_injection_with_its_clear_remedy_and_no_camera_check_lifts_it():
    s = _session()
    zerostate.inject(s)
    why = zerogate.gate(SimpleNamespace(session=s, vision=None))
    assert why is not None and why == INJECTED and "cal zeros-clear" in why
    assert zerogate.gate(SimpleNamespace(session=_session(), vision=None)) is None
