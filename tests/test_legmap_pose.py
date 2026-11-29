"""ident/legmap_pose.py: the platform rig's leg mapping from one pose move. The probe pose is chosen offline and pinned; the assignment
recovers a permutation applied through the IK (the physical plate pose of a permuted command, measured as the camera would), and a
near-tie is refused."""

import numpy as np
import pytest

from balance.kin import CrankIK
from ident import legmap_pose as LP
from ident.calibrate import HOME

SIGMA = 1e-3  # rad: a crank measurement of ~0.06° (the camera's plate-pose sigma through the IK)


def test_the_probe_pose_is_pinned_and_separates_the_six_crank_changes(rig_json):
    ik = CrankIK(rig_json)
    p = LP.probe_pose(ik, HOME, SIGMA)
    assert np.allclose(p, HOME + [0.0, 0.0, 2.0, 0.0, 1.5, 0.0])  # the pinned choice: a 2 mm heave and a 1.5° tilt about y
    dq = LP.dq_of(ik, p, HOME)
    gaps = np.abs(dq[:, None] - dq[None, :])[np.triu_indices(6, 1)]
    assert gaps.min() > LP.MARGIN_SIGMA * SIGMA
    assert np.abs(p - HOME).max() <= 2.0 + 1e-9  # the largest offset: 2 mm, 1.5° (the probe's own bound, inside the workspace)


def test_the_assignment_recovers_a_permutation_with_margin():
    dq = np.array([0.02, -0.035, 0.05, -0.01, 0.07, -0.06])
    perm_true = np.array([3, 0, 5, 1, 4, 2])  # physical j moves by dq[perm_true[j]]
    dq_obs = dq[perm_true] + np.random.default_rng(1).normal(0, SIGMA / 4, 6)
    perm, margin = LP.assign(dq, dq_obs, SIGMA)
    assert np.array_equal(perm, np.argsort(perm_true)) and margin > LP.MARGIN_MIN


def test_a_near_tie_is_refused_not_guessed():
    dq = np.array([0.02, 0.02 + 1e-4, 0.05, -0.01, 0.07, -0.06])  # two indices cannot be told apart at this sigma
    with pytest.raises(ValueError, match="not separated"):
        LP.assign(dq, dq.copy(), SIGMA)


def test_through_the_ik_a_permuted_command_is_identified(rig_json):
    ik = CrankIK(rig_json)
    p = LP.probe_pose(ik, HOME, SIGMA)
    dq_cmd = LP.dq_of(ik, p, HOME)
    q0 = ik.solve(HOME, np.zeros(6))
    perm_true = np.array([2, 5, 0, 4, 1, 3])  # the G474 sends index perm_true[j]'s command to physical crank j
    q_phys = q0 + dq_cmd[perm_true]
    pose_phys = ik.forward(q_phys, HOME)  # the plate pose the camera measures
    dq_obs = LP.dq_of(ik, pose_phys, HOME)
    perm, _ = LP.assign(dq_cmd, dq_obs, SIGMA)
    assert np.array_equal(perm, np.argsort(perm_true))
