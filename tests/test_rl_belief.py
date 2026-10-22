"""rl/belief.py: the encoder beliefs are each drive's latest 0x31 sample stamped by the tick (carried by the setpoint's
crank motion for encoder_x), through the linear FK less the zero error, rebuilt here drive by drive; lagged is the
setpoint ring as before."""

import json
from pathlib import Path

import numpy as np
import pytest

from rl.dr import DRSpec
from rl.drivekern import RING
from rl.env import PoseEnv
from rl.model import SI
from rl.wm.collect import Spread

LAW = json.loads((Path(__file__).parent / "rl_law.json").read_text())


def env(kind: str) -> PoseEnv:
    e = PoseEnv(3, LAW, dr=DRSpec(), seed=2, teacher=Spread(0.3, 0.6), action="cone", hold="foh", enc=False, belief=kind)
    e.reset(seed=2)
    return e


def test_lagged_reads_the_setpoint_ring():
    e = env("lagged")
    e.step(np.zeros((3, 6)))
    assert e.bel.cur is e.ring and e.bel.view(e) == LAW["belief_lag"]


@pytest.mark.parametrize("kind", ["encoder", "encoder_x"])
def test_the_encoder_belief_is_the_latest_sample_by_the_tick(kind):
    e = env(kind)
    lag = LAW["belief_lag"]
    held = {(b, k): (0.0, e.enc.quantize(e.q)[b, k]) for b in range(3) for k in range(6)}
    for _ in range(12):
        t0 = e.tick0.copy()
        e.step(np.zeros((3, 6)))
        samples = {(b, k): [(e.enc.ts[b, k, j], e.enc.quantize(e.enc.qs)[b, k, j]) for j in range(e.enc.K) if e.enc.rs[b, k, j] >= 0]
                   for b in range(3) for k in range(6)}
        for b in range(3):
            for j in range(e.per):
                tau = (t0[b] + j) * e.tick
                q = np.empty(6)
                for k in range(6):
                    t, qk = max([s for s in samples[b, k] if s[0] <= tau + 1e-12] or [held[b, k]], key=lambda s: s[0])
                    if kind == "encoder_x":
                        now = e.ring[b, int(np.floor((tau - lag) / e.tick + 1e-9)) % RING]
                        then = e.ring[b, int(np.floor((t - lag) / e.tick + 1e-9)) % RING]
                        qk = qk + e.jq[k] @ ((now - then) * SI)
                    q[k] = qk
                off = (e.jx @ q) / SI
                off[3:5] -= e.ep.level[b]
                np.testing.assert_allclose(e.bel.cur[b, (t0[b] + j) % RING], e.base + off, rtol=0, atol=1e-9)
        for key, s in samples.items():
            if s:
                held[key] = max(s, key=lambda x: x[0])
