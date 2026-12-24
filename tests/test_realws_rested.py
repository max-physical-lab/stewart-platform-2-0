"""`rested` (tests/realws.py) wants the frames to have allowed Enable for RESTED_S without a break: the brake a booted machine gets at connect
moves the platform after the first frame that allows it (#1915)."""

from tests.realws import RESTED_S, rested

STEP = 0.0083  # link s between two frames of the emulated hub
# (t, power_can.enable) of the first frames a page got, recorded on the emulated hub
RECORDED = [(1.3415, None), (1.3498, "moving"), (1.3581, "moving"), (1.3664, None), (1.3747, None)]


def _taken_at(frames: list[tuple[float, str | None]]) -> float | None:
    """The time of the first frame `rested` is content with."""
    stands = rested()
    return next((t for t, why in frames if stands({"t": t, "power_can": {"enable": why}})), None)


def _allowed(since: float, secs: float) -> list[tuple[float, str | None]]:
    return [(since + STEP * k, None) for k in range(1, int(secs / STEP) + 1)]


def test_a_frame_that_allows_enable_before_the_platform_moves_is_not_rest():
    assert _taken_at(RECORDED) is None
    taken = _taken_at(RECORDED + _allowed(RECORDED[-1][0], 2 * RESTED_S))
    assert taken is not None and RESTED_S <= taken - 1.3664 < RESTED_S + 2 * STEP


def test_a_move_just_before_the_end_starts_the_wait_again():
    almost = _allowed(0.0, RESTED_S)
    moved = almost[-1][0] + STEP
    taken = _taken_at([*almost, (moved, "moving"), *_allowed(moved, 2 * RESTED_S)])
    assert taken is not None and taken - moved >= RESTED_S
