"""host/session/host.py trim: the calibrated zero error (Host.cal) ramped in, kept while nothing is driven, never a jump at Enable."""

import numpy as np
import pytest

from host.session.host import Hold, Host
from host.base.linkvocab import Status


def run(host: Host, n: int, mode) -> list:
    host.mode = mode
    sent = []
    for _ in range(n):
        q = host.q if not sent else sent[-1]
        sent.append(host.tick(host.t + 1 / host.rate, Status(np.full(len(q), host.t), np.array(q))).copy())
    return sent


def test_a_calibrated_zero_error_is_the_trim_at_rest(rig_json):
    """Host.cal (ident/): the trim the host keeps whatever the mode."""
    h = Host(rig_json)
    h.cal = np.full(6, 0.01)
    run(h, 3, Hold(np.zeros(6)))  # toward cal, not toward 0
    assert h.trim is not None and h.trim.max() > 0
    run(h, 2000, Hold(np.zeros(6)))
    assert h.trim == pytest.approx(h.cal)
    h.cal = None
    run(h, 4000, Hold(np.zeros(6)))
    assert h.trim is None


def test_a_trim_that_brings_the_cranks_back_into_reach_is_not_dropped_while_nothing_is_driven(rig_json):
    """Every crank straight up, past the toggle: no pose closes on the raw angles, the calibrated trim brings them inside. The trim's
    ramp crossing the toggle once judged the sent angles against the setpoint (still pose 0) and dropped the trim: the angles jumped
    back, the ramp began again, a sawtooth in every crank. Off, the angles are only held and reported: the trim stays."""
    h = Host(rig_json)
    sign = np.array([-1.0, 1, -1, 1, -1, 1])
    guess, raw = np.zeros(6), None
    for a in np.arange(1.0, 100.0, 1.0):  # by continuation from pose 0: the first angle no pose closes on (the toggle)
        try:
            guess = h.ik.forward(sign * np.radians(a), guess)
        except ValueError:
            raw = sign * np.radians(a)
            break
    assert raw is not None and h.solve_fk(raw)[1] is not None
    h.cal = -sign * np.radians(20.0)  # the zero error: the true angles are 20° inside
    st = Status(np.zeros(6), raw, state="off")
    dropped = []
    for i in range(int(9 * h.rate)):  # 9 s: the ramp (RAMP rad/s) crosses well within it
        h.tick((i + 1) / h.rate, st)
        dropped.append(h.trim_dropped)
    assert h.lost is None and h.trim is not None and h.trim == pytest.approx(h.cal)
    assert dropped[-1] == 0


def test_enabling_never_moves_a_crank_by_the_trim(rig_json):
    """A calibrated zero error larger than the trim's tolerance, the machine off and then enabled: every tick after the Enable sends the
    angles the drives read. Dropping that trim once sent the held pose's angles untrimmed: each crank jumped by its whole trim (9° on
    the real machine, all six at once: the closed chain torn apart)."""
    h = Host(rig_json)
    sign = np.array([-1.0, 1, -1, 1, -1, 1])
    raw = sign * np.radians(45.0)  # reachable, well inside
    h.cal = np.radians(np.array([-9.5, -8.2, 4.1, 8.5, -3.5, 7.6]))  # the size the real calibration had
    for i in range(int(5 * h.rate)):  # off: the trim ramps to the calibration
        h.tick((i + 1) / h.rate, Status(np.zeros(6), raw, state="off"))
    assert h.trim == pytest.approx(h.cal)
    for i in range(int(5 * h.rate), int(6 * h.rate)):  # enabled: the drives read the same angles and are told them
        sent = h.tick((i + 1) / h.rate, Status(np.zeros(6), raw, state="on"))
        assert np.abs(sent - raw).max() < np.radians(0.2)
    assert (
        h.trim == pytest.approx(h.cal) and h.trim_dropped == 0
    )  # a large calibrated zero is the frame's: kept, not judged a move


def test_the_frame_says_the_trim_and_what_the_host_did_to_the_frame(rig_json):
    """#627: a stuck machine could not be judged after the fact, the trim and its drop counter were in no frame. The block carries the
    trim now (null: the machine's own frame), the ticks it was dropped, and the holds re-aimed after a loss."""
    from types import SimpleNamespace

    from host.session import hostframe

    h = Host(rig_json)
    raw = np.array([-1.0, 1, -1, 1, -1, 1]) * np.radians(45.0)
    st = SimpleNamespace(state="off", drives=("off",) * 6, fault=None, clearable=False)
    h.cal = np.radians(np.array([-9.5, -8.2, 4.1, 8.5, -3.5, 7.6]))
    for i in range(int(5 * h.rate)):
        h.tick((i + 1) / h.rate, Status(np.zeros(6), raw, state="off"))
    b = hostframe.block(h, st, silence=hostframe.NO_SILENCE)
    assert b["trim"] == pytest.approx(h.cal.tolist()) and b["trimDropped"] == 0 and b["resynced"] == 0 == b["unposed"]
    h.trim_dropped, h.resynced, h.unposed = 3, 2, 4
    b = hostframe.block(h, st, silence=hostframe.NO_SILENCE)
    assert (
        b["trimDropped"] == 3 and b["resynced"] == 2 and b["unposed"] == 4
    )  # (the counters themselves, not constants)
    h.trim, h.cal = None, None
    assert hostframe.block(h, st, silence=hostframe.NO_SILENCE)["trim"] is None
