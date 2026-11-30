"""Host motion (host/dynamics.py, plan.py, setpoint.py, motion.py) against the rigid model's dynamics (mech/dynamics.py)
and the simulated machine."""

import json

import numpy as np
import pytest

from plant.plant import Plant
from plant.servo import Servo, load
from host.delivery import FW_TICK, OUT as DELIVERY, REST, SEEDS, STEADY, quiet_usb
from host.emu.cmachine import CMachine
from host.dynamics import Dynamics
from host.host import Follow, Host
from host.machine import ACC, machine_clocks
from host.motion import Motion
from host.plan import TORQUE_SHARE, budget, plan_move
from core.profile import min_jerk
from tests.built import SAG_TOL, held
from host.streambudget import StreamBudget, catch_up
from host.runner import Runner
from host.setpoint import StreamFilter
from mech.dynamics import Dynamics as RigidDynamics
from twin.massmodel import mech_model
from space.platform import Platform
from space.scene import load_scene

RATE = 800
FROM, TO = np.zeros(6), np.array([15, -10, 12, 8, -5, 10.0])


@pytest.fixture(scope="module")
def dyn(rig_json) -> Dynamics:
    return Dynamics(rig_json)


def test_dynamics_match_the_rigid_model(dyn):
    # independent derivations: MuJoCo's tree reduced through the welds vs body
    # Jacobians by finite differences through the IK (mech/dynamics.py); both
    # move every body, the gimbal's yoke and fork on their own joints. Measured:
    # M ≤ 1.2e-3, g, h ≤ 2.7e-3 (the masses: B-rep vs mesh volumes, < 5e-3 a
    # body, tests/test_balance_parts.py); the lumped MJCF (yoke on the rod, fork
    # on the plate: no spin) was 12 % off in h at yaw −30°
    cases = [[[0] * 6, None], [TO.tolist(), [1, -2, 0.5, 3, -1, 2]], [[0, 0, 20, 0, 0, 0], [2] * 6],
             [[10, 5, 0, -10, 12, -30], [-2, 1, 0, 2, 1, -1]]]
    s = load_scene(meshes="render")
    mech = mech_model(s.meshes, s.catalog, s.rig)
    for pose, qd in cases:
        P = Platform(s.rig)
        P.solve(pose)
        js = RigidDynamics(P, mech).model(pose, qd)  # each pose solved from home, as the JS did
        m = dyn.model(np.array(pose, float), None if qd is None else np.array(qd, float))
        rel = lambda a, b: np.abs(a - np.array(b)).max() / np.abs(b).max()
        assert rel(m["M"], js["M"]) < 2e-3 and rel(m["g"], js["g"]) < 4e-3, pose
        assert rel(m["Jq"], js["Jq"]) < 1e-4, pose
        if qd is not None:
            assert rel(m["h"], js["h"]) < 4e-3, pose


def test_the_loops_close_after_any_jump_between_the_motion_space_extremes(dyn, motion_space_json):
    # a planner placed far away (a stream, then Go): Gauss–Newton from the last
    # configuration missed yaw −57.9° -> y +124 mm; from home it closes
    corners = [e["at"][k] for e in motion_space_json["extents"] for k in ("min", "max")]
    for a in corners:
        for b in corners:
            dyn.place(np.array(a, float))
            dyn.place(np.array(b, float))
            assert np.abs(dyn.d.qpos[dyn.passive_adr]).max() <= np.pi  # no turns piled up on a free joint


def test_minimum_jerk_rest_to_rest_peak_rate_at_mid_move():
    assert min_jerk(0) == (0, 0, 0) and min_jerk(1) == (1, 0, 0)
    assert min_jerk(0.5) == pytest.approx((0.5, 1.875, 0), abs=1e-12)


def _usage(dyn: Dynamics, plan) -> dict:
    """Independent check on a 10× finer time grid: q(t) by IK, rates by
    finite differences in time, torque M q̈ + h + g from the model, as shares
    of the planner's budget (speed ceiling; acceleration incl. F5 chatter; the crank acceleration cap, X68)."""
    K, B = 600, budget(dyn, RATE)
    dt = plan.T / K
    q, prev = [], dyn.place(FROM)[0]
    for j in range(K + 1):  # each leg on its home branch along the move
        prev = dyn.ik.solve(plan(j * dt), prev)
        q.append(prev)
    speed = torque = accel = 0.0
    for j in range(1, K):
        qd, qdd = (q[j + 1] - q[j - 1]) / (2 * dt), (q[j + 1] - 2 * q[j] + q[j - 1]) / dt ** 2
        m = dyn.model(plan(j * dt), qd)
        speed = max(speed, np.abs(qd).max() / B.w_max)
        accel = max(accel, np.abs(qdd).max() / B.a_crank)
        need = B.per_torque * np.abs(m["M"] @ qdd + m["h"] + m["g"]) + B.chatter * np.abs(qd)
        torque = max(torque, max(B.share(a, abs(w)) for a, w in zip(need, qd, strict=True)))
    return {"speed": speed, "torque": torque, "accel": accel}


def test_the_shortest_move_makes_a_drive_limit_just_bind(dyn):
    p = plan_move(dyn, RATE, FROM, TO, 1)
    u = _usage(dyn, p)
    worst = max(u.values())
    assert 0.95 < worst < 1.01, u
    assert p.binding is not None
    assert p.binding["kind"] == max(u, key=lambda k: u[k])  # the limit that binds is the one the fine grid finds at its ceiling
    assert plan_move(dyn, RATE, FROM, TO, 0.5).T == pytest.approx(2 * p.T, rel=1e-12)
    assert p(p.T) == pytest.approx(TO, abs=1e-12)
    assert plan_move(dyn, RATE, TO, TO, 1).T == 0


@pytest.fixture
def quiet():
    """USB without its rare hiccups, as the chatter budget is measured (host/delivery.py)."""
    with quiet_usb():
        yield


def _live(rig: dict, seed: int = 4) -> tuple[Plant, Host, Runner]:
    """The machine with the live timing the budget's chatter is for (each
    drive's tick, the G474's timer, USB: host/plan.py delivery_spread): a draw
    of the drives' clocks the measurement held out (host/delivery.py SEEDS),
    its G474 timer at the phase the chatter was worst at."""
    assert seed not in SEEDS
    rng = np.random.default_rng(seed)
    clocks, tim = machine_clocks(rng)
    worst = max(json.loads(DELIVERY.read_text())["runs"], key=lambda p: p["max"])["phase"]
    tim = (tim[0], worst * FW_TICK)
    plant = Plant(None, clocks=clocks)
    machine, host = CMachine(plant=plant, seed=seed, tim=tim, usb=True, jitter=STEADY).boot(), Host(rig, RATE)
    machine.calibrate_host(host)
    run = Runner(host, machine)
    run.advance(plant.t + REST)  # each drive's tick fit locked first, as the chatter was measured (host/delivery.py REST): a move in the
    # G474's first ~0.3 s after boot, its drives still acquiring (an unlocked drive's F5 every FW_UNLOCKED_EVERY ticks), saturates
    # (measured 12-01, seed 4: load 1.0 at rest 0, 0.90 at 0.1 s, 0.70 from 0.25 s on; the budget is for the locked delivery)
    return plant, host, run


def test_a_full_speed_move_runs_on_the_machine_without_saturating(dyn, rig_json, quiet):
    # with the even-step chatter T was 0.163 s and five drives saturated (load 1.0).
    # The plan is chatter-bound (on the timer's budget, at its binding instant the
    # trajectory needed 3 % of the ceiling, the budgeted chatter 77 %: the worst of
    # 48 held sweeps).
    # Measured 0.70 on this held-out clock draw, T 0.156 s (the G474 locked to
    # each drive's tick, fw_send.c; on the timer's budget T was 0.400 s
    # and the load 0.603: a min-jerk move holds its peak speed only briefly)
    p = plan_move(dyn, RATE, FROM, TO, 1)
    plant, host, run = _live(rig_json)
    host.mode = Follow(p, p.T)
    plant.take_load()  # (the rest's are not the move's)
    run.advance(plant.t + p.T + 0.25)
    assert plant.take_load().max() < TORQUE_SHARE  # the peak drive load over the move (the move binds at the crank acceleration cap,
    # X68, since 11-30: below the torque share; before the cap, 0.70 on this clock draw)
    assert np.abs(plant.pose()[:3] - held(TO)[:3]).max() < SAG_TOL  # settled (less gravity's sag: tests/built.py held)


def _stream_run(dyn_rig, target, seconds=2.0, start=None, w_from=0.0) -> dict:
    """The filter's own motion, read through the joint-space budget it enforces:
    every crank rate within W and every drive's catch-up peak within its room —
    exactly for the budget it last evaluated (worst), and within the refresh
    lag for the budget at the pose itself (true; every 4th tick)."""
    b, truth = StreamBudget(Dynamics(dyn_rig), RATE), StreamBudget(Dynamics(dyn_rig), RATE)
    used = []
    at = b.at
    b.at = lambda pose: used.append(at(pose)) or used[-1]
    f = StreamFilter(b)
    if start:
        f.reset(*start)
    f.set(target)
    dt = 1 / RATE
    x, v = f.at(0), (np.zeros(6) if not start else np.array(start[1], float))
    worst_w = worst_a = true_w = true_a = over = worst_c = 0.0
    share = lambda M, u, cap: float(np.max(np.abs(M @ u) / cap))
    for j in range(1, int(seconds * RATE) + 1):
        y = f.at(j * dt)
        w = (y - x) / dt
        acc = (w - v) / dt
        here = truth.at(y) if j % 4 == 0 else None
        if j * dt >= w_from:
            worst_w = max(worst_w, share(used[-1].J, w, b.W))
            true_w = max(true_w, share(here.J, w, b.W)) if here else true_w
        worst_a = max(worst_a, float(np.max(used[-1].peak(acc) / used[-1].room)))
        worst_c = max(worst_c, share(used[-1].J, acc, b.a_crank))  # the crank's cap (X68, Budget.a_crank)
        true_a = max(true_a, float(np.max(here.peak(acc) / here.room))) if here else true_a
        over = max(over, float(np.max(np.sign(target) * (y - target))))
        x, v = y, w
    return {"x": x, "worst_w": worst_w, "worst_a": worst_a, "worst_c": worst_c, "true_w": true_w, "true_a": true_a, "over": over}


@pytest.mark.parametrize("target", [[30, 0, 0, 0, 0, 0], [0, 0, 0, 15, 0, 0], [20, -15, 10, 6, -4, 12]])
def test_the_stream_filter_reaches_targets_inside_the_joint_space_budget(rig_json, target):
    r = _stream_run(rig_json, np.array(target, float))
    assert r["worst_w"] <= 1 + 1e-9 and r["worst_a"] <= 1 + 1e-6, r
    assert r["true_w"] < 1.03 and r["true_a"] < 1.03, r
    assert r["over"] < 0.01 and np.abs(r["x"] - target).max() < 1e-3, r


def test_one_axis_alone_gets_the_whole_budget(rig_json):
    """Uniform scaling gives a single axis the whole of what binds: the speed ceiling W, or (X76, since the stream holds the X68 crank cap)
    the crank's acceleration cap, which a 30 mm z step reaches before W (0.80 of W)."""
    r = _stream_run(rig_json, np.array([0, 0, 30, 0, 0, 0.0]))
    assert max(r["worst_w"], r["worst_c"]) > 0.99, r


def test_the_catch_up_is_the_drives_own(dyn):
    # six fitted drives (plant/servo.py, F5 at the host's acc) on the legs'
    # coupled inertia at an off-center pose, the reference stepping to a
    # constant acceleration: α_cmd over time is catch_up's H(t)·α_ss
    pose = [20, 20, 30, 10, -10, 15]
    B = budget(dyn, RATE)
    Jr = B.per_torque * dyn.model(pose)["M"] / B.ratio
    (V, y), (p, _) = catch_up(dyn.servo, Jr), load()
    H = np.einsum("ik,tk,jk->tij", V, y, V)
    for acc in ([300, -200, 150, 0, -250, 100], [1, 1, 1, 1, 1, 1]):
        acc, dt = np.array(acc, float), p["dt"]
        drives = [Servo(dict(p), td=0.0) for _ in acc]
        th, om, alpha = np.zeros(6), np.zeros(6), []
        for i in range(int(0.1 / dt)):  # three periods of the slowest mode
            t = i * dt
            for k, d in enumerate(drives):
                d.command(t, acc[k] * t * t / 2, 1e9, ACC)
            al = np.array([d.step(t, th[k], om[k]) for k, d in enumerate(drives)])
            alpha.append(al)
            om = om + np.linalg.solve(Jr, al) * dt
            th = th + om * dt
        want = np.abs(H @ (Jr @ acc)).max(axis=0)
        assert np.allclose(np.abs(alpha).max(axis=0), want, rtol=0.01), (np.abs(alpha).max(axis=0), want)


def test_taken_over_at_twice_the_ceiling_the_filter_brakes_inside_its_room(rig_json):
    b = StreamBudget(Dynamics(rig_json), RATE)
    local = b.at([0, 0, 5, 0, 0, 0])
    assert local is not None
    vz = 2 * b.W / np.abs(local.J[:, 2]).max()
    r = _stream_run(rig_json, np.array([0, 0, 40, 0, 0, 0.0]), 3.0,
                    ([0, 0, 5, 0, 0, 0], [0, 0, vz, 0, 0, 0]), w_from=0.3)
    assert r["worst_a"] <= 1 + 1e-6 and r["worst_w"] <= 1 + 1e-9, r
    assert abs(r["x"][2] - 40) < 1e-3


def test_a_fast_slider_stream_far_from_home_stays_inside_the_drive_ceiling(rig_json, quiet):
    # as on the control page: a planned move to the start, then the filter
    # takes over and one slider jumps every 250 ms. With the budget at home
    # the crank rates ran 1.28 W far out and the drives saturated (JS: 1.0)
    jumps = [[0, 25], [1, -15], [5, 20], [0, -25], [1, 15], [5, -20], [0, 25], [3, 12]]
    plant, host, run = _live(rig_json)
    motion = host.mode = Motion(rig_json, RATE)
    run.step()
    plan = motion.move(host.setpoint, TO, 1, run.next)
    t1 = plant.t + plan.T + 0.3
    cmd = TO.copy()
    for k, (axis, x) in enumerate(jumps):
        run.at(t1 + 0.25 * k, lambda _, axis=axis, x=x: (cmd.__setitem__(axis, x), motion.stream(cmd.copy())))
    run.advance(t1)
    plant.take_load()
    run.advance(t1 + 0.25 * len(jumps))
    while motion.filter.moving() and plant.t < t1 + 0.25 * len(jumps) + 3:  # the last jump, to rest
        run.advance(plant.t + 0.05)
    assert 0.3 < plant.take_load().max() < TORQUE_SHARE  # measured 0.72 (held-out clock draw; 0.34 on the timer's budget, W 3.3× lower)
    assert np.abs(host.setpoint - cmd).max() < 0.05


def test_motion_hands_over_takes_over_and_refuses_a_move_while_moving(rig_json):
    plant = Plant(None)
    host = Host(rig_json, RATE)
    motion = host.mode = Motion(rig_json, RATE)
    m = CMachine(plant=plant).boot()
    m.calibrate_host(host)
    run = Runner(host, m)
    run.step()
    plan = motion.move(host.setpoint, TO, 0.5, run.next)
    run.advance(plan.T / 2)
    with pytest.raises(ValueError, match="still moving"):
        motion.move(host.setpoint, FROM, 1, run.next)
    v = plan.rate(motion.t - motion.t0)
    motion.stream(host.setpoint)  # cut short: the filter takes over at the move's speed
    assert motion.plan is None and np.allclose(motion.filter.v, v)
    run.advance(run.t + 0.6)  # brakes, comes back to where it was cut, rests
    assert not motion.filter.moving()
    plan = motion.move(host.setpoint, FROM, 1, run.next)
    run.advance(run.t + plan.T + 0.05)  # the move ends: the filter holds its end
    assert motion.plan is None and np.abs(host.setpoint - FROM).max() < 1e-9


def test_a_settled_stream_filter_is_still_and_refreshes_no_budget(rig_json):
    """Floating point stalled it ULPs short of its target (v ~1e-13): never "still", so the budget
    was refreshed every REFRESH at rest (~125/s of host time after every stream)."""
    b = StreamBudget(Dynamics(rig_json), RATE)
    f = StreamFilter(b)
    f.set([3, -2, 4, 1, 0, 2])
    t = 0.0
    while t < 3.0:
        f.at(t)
        t += 1 / RATE
    calls, at = [], b.at
    b.at = lambda pose: calls.append(1) or at(pose)
    for _ in range(10 * RATE):
        f.at(t)
        t += 1 / RATE
    assert not calls and np.array_equal(f.x, f.target) and not f.v.any()


def test_the_budget_is_the_machines_ceiling_never_the_benches(dyn):
    """host/plan.py _power had a branch for a servo without the dq tables that used the bench supply P; a
    Dynamics never gives one, and a caller that did would plan on a ceiling the machine does not have."""
    from host.plan import _power

    servo, _ = load()
    with pytest.raises(ValueError, match="no dq ceiling"):
        _power(servo, 100.0)
    assert _power(dyn.servo, 2500 * 2 * np.pi / 60) > 0
