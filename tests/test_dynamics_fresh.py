"""host/rules/dynamics.py model_for: a copy on the process's one compiled model is the model a new Dynamics is (M, g, h, Jq bit for bit), with
a branch of its own (its MjData), and costs a copy, not a compile (the stream filter takes one at every stream start)."""

import numpy as np

from host.rules.dynamics import Dynamics, model_for
from core.rig import rig_of

POSES = ([0, 0, 0, 0, 0, 0], [12, -8, 10, 4, -3, 9], [-15, 10, -5, -6, 5, -12])


def test_a_copy_is_a_new_model_bit_for_bit_with_its_own_branch():
    rig = rig_of()
    new, a, b = Dynamics(rig), model_for(rig), model_for(rig)
    assert a.m is b.m and a.d is not b.d  # one compiled model, a scratch each
    for p in POSES:
        want = new.model(p, qd=np.full(6, 0.3))
        got = a.model(p, qd=np.full(6, 0.3))
        for k in want:
            np.testing.assert_array_equal(got[k], want[k], err_msg=k)
    a.model(POSES[-1])
    mine = a.d.qpos.copy()
    b.model(POSES[0])  # another copy's pose does not move this one's configuration (its passive joints' branch)
    np.testing.assert_array_equal(a.d.qpos, mine)


def test_a_copy_costs_a_copy(monkeypatch):
    """Once the rig's model is compiled, a copy never compiles again: Dynamics.__init__ (the compile, 1.4 s on felix) is not called."""
    rig = rig_of()
    model_for(rig)  # the process's one compile of this rig

    def no_compile(self, *_args, **_kwargs):
        raise AssertionError("model_for compiled the model again")

    monkeypatch.setattr(Dynamics, "__init__", no_compile)
    copies = [model_for(rig) for _ in range(10)]
    assert all(c.m is copies[0].m and c.d is not copies[0].d for c in copies[1:])
