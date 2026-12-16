"""The stream filter's reversal brake (StreamFilter.set flags a target that flips behind the moving stream; the kernel brakes v to a
stop at the room, never through zero), on the real StreamFilter with a synthetic budget (crank = pose, A = I, room R per leg, the servo's
catch-up from streambudget.catch_up): no plant, no assets.

The case: a fast move on leg 0 whose target flips behind the filter and jumps sideways on leg 1. Without the brake (the spring, the flag
forced off) the spring's command is capped on its largest leg, so leg 0's reversal brake is weak and the filter runs on past the flip.
After: braked at the room on the moving leg, stopped, then the spring takes over from rest. Pinned: leg 0's run-out is smaller, the
realised servo command never exceeds the room on any leg, the velocity does not turn back before it stops, and the filter settles.
"""

from __future__ import annotations

import numpy as np

import pytest

from host.rules.setpoint import StreamFilter
from host.rules.streambudget import Local, catch_up

DT = 1 / 800.0
ROOM = 20.0  # per leg, pose units/s² (A = I: the command is the acceleration)
SERVO = {"kv": 2.0, "kp": 2.0}  # underdamped (σ² < b0): the catch-up overshoots the steady command, as on the machine


class Budget:
    """StreamBudget's interface on a synthetic pose: no ceiling but the room (W, C: never binding)."""

    W, C, a_crank = 1e9, 0.0, float("inf")

    def __init__(self, room: float = ROOM):
        V, y = catch_up(SERVO, np.eye(6))
        eye = np.eye(6)
        self.local = Local(J=eye, A=eye, V=V, y=y, VA=V.T @ eye, room=np.full(6, room))

    def at(self, pose):
        return self.local


def _peak(a, y):
    """Each leg's peak servo command for a step to acceleration a (Local.peak with J = V = I, A = I)."""
    return np.maximum(np.abs(a), np.abs(y * a).max(axis=0))


def _move_then_flip(braking: bool, n_up=800, n_down=6400):
    """Accelerate on leg 0 toward +100 (the room binds), then flip: leg 0 to 5 mm behind where it is, leg 1 to +150. `braking`: False is
    the filter without the brake (the flag forced off after the flip). Returns (leg 0 at the flip, the filter's leg-0 track, its velocities, the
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


def _settle_case(room: float, L: float, flip_v: float = 5.0, n_after: int = 8000):
    """Accelerate on leg 0 to flip_v mm/s, then flip sideways (leg 1 to +L, leg 0 to 5 mm behind). Returns (v at the flip, the stop in s after
    the flip (braking cleared), the stream's overshoot past the target on leg 1, the settle time in s (within 0.5 mm of the target, for good))."""
    f = StreamFilter(Budget(room), start=np.zeros(6))
    t = 0.0
    tgt = np.zeros(6)
    tgt[0] = 100.0
    f.set(tgt)
    while f.v[0] < flip_v:
        t += DT
        f.at(t)
    v_flip = float(f.v[0])
    tgt = f.x.copy() + np.array([-5.0, L, 0, 0, 0, 0])
    f.set(tgt)
    xs, stop = [], None
    for k in range(1, n_after + 1):
        t += DT
        xs.append(f.at(t).copy())
        if stop is None and not f.braking:
            stop = k * DT
    xs = np.array(xs)
    err = np.abs(xs - tgt).max(axis=1)
    settle = next(k * DT for k in range(len(err)) if (err[k:] < 0.5).all())
    return v_flip, stop, max(0.0, float((xs[:, 1] - tgt[1]).max())), settle, float(err[-1])


@pytest.mark.parametrize("room, L, settle_max_s, overshoot_max", [(2000.0, 30.0, 0.4, 0.05), (200.0, 30.0, 1.1, 0.05)])
def test_the_brake_stops_in_v_over_the_room_then_the_stream_settles_on_the_new_target(
    room, L, settle_max_s, overshoot_max
):
    """Pinned from the measured filter (the regression bounds, with margin): the stop comes within a factor 1.3 of v/room (the room is the
    servo's peak, its catch-up overshoot: 1.15–1.17 measured), and the spring from rest then settles on the new target within settle_max_s
    with an overshoot past it of at most overshoot_max mm. Measured (11-30, ωn 50, the shaped approach: setpoint_kernel.shape_accel):
    settle 0.27 / 0.82 s, overshoot 0 at both rooms; the linear spring before it overshot 9.4 mm at 2000 (ωn 50) and up to 20 at 200."""
    v_flip, stop, overshoot, settle, final_err = _settle_case(room, L)
    assert 0.5 * v_flip / room <= stop <= 1.3 * v_flip / room + 2 * DT
    assert overshoot <= overshoot_max
    assert settle <= settle_max_s
    assert final_err < 0.5


@pytest.mark.parametrize("omega", [25.0, 50.0, 75.0])
@pytest.mark.parametrize("L", [3.0, 10.0, 30.0, 100.0])
def test_a_step_the_room_caps_arrives_without_running_past_the_target(omega, L):
    """A capped step (room 2000: every L here past e_lin at ωn ≥ 50) is the shaped approach, √(2A·e): it decelerates within the room
    and lands on the target, at every ωn. The linear spring held to the room reached it at a speed it could not stop (9.4 mm past a
    30 mm step at ωn 50). Measured 11-30: 0 overshoot in every case; 90 % of a 10 mm step in 131 ms at ωn 50 (the bang-bang
    bound at SHAPE·room, 1600: 158 ms for all of it)."""
    f = StreamFilter(Budget(2000.0), start=np.zeros(6), omega=omega)
    tgt = np.zeros(6)
    tgt[0] = L
    f.set(tgt)
    xs = np.array([f.at((k + 1) * DT)[0] for k in range(int(2.0 / DT))])
    assert xs.max() <= L + 1e-9 and xs[-1] == L
