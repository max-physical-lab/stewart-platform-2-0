"""The shadow's engine (host/shadow/engine.py), driven in process: the "real" machine is a second shadow machine (the C firmware; no Live, no
emulator) whose TARGETs and STATUSes are encoded as the wire tap's records; the shadow replays them. Pull convergence, an
identical machine's residual, the reply barrier, a zero change, the zero's sign (docs/unify-plan/05 P2.4b)."""

from typing import Any, cast

import numpy as np
import pytest

from host.link import wire
from host.rate import RATE
from host.runner import Runner
from host.shadow import engine
from host.shadow import machine as shm
from host.shadow.engine import Shadow
from host.shadow.wiretap import DOWN, UP

SEED = 7


class Script:
    """The real host: crank angles (encoder frame) of plant time."""

    def __init__(self, f):
        self.f, self.rate = f, RATE

    def tick(self, t, status):
        return self.f(t)


def real_run(seconds, f, cal=None, seed=SEED, extra=()):
    """Records (t, dir, bytes) of a real run: a TARGET each tick, a STATUS after it; `extra`: (t, dir, msg) put in at t."""
    p, m = shm.build(np.random.default_rng(seed), cal=cal)
    r = Runner(cast(Any, Script(f)), m, None, link=None)  # a scripted host: rate and tick
    recs, seq, extra = [], 0, sorted(extra, key=lambda e: e[0])

    def tap(p):
        nonlocal seq
        t = p.t
        while extra and extra[0][0] <= t:
            _, d, msg = extra.pop(0)
            recs.append((t, d, wire.encode(msg)))
        recs.append((t, DOWN, wire.encode(wire.Target(t, f(t)))))
        seq = (seq + 1) % 65536
        recs.append((t, UP, wire.encode(wire.StatusMsg(seq, m.status()))))
    r.on_tick.append(tap)
    r.advance(p.t + seconds)
    return recs, m.status().now - p.t, (p, m)  # θ: the G474's clock less the link's


def replay(shadow, recs, theta, cal=None, every=0.05):
    out, i = [], 0
    while i < len(recs):
        t0 = recs[i][0]
        j = i
        while j < len(recs) and recs[j][0] < t0 + every:
            j += 1
        out.append(shadow.feed(None, recs[i:j], {"theta": theta, "cal": cal, "recent": {}}))
        i = j
    for _ in range(40):  # let it catch up to the last record
        out.append(shadow.feed(None, [], {"theta": theta, "cal": cal, "recent": {}}))
    return out


@pytest.fixture(autouse=True)
def _unhurried(monkeypatch):
    """A feed call simulates as far as its records reach: the live engine's wall budget (BUDGET, 35 ms a call) is for the hub's
    thread, and the C machine (RTF ~1.7) on a loaded box falls behind it and masks the windows these tests score (12-01)."""
    monkeypatch.setattr(engine, "BUDGET", 60.0)


def shadow(seed=SEED, cal=None, **o):
    return Shadow(None, cal, {"seed": seed, "nice": 0, **o})


def hold(q):
    return lambda t: np.asarray(q, float)


def test_pull_converges():
    q1 = np.radians([5, -4, 3, -2, 6, -5])
    recs, theta, _ = real_run(1.2, hold(q1), seed=SEED)
    sh = shadow(seed=SEED + 1)  # another machine: its own clocks, starting at pose 0
    replay(sh, [r for r in recs if r[0] >= 0.8], theta)  # the real one already there and still
    assert sh.anchors.last is not None
    err = shm.encoders(sh.p, sh.m) - q1
    assert np.abs(np.degrees(err)).max() <= 0.05


def test_identical_machine_residual_near_zero():
    """What is left on an identical machine is the readings' timing: no bias, and an rms under the motion's rms speed over half a
    host tick (12-01: 1.04e-4 rad, bias 2e-6, the bound 2.2e-4; the fixed 1e-4 it had failed by 4 %)."""
    amp, hz = np.radians(3), 1.5
    f = lambda t: amp * np.sin(2 * np.pi * hz * max(0.0, t - 0.5)) * np.ones(6)
    recs, theta, _ = real_run(3.0, f)
    blocks = replay(shadow(mode="free"), recs, theta)
    res = [b["res"] for b in blocks if b["res"]["rms"] is not None]
    timing = amp * 2 * np.pi * hz / np.sqrt(2) * 0.5 / RATE
    assert res and max(r["rms"] for r in res[1:] or res) < timing, (res[-1], timing)
    assert max(abs(r["bias"]) for r in res) < 0.1 * timing, res[-1]


def test_reply_barrier():
    q1 = np.zeros(6)
    refused = [(0.3, DOWN, wire.PowerCmd(901, "release")), (0.31, UP, wire.Reply(901, False, "busy"))]
    recs, theta, _ = real_run(0.6, hold(q1), extra=refused)
    sh = shadow()
    replay(sh, recs, theta)
    assert sh.m.status().state == "on" and sh.refused is None  # the refused release is not applied
    taken = [(0.3, DOWN, wire.PowerCmd(902, "release")), (0.31, UP, wire.Reply(902, True, ""))]
    recs, theta, _ = real_run(0.6, hold(q1), extra=taken)
    sh = shadow()
    replay(sh, recs, theta)
    assert sh.m.status().state != "on"  # the accepted one is


def test_zero_change_moves_nothing():
    recs, theta, _ = real_run(0.4, hold(np.zeros(6)))
    sh = shadow()
    replay(sh, recs, theta)
    before = sh.p.cranks()[0].copy()
    z = np.radians([1, -1, 2, 0, -2, 0.5])
    sh.feed(None, [], {"theta": theta, "cal": z, "recent": {}})
    assert np.allclose(sh.p.cranks()[0], before, atol=1e-6) and np.allclose(sh.m.zero, z)


def test_sign_of_zero():
    z = np.radians([1.0, -1.5, 2.0, -0.5, 1.2, -2.0])
    f = lambda t: np.radians(2) * np.sin(2 * np.pi * max(0.0, t - 0.5)) * np.ones(6)
    recs, theta, _ = real_run(2.6, f, cal=z)
    right = [b["res"]["rms"] for b in replay(shadow(cal=z, mode="free"), recs, theta, cal=z) if b["res"]["rms"]]
    wrong = [b["res"]["rms"] for b in replay(shadow(cal=-z, mode="free"), recs, theta, cal=-z) if b["res"]["rms"]]
    assert right and wrong and min(wrong) > 10 * max(right), (right, wrong)
