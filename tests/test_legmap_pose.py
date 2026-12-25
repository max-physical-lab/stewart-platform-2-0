"""host/cal/legmap_pose.py: the platform rig's leg mapping from one pose move. The probe pose is chosen offline and pinned; the assignment
recovers a permutation applied through the IK (the physical plate pose of a permuted command, as the camera sees the board there), and a
near-tie is refused."""

import numpy as np
import pytest

from kin.crank import CrankIK
from host.cal import legmap_pose as LP
from host.cal.calibrate import HOME
from host.sense.marker import pixels
from hw.camera import Camera
from ident.wiring_motion import analyse_probe

SIGMA = LP.SIGMA_RAD  # the measured one still's crank sd (host/cal/camnoise.py): 0.16°


def test_the_probe_pose_is_pinned_and_separates_the_six_crank_changes(rig_json):
    ik = CrankIK(rig_json)
    p = LP.probe_pose(ik, HOME, SIGMA)
    assert np.allclose(p, HOME + LP.PROBE_OFFSETS[0]) and np.allclose(
        LP.PROBE_OFFSETS[0], [4.0, 4.0, 4.0, -3.0, 1.0, 1.0]
    )  # the pinned choice
    dq = LP.dq_of(ik, p, HOME)
    gaps = np.abs(dq[:, None] - dq[None, :])[np.triu_indices(6, 1)]
    assert gaps.min() > LP.MARGIN_SIGMA * SIGMA
    assert gaps.min() / SIGMA > 10.0  # the pinned min gap, in sigma (10.27: 1.64° at the measured 0.16°; 6 σ required)
    assert np.abs(p - HOME).max() <= 4.0 + 1e-9  # inside the probe's bound: 4 mm, 3°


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


def test_a_permuted_command_is_identified_from_the_boards_pixels(rig_json, tmp_path):
    ik, cam = CrankIK(rig_json), Camera(rig_json)
    p = LP.probe_pose(ik, HOME, SIGMA)
    dq_cmd = LP.dq_of(ik, p, HOME)
    q0 = ik.solve(HOME, np.zeros(6))
    perm_true = np.array([2, 5, 0, 4, 1, 3])  # the G474 sends index perm_true[j]'s command to physical crank j
    q_phys = q0 + dq_cmd[perm_true]

    def seen(q):  # the analysis of a probe whose plate really went to the cranks q
        np.savez(tmp_path / "probe.npz", poses=[HOME, p], px=[pixels(HOME, cam), pixels(ik.forward(q, HOME), cam)])
        return analyse_probe(tmp_path / "probe.npz")

    got = seen(q_phys)
    assert got.values["leg_of_address"] == np.argsort(perm_true).tolist() and got.values["sign_of_address"] == [1] * 6
    assert all(c.ok for c in got.checks), got.checks
    far = seen(q0 + 1.5 * dq_cmd[perm_true])  # the same legs, each half as far again: no command explains it
    assert [c.name for c in far.checks if not c.ok] == ["each command matches its leg's camera change (sigma)"]
