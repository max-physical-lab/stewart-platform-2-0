"""balance/ballworld.py ball_state (one view, rows by address, the cross product written out) against the
lookups by name and np.cross it replaced: the same bits, the plate driven and the ball rolling and
spinning on it, at instants inside the multirate plant's coarse macros too (its view carried to now). The
same numpy operations in the same order on either side: exact on any platform."""

import mujoco
import numpy as np

from balance.ballworld import MM
from balance.plant import Plant


def _by_name(p) -> dict:
    R, x = p.plate_frame()
    j = p.m.joint("ball")
    rd = p.view()
    q = rd.qpos[j.qposadr[0]:j.qposadr[0] + 3]
    v = rd.qvel[j.dofadr[0]:j.dofadr[0] + 3]
    local = R.T @ (q - x) / MM
    local[2] -= p.plate_top + p.ball.radius / MM
    vp = np.zeros(6)
    mujoco.mj_objectVelocity(p.m, rd, mujoco.mjtObj.mjOBJ_XBODY, p.m.body("plate").id, vp, 0)  # pyright: ignore[reportAttributeAccessIssue]  # in the bindings, not their stubs
    w_plate, v_plate = vp[:3], vp[3:] + np.cross(vp[:3], q - x)
    w_ball = rd.body("ball").xmat.reshape(3, 3) @ rd.qvel[j.dofadr[0] + 3:j.dofadr[0] + 6]
    return {"pos": local, "vel": R.T @ (v - v_plate) / MM, "spin": R.T @ (w_ball - w_plate),
            "world": q / MM, "world_vel": v / MM}


def test_ball_state_is_its_lookup_by_name():
    p = Plant("golf")
    p.place_ball((40, 10), 3.0, (80, -40, 0))
    moved = 0.0
    for k in range(60):
        if k % 10 == 0:
            p.f5(0.8 * np.sin(np.arange(6) + k), 600.0, 0)  # the plate swaying under the ball
        p.advance(p.t + 0.0023)
        got, ref = p.ball_state(), _by_name(p)
        assert {k: v.tobytes() for k, v in got.items()} == {k: v.tobytes() for k, v in ref.items()}, k
        vp = np.zeros(6)
        mujoco.mj_objectVelocity(p.m, p.view(), mujoco.mjtObj.mjOBJ_XBODY, p.m.body("plate").id, vp, 0)  # pyright: ignore[reportAttributeAccessIssue]  # in the bindings, not their stubs
        moved = max(moved, float(np.abs(vp[:3]).max()))
    assert moved > 0.05 and np.abs(got["spin"]).max() > 0  # the plate turned (rad/s): the cross product mattered
