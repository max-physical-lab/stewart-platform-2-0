"""host/link/turnjump.py `SETTLE` (#599): a leg's first reads after its first read, a gap or a reset are judged by the step alone."""

import math

import numpy as np

from host.link.calmodel import TURN
from host.link.turnjump import SETTLE, TurnJumps

N = 6
ALL = (1 << N) - 1


def _judge(tj: TurnJumps, q0: float, t: float, qok: int = ALL, driven: bool = False, lost: bool = False) -> list[int]:
    q = np.zeros(N)
    q[0] = q0
    return [i for i, _ in tj.judge(qok, q, np.full(N, t), driven, lost)]


def test_a_turn_one_status_after_a_gap_is_a_relabel_though_the_crank_could_move_it():
    tj = TurnJumps(N)
    assert _judge(tj, 0.0, 1.0) == []
    assert _judge(tj, 0.0, 1.1, qok=ALL & ~1) == []  # leg 0 unknown
    assert _judge(tj, math.radians(-8.09), 4.0) == []  # its first angle back
    assert _judge(tj, math.radians(-8.09) - TURN, 4.047) == [
        0
    ]  # 47 ms on: 22.5 deg in 47 ms is under V_MAX x dt (52 deg), still a relabel


def test_the_same_step_after_the_settle_is_motion_when_the_crank_could_make_it():
    tj = TurnJumps(N)
    _judge(tj, 0.0, 1.0)
    _judge(tj, 0.0, 1.0 + SETTLE + 0.1)
    assert _judge(tj, TURN, 1.0 + SETTLE + 0.147) == []  # 22.5 deg in 47 ms: motion


def test_a_stamp_that_went_back_opens_a_new_settle():
    tj = TurnJumps(N)
    _judge(tj, 0.0, 50.0)
    _judge(tj, 0.0, 51.0 + SETTLE)
    assert _judge(tj, 0.0, 3.0) == []  # a G474 reset: stamps restart
    assert _judge(tj, TURN, 3.047) == [0]


def test_the_first_read_of_a_session_opens_the_settle_too():
    tj = TurnJumps(N)
    assert _judge(tj, 0.0, 0.0) == []
    assert _judge(tj, TURN, 0.047) == [0]
    assert _judge(tj, TURN + 0.001, SETTLE + 0.5) == []


def test_a_repeated_stamp_is_no_going_back_so_it_does_not_reopen_the_settle():
    """#943: the G474 repeats one read's stamp across several reads (seven at one stamp on the bench). A repeat judges as its one copy does."""
    for gap in (0.030, 0.200):  # 22.5 deg in 30 or 200 ms is motion the crank could make, once or repeated
        verdicts: list[list[int]] = []
        for copies in (1, 7):
            tj = TurnJumps(N)
            _judge(tj, 0.0, 1.0)  # the first read opens the settle to 2.0
            for _ in range(copies):
                _judge(tj, 0.0, 2.1)  # settled, and its stamp repeated
            verdicts.append(_judge(tj, TURN, 2.1 + gap))
        assert verdicts == [[], []], f"gap {gap}: {verdicts}"


def test_a_driven_step_across_lost_status_is_motion_when_the_crank_could_make_it():
    """#1109: 72 % of the STATUS were lost; a planned 98 deg/s move stepped 11.3 deg (half a turn) between two received reads 115 ms apart."""
    for lost, want in ((False, [0]), (True, [])):
        tj = TurnJumps(N)
        _judge(tj, 0.0, 1.0)
        _judge(tj, 0.0, 1.0 + SETTLE + 0.1, driven=True)
        assert _judge(tj, TURN / 2, 1.0 + SETTLE + 0.215, driven=True, lost=lost) == want, lost


def test_lost_status_excuse_only_what_the_crank_could_have_moved():
    tj = TurnJumps(N)
    _judge(tj, 0.0, 1.0)
    _judge(tj, 0.0, 1.0 + SETTLE + 0.1, driven=True)
    assert _judge(tj, TURN, 1.0 + SETTLE + 0.1 + 0.001, driven=True, lost=True) == [
        0
    ]  # 22.5 deg in 1 ms: no crank does that
