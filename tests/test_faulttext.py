"""host/link/faulttext.py: the G474's ambiguity message read back as (leg, Δ). The format is pinned to firmware/g474/core/fw_turn.c's snprintf: a
change there that the regex does not follow fails here, and every tenth of a degree in range round-trips. The text is lossy (192 bytes): a cut
message names nothing (the host does not guess a leg from a fragment)."""

from __future__ import annotations

import math
from pathlib import Path

import pytest

from host.link.faulttext import ambiguous_offsets

ROOT = Path(__file__).resolve().parent.parent
FW_TURN = ROOT / "firmware" / "g474" / "core" / "fw_turn.c"


def _render(leg: int, tenths: int) -> str:
    """The firmware's message for a Δ of `tenths` tenths of a degree (fw_turn.c: lround(deg * 10), then the sign and the two digits)."""
    sign = "-" if tenths < 0 else "+"
    return f"leg {leg} ambiguous: Δ{sign}{abs(tenths) // 10}.{abs(tenths) % 10} deg from the last angle (over 25% of a turn): no crank angle"


def test_the_message_format_is_the_firmware_s():
    src = FW_TURN.read_text()
    assert "leg %d ambiguous: \\xce\\x94%c%d.%d deg from the last angle" in src  # the C literal the regex mirrors (UTF-8 Δ, sign, tenths)
    assert "t < 0 ? '-' : '+', abs(t) / 10, abs(t) % 10" in src


def test_every_tenth_of_a_degree_in_range_round_trips():
    for tenths in range(-2800, 2801):  # ±280°: far past the window (a Δ is within a turn, ±22.5°), so the regex has nothing to miss
        got = ambiguous_offsets(_render(3, tenths))
        assert list(got) == [3]
        assert got[3] == pytest.approx(math.radians(tenths / 10), abs=1e-12)


def test_zero_reads_as_plus_zero():
    assert ambiguous_offsets(_render(0, 0))[0] == 0.0


def test_a_leg_named_twice_keeps_the_newest_message():
    fault = _render(1, -120) + "; " + _render(1, 45)  # the fault text grows in the order the G474 said things
    assert ambiguous_offsets(fault) == {1: pytest.approx(math.radians(4.5))}


def test_several_legs_are_all_named():
    fault = _render(0, -63) + "; " + _render(4, 218)
    got = ambiguous_offsets(fault)
    assert sorted(got) == [0, 4]
    assert got[0] == pytest.approx(math.radians(-6.3))
    assert got[4] == pytest.approx(math.radians(21.8))


def test_other_fault_text_names_nothing():
    assert ambiguous_offsets(None) == {}
    assert ambiguous_offsets("") == {}
    assert ambiguous_offsets("legs [0]: no reply 3× 150 ms; legs [1]: …") == {}
    assert ambiguous_offsets("leg 2: turn 1 by continuity, window 0") == {}


@pytest.mark.parametrize("cut", ["leg 4 ambiguous: Δ+1", "leg 4 ambiguous: Δ+1.2 de"])
def test_a_message_cut_before_its_unit_names_nothing(cut):
    assert ambiguous_offsets(cut) == {}


def _full(leg: int, tenths: int) -> str:
    """The firmware's whole message, its tail included (the length the 192-byte buffer is measured with)."""
    return _render(leg, tenths).replace(" (over 25% of a turn): no crank angle", " (over 25% of a turn): no crank angle, CONFIG its q_ref, reboot it")


def test_a_fault_cut_at_the_buffer_names_only_the_messages_that_fit():
    msgs = [_full(0, -63), _full(1, 80), _full(4, 218)]
    size = [len(m.encode()) for m in msgs]  # the buffer counts bytes (Δ is two)
    assert size[0] < 192 < size[0] + 2 + size[1]  # the premise: one whole message fits, the second does not
    text = "; ".join(msgs)
    cut = len(msgs[0]) + 2 + 10  # the buffer ends ten characters into leg 1's message (ASCII there)
    assert sorted(ambiguous_offsets(text[:cut])) == [0]  # leg 1's fragment names nothing, and leg 4 is not in the text at all
    assert sorted(ambiguous_offsets(text)) == [0, 1, 4]
