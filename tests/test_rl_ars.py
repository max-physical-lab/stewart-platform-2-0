"""rl/ars.py: the polish's parts (no simulation)."""

from types import SimpleNamespace

import numpy as np

from rl.ars import Batch, Tasks, calibrate, flat, scale, sets, unflat, update
from rl.disturb import FAMILIES, Levels, draw
from rl.frontier import BINS, HELD_OUT, evalset
from rl.policy import Actor


def _layers(rng, dims=(70, 16, 16, 6)):
    return [(rng.standard_normal((o, i)) * 0.3, rng.standard_normal(o) * 0.1) for i, o in zip(dims[:-1], dims[1:])]


def test_flat_roundtrip_and_scale():
    """θ covers only the last layers; unflat(flat) is the identity and leaves the earlier layers shared."""
    lay = _layers(np.random.default_rng(0))
    th = flat(lay, 2)
    assert len(th) == len(scale(lay, 2)) == 16 * 16 + 16 + 6 * 16 + 6
    back = unflat(lay, 2, th)
    assert back[0][0] is lay[0][0]
    for (W, b), (W2, b2) in zip(lay, back):
        assert np.array_equal(W, W2) and np.array_equal(b, b2)


def test_batch_plays_each_env_its_actor():
    """Env i acts as actors[ids[i] // n]: the same output as that actor alone; a finished env (id −1) as actor 0."""
    rng = np.random.default_rng(1)
    acts = [Actor(_layers(rng)) for _ in range(3)]
    env = SimpleNamespace(ids=np.array([0, 5, 6, 11, 12, -1, 3]))
    n = 4
    obs = rng.standard_normal((len(env.ids), 80))
    out = Batch(env, acts, n)(obs)
    for i, t in enumerate(env.ids):
        assert np.allclose(out[i], acts[max(t, 0) // n % 3](obs[i:i + 1])[0])


def test_update_moves_along_the_better_side():
    """One direction whose + side scores higher: θ moves along +δ by α·s·(r+ − r−)/σ_R; directions outside the top b do not count."""
    d = np.eye(3)
    rp, rm = np.array([2.0, 0.0, -5.0]), np.array([0.0, 0.0, -6.0])
    s = np.array([1.0, 2.0, 3.0])
    th = update(np.zeros(3), s, d, rp, rm, 2, 0.1)
    sd = np.array([2.0, 0.0, 0.0, 0.0]).std()
    assert np.allclose(th, [0.1 * 1.0 * 2.0 / (2 * sd), 0.0, 0.0])


def test_tasks_share_each_levels_draws():
    """Task t is level t % n with level (t % n)'s DR draws: a pair's two sides and every iteration play the same."""
    lv = draw(np.random.default_rng(2), 5, 0.5)
    srv = Tasks(lv, 3)
    assert len(srv.levels) == 15 and np.array_equal(srv.levels.d, np.tile(lv.d, 3))
    for t in range(15):
        assert srv.dr_rng(t).random() == srv.dr_rng(t % 5).random()
    srv.report([7, -1], [1.0, 0.0], [12.0, 3.0], [40.0, 9.0])
    assert srv.ret[7] == 40.0 and np.isnan(srv.ret).sum() == 14


def test_sets_are_disjoint_feasible_and_off_the_benchmark():
    rng = np.random.default_rng(3)
    lv: Levels = draw(rng, 20000, 0.5)
    mc = rng.uniform(-30, 120, len(lv))
    tr, ho = sets(lv, mc, 64, 64, np.random.default_rng(0))
    assert len(tr) == 64 and len(ho) == 64 and not set(tr) & set(ho)
    both = np.concatenate([tr, ho])
    assert (mc[both] >= 0).all() and not ((lv.family[both] >> FAMILIES.index(HELD_OUT)) & 1).any()
    assert not set(both) & set(evalset(lv, mc, 8, np.random.default_rng(7)).tolist())
    assert len(np.unique(np.digitize(mc[both], BINS))) == len(BINS) - 1  # every mc bin present


def test_calibrated_noise_moves_the_action_by_the_target():
    """calibrate: perturbations at the returned ν move the actor's action by the target RMS (boxes) on the states given."""
    import copy

    rng = np.random.default_rng(4)
    start = Actor(_layers(rng))
    th, s = flat(start.layers, 2), scale(start.layers, 2)

    def actor(t):
        a = copy.copy(start)
        a.layers = unflat(start.layers, 2, t)
        return a

    obs = rng.standard_normal((512, 70)) * 0.3
    nu = calibrate(actor, th, s, obs, 0.05)
    d = np.random.default_rng(9).standard_normal((16, len(th)))
    rms = np.sqrt(np.mean([(actor(th + nu * s * di)(obs) - start(obs)) ** 2 for di in d]))
    assert abs(rms / 0.05 - 1) < 0.15
