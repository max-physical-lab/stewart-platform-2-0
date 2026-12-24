"""The cells of tests/test_fault_matrix_emu.py that take the whole machine or a whole bus: its supply, its G474, its drives together."""

import pytest

from tests.test_fault_matrix_emu import SUPPLY, comes_back

pytestmark = pytest.mark.slow


@pytest.mark.parametrize("name", SUPPLY)
def test_an_agent_that_follows_next_gets_the_whole_machine_back(name):
    comes_back(name)
