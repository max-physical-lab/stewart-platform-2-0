"""balance/ctlkernel.py: Balancer.__call__ in numba against its numpy (`_call_py`), on random estimate sequences
for the default spec, the integral's band and speed gates on (40 mm, 60 mm/s), and the guard off: every pose
and the state after it (a, ie, w) bit for bit where the kernel follows Accelerate's sums (source/platform.py),
else within a few ulp. Each branch is reached and counted: the guard's vc ≤ 0 and its shortfall > 0, the
tilt cap, the integral run and held, no estimate (levelling: the Python's), a load that stays (balance/load.py) in the
estimate: added to the bias the integral's state, the tilt and the guard read."""

import numpy as np

from balance.control import Balancer, ControlSpec
from source.platform import mirrors_accelerate

ULP = 0 if mirrors_accelerate() else 8
PIVOT = (0.0, 0.0, 60.0)


def _h(v) -> float:
    return float(np.hypot(v[0], v[1]))


def _same(got, ref):
    if ULP == 0:
        assert got.tobytes() == ref.tobytes()
    else:
        assert np.all(np.abs(got - ref) <= ULP * np.finfo(float).eps * (np.abs(ref).max() + 1.0))


def _run(spec: ControlSpec, seed: int, n: int = 9000) -> dict:
    rng, hits = np.random.default_rng(seed), dict.fromkeys(("away", "short", "cap", "integrated", "held", "lost", "loaded"), 0)  # (short: > 0)
    new, ref = Balancer(0.4, PIVOT, spec), Balancer(0.4, PIVOT, spec)
    t, pos, vel = 0.0, rng.uniform(-80, 80, 2), np.zeros(2)
    for i in range(n):
        t += rng.choice([1.25e-3, 1.25e-3, 2.5e-3, 0.0])
        if i % 1500 == 0:  # a new disturbance: the ball thrown somewhere, rolling
            pos, vel = rng.uniform(-120, 120, 2), rng.normal(size=2) * rng.choice([5.0, 80.0, 600.0])
        pos = pos + vel * 1.25e-3 + rng.normal(size=2) * 0.02  # the ball under the balancer's own tilt (closed loop)
        vel = vel + ref.a * 1.25e-3 + rng.normal(size=2) * 2
        lost = i % 997 < 30
        est: dict = {"ok": False} if lost else {"ok": True, "pos": pos.copy(), "vel": vel.copy(),
                                          "bias": rng.normal(size=2) * 20, "sigma": 0.5, "seen": t}
        if not lost and i % 3 == 0:  # a load the balancer adds to the bias (host/modes.py Balance.pose)
            est["load"] = rng.normal(size=2) * 400
            hits["loaded"] += 1
        if not lost:  # which branches this call takes (the reference's state: the same as the kernel's)
            e = est["pos"] - ref.r
            u = e / max(_h(e), 1e-300)
            vc, b = float(-est["vel"] @ u), spec.guard * ref.a_cap
            if spec.guard > 0 and vc <= 0:
                hits["away"] += 1
            elif spec.guard > 0:  # closing: braking needed past what is left (Balancer._guard's shortfall)
                t_r = max(0.0, b - float((ref.a + est["bias"] + est.get("load", 0.0)) @ u)) / ref.w_cap
                hits["short"] += vc ** 2 / (2 * b) + vc * t_r / 2 - (_h(e) + spec.allow) > 0
            gate = _h(e) < spec.i_band and _h(est["vel"]) < spec.i_speed
            hits["integrated" if gate and _h(ref.a) < ref.a_cap * 0.999 else "held"] += 1
        hits["lost"] += lost
        got, want = new(t, est), ref._call_py(t, est)
        _same(got, want)
        for k in ("a", "ie", "w", "hold"):
            _same(np.asarray(getattr(new, k)), np.asarray(getattr(ref, k)))
        hits["cap"] += bool(_h(ref.a) >= ref.a_cap * 0.999)
    return hits


def test_the_kernels_balancer_is_numpys():
    for spec, seed in ((ControlSpec(), 1), (ControlSpec(i_band=40.0, i_speed=60.0), 2), (ControlSpec(guard=0.0), 3),
                       (ControlSpec(i_band=40.0, i_speed=60.0, i_dwell=0.05), 4)):
        hits = _run(spec, seed)
        assert hits["cap"] > 50 and hits["integrated"] > 50 and hits["held"] > 50 and hits["lost"] > 50 and hits["loaded"] > 50, (spec, hits)
        assert spec.guard == 0 or (hits["away"] > 50 and hits["short"] > 50), (spec, hits)


def test_the_integral_waits_i_dwell_after_the_gate_opens_and_starts_over_when_it_closes():
    spec = ControlSpec(i_band=40.0, i_speed=60.0, i_dwell=0.1)
    b = Balancer(0.4, PIVOT, spec)
    still = {"ok": True, "pos": np.array([20.0, 0.0]), "vel": np.zeros(2), "bias": np.zeros(2), "sigma": 0.5, "seen": 0.0}
    b(0.0, still)
    for i in range(1, 80):
        b(i * 1e-3, still)
    assert b.ie[0] == 0 and abs(b.hold - 0.079) < 1e-9  # 79 ms open: nothing integrated yet
    for i in range(80, 130):
        b(i * 1e-3, still)
    assert b.ie[0] > 0
    b(0.130, {**still, "vel": np.array([200.0, 0.0])})  # too fast: the gate shuts, the wait starts over
    assert b.hold == 0
    ie = b.ie[0]
    for i in range(131, 180):
        b(i * 1e-3, still)
    assert b.ie[0] == ie  # 49 ms open again


def test_antiwindup_follows_the_executed_tilt_and_stops_pushing_into_the_clip():
    """Balancer.executed (spec.antiwindup): a becomes the executed tilt's acceleration and w loses exactly its part
    along the cut (commanded − executed) when it pushes into it; the tilt asked for changes nothing; off: a no-op."""
    from dataclasses import replace

    from balance.control import tilt_for

    k, c, a0, w0 = 0.4, np.array([0.0, 0.0, 72.87]), np.array([1200.0, 300.0]), np.array([5000.0, -2000.0])
    bal = Balancer(k, c, replace(ControlSpec(), antiwindup=True))
    bal.a, bal.w = a0.copy(), w0.copy()
    roll, pitch = tilt_for(a0, k, bal.spec.tilt_max)
    bal.executed(roll, pitch)  # nothing clipped
    np.testing.assert_array_equal(bal.a, a0)
    np.testing.assert_array_equal(bal.w, w0)
    bal.executed(roll, 0.6 * pitch)  # the shield cut the pitch
    np.testing.assert_allclose(tilt_for(bal.a, k, bal.spec.tilt_max), [roll, 0.6 * pitch], atol=1e-9)
    u = (a0 - bal.a) / np.hypot(*(a0 - bal.a))
    assert w0 @ u > 0  # it pushed into the cut ...
    np.testing.assert_allclose(bal.w, w0 - (w0 @ u) * u, atol=1e-9)  # ... and no longer does; the rest of w stays
    off = Balancer(k, c, ControlSpec())
    off.a = a0.copy()
    off.executed(roll, 0.0)
    np.testing.assert_array_equal(off.a, a0)
