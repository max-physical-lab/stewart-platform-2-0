"""plant/reads.py: the scratch MjData of the reads is not part of a plant's pickled state (a pickle
writes the plant with its __dict__, its Reads with its own __getstate__), and a plant rebuilt from that state reads the same
poses and velocities as the one it was pickled from, after its scratch is made again."""

import copy

import numpy as np
import pytest

from plant.plant import Plant


@pytest.fixture(scope="module")
def plant():
    return Plant(None)


def test_scratch_is_left_out_of_the_state_and_made_again(plant):
    plant.reads.mark_stale()  # as after a step: the reads then go to the scratch copy
    plant.plate_frame()
    assert plant.reads.__dict__.get("_rd") is not None
    state = plant.__getstate__()
    assert "_rd" not in state["reads"].__getstate__() and "d" in state
    twin = Plant.__new__(Plant)
    twin.__dict__.update(state)
    twin.reads = copy.copy(plant.reads)  # the pickle's route for a Reads: its __getstate__, then its dict
    assert twin.reads._rd is None  # the class default: rebuilt lazily by the next read
    R, x = plant.plate_frame()
    R2, x2 = twin.plate_frame()
    assert np.array_equal(R, R2) and np.array_equal(x, x2)
    assert twin.reads._rd is not plant.reads._rd
