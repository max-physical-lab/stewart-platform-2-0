"""The emulator's `fault <leg> relabel <k>` (#1516): the first STATUS on its way to the pty carries the leg's read moved k whole motor turns,
and nothing else changes (hwc/motor/emu/emulator.py relabelled). The live check that one such frame reaches each runner's relabel detector is
tests/test_relabel_reach_emu.py."""

import numpy as np
import pytest

from hwc.motor.linkvocab import Reply, Status, StatusMsg
from hwc.motor.emu.emulator import relabelled
from hwc.motor import wire
from host.link.calmodel import TURN
from host.base.machines import STEWART

Q = np.array([0.1, -0.2, 0.3, -0.4, 0.5, -0.6])


def _status(seq: int) -> bytes:
    st = Status(np.full(6, 1.25 + seq), Q + seq, "on", ("on",) * 6, None, False, 2.0 + seq, 0.5, (0, 1, 2, 3, 4, 5))
    return wire.encode(StatusMsg(seq, st, 7, 9, 3, 4, 0x3F), STEWART)


def test_the_first_status_has_the_leg_moved_whole_turns_and_every_other_byte_is_as_it_came() -> None:
    reply, first, second = wire.encode(Reply(5, True, "ok"), STEWART), _status(1), _status(2)
    tail = second[:7]  # (a frame cut at the end of a read: passed on, never parsed)
    turns = {2: 1, 4: -2}
    out = relabelled(reply + first + second + tail, turns, STEWART)
    assert turns == {}
    assert out.startswith(reply) and out.endswith(second + tail)
    _, now, after = wire.Decoder(STEWART).feed(out)
    got, rest = now.status.q, after.status.q
    want = (Q + 1).astype(np.float32).astype(float)
    want[2] += TURN
    want[4] -= 2 * TURN
    np.testing.assert_allclose(got, want, atol=1e-6)
    np.testing.assert_array_equal(rest, (Q + 2).astype(np.float32).astype(float))
    was = wire.decode(first[:-1], STEWART)
    assert [getattr(now, f) for f in ("seq", "fw", "cfg", "tgt", "ack", "qok")] == [1, 7, 9, 3, 4, 0x3F]
    a, b = now.status, was.status
    same = ("state", "drives", "fault", "clearable", "now", "off", "back")
    assert [getattr(a, f) for f in same] == [getattr(b, f) for f in same]
    np.testing.assert_array_equal(a.t, b.t)


@pytest.mark.parametrize("turns", [{}, {0: 1}])
def test_bytes_with_no_status_pass_unchanged_and_a_waiting_relabel_waits_for_the_next(turns: dict[int, int]) -> None:
    before = dict(turns)
    reply = wire.encode(Reply(5, True, "ok"), STEWART)
    assert relabelled(reply, turns, STEWART) == reply and turns == before
