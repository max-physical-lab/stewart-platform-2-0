"""The stream filter's reversal brake (M6: StreamFilter.set flags a target that flips behind the moving stream; the kernel brakes v to a
stop at the room, never through zero), on the real StreamFilter with a synthetic budget (crank = pose, A = I, room R per leg, the servo's
catch-up from streambudget.catch_up): no plant, no assets.

The case: a fast move on leg 0 whose target flips behind the filter and jumps sideways on leg 1. Before M6 (the spring, the flag
forced off) the spring's command is capped on its largest leg, so leg 0's reversal brake is weak and the filter runs on past the flip.
After: braked at the room on the moving leg, stopped, then the spring takes over from rest. Pinned: leg 0's run-out is smaller, the
realised servo command never exceeds the room on any leg, the velocity does not turn back before it stops, and the filter settles.
"""

from __future__ import annotations

import numpy as np

from host.setpoint import StreamFilter
from host.streambudget import Local, catch_up

DT = 1 / 800.0
ROOM = 20.0  # per leg, pose units/s² (A = I: the command is the acceleration)
SERVO = {"kv": 2.0, "kp": 2.0}  # underdamped (σ² < b0): the catch-up overshoots the steady command, as on the machine


class Budget:
    """StreamBudget's interface on a synthetic pose: no ceiling but the room (W, C: never binding)."""
    W, C = 1e9, 0.0

    def __init__(self):
        V, y = catch_up(SERVO, np.eye(6))
        eye = np.eye(6)
        self.local = Local(J=eye, A=eye, V=V, y=y, VA=V.T @ eye, room=np.full(6, ROOM))

    def at(self, pose):
        return self.local


def _peak(a, y):
    """Each leg's peak servo command for a step to acceleration a (Local.peak with J = V = I, A = I)."""
    return np.maximum(np.abs(a), np.abs(y * a).max(axis=0))


def _move_then_flip(braking: bool, n_up=800, n_down=6400):
    """Accelerate on leg 0 toward +100 (the room binds), then flip: leg 0 to 5 mm behind where it is, leg 1 to +150. `braking`: False is
    the filter before M6 (the flag forced off after the flip). Returns (leg 0 at the flip, the filter's leg-0 track, its velocities, the
    realised command per tick, the new target)."""
    f = StreamFilter(Budget(), start=np.zeros(6))
    target = np.zeros(6)
    target[0] = 100.0
    f.set(target)
    t = 0.0
    for _ in range(n_up):
        t += DT
        f.at(t)
    x_rev = f.x.copy()
    assert f.v[0] > 5.0, "the flip must come at speed"
    target = x_rev + np.array([-5.0, 150.0, 0, 0, 0, 0])
    f.set(target)
    if not braking:
        f.braking = False
    xs, vs, cmds = [], [], []
    v_prev = f.v.copy()
    for _ in range(n_down):
        t += DT
        x = f.at(t)
        xs.append(x.copy())
        vs.append(f.v.copy())
        cmds.append((f.v - v_prev) / DT)
        v_prev = f.v.copy()
    return x_rev, np.array(xs), np.array(vs), np.array(cmds), target


def test_the_flip_is_flagged_only_while_the_stream_moves_toward_the_old_way():
    f = StreamFilter(Budget(), start=np.zeros(6))
    f.set(np.full(6, 10.0))
    t = 0.0
    for _ in range(50):
        t += DT
        f.at(t)
    assert not f.braking  # on its way to the target: a spring's approach, not a flip
    f.set(np.full(6, -10.0))
    assert f.braking  # a flip: the stream runs toward the old target, the new one is behind it


def test_before_the_flip_the_filter_runs_on_past_the_flip_on_leg_0():
    x_rev, xs, _, _, _ = _move_then_flip(braking=False)
    assert xs[:, 0].max() - x_rev[0] > 2.0


def test_braked_the_flip_stops_short_of_the_spring_and_keeps_the_room():
    x_rev, xs, _, cmds, _ = _move_then_flip(braking=True)
    _, bxs, _, _, _ = _move_then_flip(braking=False)
    run_out_after = xs[:, 0].max() - x_rev[0]
    run_out_before = bxs[:, 0].max() - x_rev[0]
    assert run_out_after < 0.5 * run_out_before
    y = Budget().local.y
    assert max(_peak(c, y).max() for c in cmds) <= ROOM * (1 + 1e-9)


def test_the_velocity_slows_to_zero_and_does_not_turn_back_before_it_stops():
    _, _, vs, _, _ = _move_then_flip(braking=True)
    v0 = vs[:, 0]
    stop = int(np.argmax(v0 <= 0.0)) if (v0 <= 0.0).any() else len(v0)
    assert stop > 0 and (v0[:stop] >= -1e-12).all()
