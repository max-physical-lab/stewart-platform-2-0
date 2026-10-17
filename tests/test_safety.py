"""The host's geometric safety (host/safety.py) over the motion space."""

import numpy as np
import pytest

from host.safety import Safety


@pytest.fixture(scope="module")
def safety():
    return Safety()


def test_a_reachable_stream_target_passes_unchanged(safety):
    safety.start(np.zeros(6))
    target = np.array([5.0, -3, 4, 2, -1, 3])
    assert np.allclose(safety.stream(target), target) and safety.limit is None


def test_an_unreachable_stream_target_stops_at_the_crank_stop_and_says_so(safety):
    safety.start(np.zeros(6))
    got = safety.stream([0, 0, 0, 30, 0, 0])
    assert 10 < got[3] < 30 and np.allclose(got[[0, 1, 2, 4, 5]], 0, atol=1e-6)  # along the line, short of it
    assert "R1 limit" in safety.limit
    back = safety.stream([0, 0, 0, 5, 0, 0])  # back inside: from where it stopped
    assert np.allclose(back, [0, 0, 0, 5, 0, 0]) and safety.limit is None


def test_a_move_out_of_the_space_is_refused_with_how_far_it_gets(safety):
    safety.move(np.zeros(6), [0, 0, 8, 0, 4, 0])
    with pytest.raises(ValueError, match=r"leaves the motion space at \d+ % \(L\d R1 limit"):
        safety.move(np.zeros(6), [0, 0, 0, 30, 0, 0])


def test_a_plant_built_for_another_space_is_refused(safety):
    with pytest.raises(RuntimeError, match="npm run space"):
        Safety(signature="00000000", space=safety.space)


def test_close_leaves_a_given_space_open(safety):
    Safety(space=safety.space).close()  # its mover only
    assert safety.space.segment([0, 0, 0, 1, 0, 0], meshes=False).pose is not None


def test_a_refused_move_leaves_the_stream_where_it_was(safety):
    safety.start(np.zeros(6))
    safety.stream([0, 0, 0, 30, 0, 0])  # stopped short at the crank stop, and why
    cursor, limit = safety.cursor.copy(), safety.limit
    with pytest.raises(ValueError, match="leaves the motion space"):
        safety.move(np.zeros(6), [0, 0, 0, 30, 0, 0])
    assert np.allclose(safety.cursor, cursor) and safety.limit == limit
    assert np.allclose(safety.stream([0, 0, 0, 5, 0, 0]), [0, 0, 0, 5, 0, 0])  # walked from that cursor
