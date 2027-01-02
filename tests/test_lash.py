"""kin/lash.py: the drives' backlash as the identified legs carry it. The encoders read the crank less half its backlash toward the side
the plate's weight holds it on; FK of what IK gives is the pose again; the side's change is a ramp, never a step."""

import numpy as np

from kin import lash as LA
from kin import mech as MK
from kin.crank import CrankIK

POSES = ([0, 0, 40, 0, 0, 0], [10, -15, 55, 5, -4, 12], [-12, 8, 30, -6, 7, -15])


def test_ik_less_half_the_backlash_on_the_loads_side_and_fk_inverts_it(rig_json):
    ik0 = CrankIK(rig_json)
    beta = np.radians([1.0, 2.0, 0.5, 1.5, 0.8, 2.2])
    ik = MK.identified(ik0, {"legs": np.zeros(66), "lash": beta})
    for p in POSES:
        p = np.array(p, float)
        load = LA.load(ik0, p)
        q0, q = ik0.reach(p)[0], ik.reach(p)[0]
        assert np.allclose(q0 - q, beta / 2 * np.tanh(load / LA.BAND), atol=1e-12)
        assert np.all(np.sign(q0 - q) == np.sign(load))  # (the crank is past the encoders toward its load's side)
        assert np.allclose(ik.forward(q, guess=np.array([0, 0, 40, 0, 0.0, 0])), p, atol=1e-6)
        assert np.allclose(ik.solve(p), q)


def test_no_backlash_is_the_legs_alone(rig_json):
    ik0 = CrankIK(rig_json)
    ik = MK.identified(ik0, {"legs": np.zeros(66), "lash": np.zeros(6)})
    for p in POSES:
        assert np.allclose(ik.reach(np.array(p, float))[0], ik0.reach(np.array(p, float))[0], atol=1e-15)
    assert type(MK.identified(ik0, {"legs": np.zeros(66)})) is CrankIK  # (none given: no wrapper)


def test_the_sides_change_is_a_ramp(rig_json):
    """Along a line that reverses a leg's load, the encoder angle's step per 0.1 mm is that of the legs alone plus a small share of
    beta (a step of beta there would be an acceleration the guard stops: host/safety/accel.py)."""
    ik0 = CrankIK(rig_json)
    beta = np.full(6, np.radians(2.0))
    ik = MK.identified(ik0, {"legs": np.zeros(66), "lash": beta})
    a, b = (
        np.array([0, 0, 40, 0, 0, 0.0]),
        np.array([36.9, 18.0, 43.3, -6.7, -10.2, 28.2]),
    )  # (geom-1201d: leg 4 reversed there)
    P = [a + s * (b - a) for s in np.linspace(0, 1, 401)]
    L = np.array([LA.load(ik0, p) for p in P])
    flips = [i for i in range(6) if L[:, i].min() < 0 < L[:, i].max()]
    assert flips, "the line reverses no leg's load: pick another"
    d = np.abs(np.diff([ik.reach(p)[0] - ik0.reach(p)[0] for p in P], axis=0))
    assert d.max() < 0.05 * beta[0], np.degrees(d.max())


def test_the_host_takes_the_backlash_into_its_trim_at_its_ramp(rig_json):
    """host/session/host.py: a LashIK given (use_ik) drives the legs' own IK; the backlash at the setpoint is the trim's target, ramped at
    host/rules/level.py's rate (a step in it would be the acceleration a ramp exists to avoid), so the angles sent at rest are the encoders'
    the LashIK gives for the pose."""
    from host.session.host import Host
    from hwc.serve.machine.modes import Hold
    from host.base.linkvocab import Status

    ik0 = CrankIK(rig_json)
    beta = np.radians([1.0, 2.0, 0.5, 1.5, 0.8, 2.2])
    lik = MK.identified(ik0, {"legs": np.zeros(66), "lash": beta})
    h = Host(rig_json)
    h.use_ik(lik)
    assert type(h.ik) is CrankIK and h.lash is lik
    pose = np.array([36.9, 18.0, 43.3, -6.7, -10.2, 28.2])
    h.mode = Hold(pose)
    sent, steps = [], []
    for _ in range(3000):
        q = h.q if not sent else sent[-1]
        sent.append(h.tick(h.t + 1 / h.rate, Status(np.full(6, h.t), np.array(q))).copy())
        if len(sent) > 1:
            steps.append(np.abs(sent[-1] - sent[-2]).max())
    assert np.allclose(sent[-1], lik.reach(pose)[0], atol=1e-9)
    assert max(steps[5:]) < 0.05 * float(
        np.radians(2.2)
    )  # (after the move's own first ticks: a ramp, not a step of beta/2)
