"""control/balancer.py Balancer: whatever the estimate does, the tilt it streams stays within the cap, the rate and the
acceleration bounds (by construction, not by a clamp at the end); and the loop it closes on a noisy camera is quiet, settles
and holds (an ideal ball and plate, the real filter)."""

import numpy as np
import pytest
from numpy.typing import NDArray

from control.balancer import KF_TUNABLE, TUNABLE, Balancer, ControlSpec, at_rest, gains, trial_overrides
from core.angle import DEG
from core.units import G_MM

K_BALL, PIVOT = 0.4, (0.0, 0.0, 60.0)
RATE = (
    G_MM / (1 + K_BALL) * 66.0 * DEG
)  # mm/s³: a rate bound to shape the law with (a bound law takes its own from the crank)
# ticks: regular, skipped, catch-up, and stalls longer than the shaper's 1/ω
TICKS, SHARE = [0.0012, 0.0013, 0.0025, 0.00025, 0.03, 0.12], [0.44, 0.44, 0.05, 0.05, 0.015, 0.005]


@pytest.mark.parametrize("w", [3.0, 15.0, 60.0])
def test_the_lqr_closes_a_stable_loop(w: float) -> None:
    spec = ControlSpec()
    A = np.array([[0, 1, 0, 0], [0, 0, 0, 1], [0, 0, -w, 0], [0, 0, w, -w]], float)
    B = np.array([0, 0, w, 0.0])
    assert np.real(np.linalg.eigvals(A - np.outer(B, gains(spec, w)))).max() < 0


def test_a_law_neither_bound_nor_shaped_does_not_run() -> None:
    with pytest.raises(RuntimeError, match="not bound"):
        Balancer(K_BALL, PIVOT, 12.0)(0.0, {"ok": False})
    for bad in (0.0, 90.0, float("nan")):
        with pytest.raises(ValueError, match="cone"):
            Balancer(K_BALL, PIVOT, bad)


def adversarial(cone: float, seed: int) -> tuple[Balancer, NDArray[np.float64], NDArray[np.float64]]:
    """The law under estimates that jump every camera frame (±100 mm, ±800 mm/s, ±600 mm/s²), losses, and target changes."""
    rng = np.random.default_rng(seed)
    law = Balancer(K_BALL, PIVOT, cone)
    law.shape(15.0, RATE)
    t, frame = 0.0, 0.0
    est: dict[str, object] = {"ok": False}
    ts: list[float] = []
    aa: list[NDArray[np.float64]] = []
    for _ in range(6000):
        t += float(rng.choice(TICKS, p=SHARE))
        if t >= frame:
            frame = t + 1 / 120
            ok = rng.random() > 0.03
            est = {
                "ok": ok,
                "pos": rng.uniform(-100, 100, 2),
                "vel": rng.uniform(-800, 800, 2),
                "bias": rng.uniform(-600, 600, 2),
            }
            if rng.random() < 0.02:
                law.set_target(rng.uniform(-70, 70, 2))
        law(t, est)
        ts.append(t)
        aa.append(law.a.copy())
    return law, np.array(ts), np.array(aa)


@pytest.mark.parametrize("cone", [3.0, 12.0, 23.2])
def test_whatever_the_estimate_does_the_command_stays_within_its_bounds(cone: float) -> None:
    for seed in range(3):
        law, ts, a = adversarial(cone, seed)
        dt = np.diff(ts)
        v = np.diff(a, axis=0) / dt[:, None]
        acc = np.linalg.norm(np.diff(v, axis=0), axis=1) / (
            (dt[1:] + dt[:-1]) / 2
        )  # as host/safety/accel.py guard_reading
        regular = (dt[1:] <= 1 / law.omega) & (dt[:-1] <= 1 / law.omega)
        assert np.linalg.norm(a, axis=1).max() <= law.a_cap * (1 + 1e-12)
        assert np.linalg.norm(v, axis=1).max() <= law.w_cap * (1 + 1e-9)
        assert acc[regular].max() <= 2 * law.omega * law.w_cap * (1 + 1e-9)
        assert acc.max() <= 4 * law.omega * law.w_cap * (1 + 1e-9)
        assert acc.max() > law.omega * law.w_cap  # the walk gets near the bound: a test that can fail


@pytest.mark.parametrize(
    ("speed", "lean", "rest_lean", "off"),
    [(0.0, 0.0, 120.0, 5.0), (0.0, 200.0, 120.0, 0.0), (40.0, 200.0, 120.0, 5.0), (0.0, 0.0, 0.0, 0.0)],
    ids=["a free ball, level plate: chased", "held under a lean: left", "rolling: chased", "no lean asked: left"],
)
def test_the_rest_zone_takes_the_error_only_from_a_ball_friction_holds(
    speed: float, lean: float, rest_lean: float, off: float
) -> None:
    spec = ControlSpec(rest=8.0, rest_lean=rest_lean)
    e = at_rest(np.array([5.0, 0.0]), np.array([speed, 0.0]), np.array([0.0, lean]), spec)
    assert np.hypot(*e) == pytest.approx(off)


def test_a_trial_may_set_the_law_and_the_estimator_and_nothing_else() -> None:
    assert trial_overrides("rest=0,bias_walk=100") == {"rest": 0.0, "bias_walk": 100.0}
    assert trial_overrides("bias_max=900,roll_max=0") == {"bias_max": 900.0, "roll_max": 0.0}
    assert not set(TUNABLE) & set(KF_TUNABLE)
    for bad in ("tilt_max=5", "slew=60", "omega=15", "share=1", "meas_mm=1", "bias_walk=0"):
        with pytest.raises(ValueError):
            trial_overrides(bad)
