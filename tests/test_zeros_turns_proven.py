"""The turns-proven allow-list (host/rules/zeros.py, phase 2 C, #1030, #1191): while the whole turns are proven at rest and the fraction is not, only
Enable and a slow `move home` pass. Every other action is refused with a message an agent can act on. Stop and Release are not in this table: the
zeros gate never asks about them (the callers pass only the actions it governs; host/cal/zerogate.py)."""

import pytest

from host.rules import zeros

GOVERNED = (
    "stream",
    "move",
    "move_park",
    "script",
    "balance",
    "calibrate",
    "power_motor_on",
    "power_motor_off",
    "power_release",
)


def test_the_allow_list_is_exactly_enable_and_move_home():
    assert zeros.PROVEN_ACTIONS == ("enable", "move_home")


@pytest.mark.parametrize("action", ["enable", "move_home"])
def test_the_two_allowed_actions_pass(action):
    assert zeros.proven_permits(action) is True


@pytest.mark.parametrize("action", GOVERNED)
def test_every_other_action_is_refused(action):
    assert zeros.proven_permits(action) is False


@pytest.mark.parametrize("action", GOVERNED)
def test_a_refusal_names_the_action_the_state_and_the_next_step(action):
    msg = zeros.proven_refusal(action)
    assert msg.startswith(f"{action} refused:")
    assert "turns are proven" in msg and "still doubted" in msg
    assert "enable and move_home" in msg and "speed cap" in msg
    assert "a camera still near home then writes and trusts the zeros" in msg
