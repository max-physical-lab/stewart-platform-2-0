"""The identification stream is inside the plan room at its full size and at its dry runs (#1293): the peak crank acceleration of the excite
routine, at the host tick (host/rules/scriptmath.py crank_motion), is at most A_PLAN for scale 1 (the full stream: host/rules/excite.py FULL) and
for the dry ladder (0.25, 0.4). Before #1293 the full stream's peak was 16,981 deg/s² against A_PLAN 4,943 (probe, jobdesk 28808)."""

from host.base.rate import HOST_HZ
from host.routines.generators import excite as gen
from host.rules import excite as stream
from host.rules.scriptmath import crank_motion
from host.safety.accel import A_PLAN
from kin.crank import CrankIK
from tests.built import fresh_rig


def test_the_full_stream_and_its_dry_runs_are_inside_the_plan_room():
    ik = CrankIK(fresh_rig())
    for scale in (0.25, 0.4, 1.0):
        script = gen.build({"secs": stream.T_MULTI, "taper": stream.TAPER, "scale": scale})
        _, acc = crank_motion(script, stream.home(), HOST_HZ, None, many=lambda P: ik.reach_many(P))
        assert acc <= A_PLAN, (scale, acc)
