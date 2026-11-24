"""The chatter budget (host/plan.py) against the drives' α_cmd ripple on the
machine model (host/delivery.py): lumped drives (every frame on its own
step) make the even-step band, KV·KP·ω/(2·rate); the live timing's is
measured over the G474's phases into web/assets/delivery.json, which must
reproduce from the model and which the budget must carry. Locked to each
drive's tick (host/fwsend.py) the worst is the pattern's gap: the reference
held two ticks about the trajectory, ±ω·TICK, a peak of KV·KP·TICK per
motor rad/s (1.6× the even step at 800 Hz; the timer design's was 6×)."""

import json

import numpy as np
import pytest

from balance.drive import TICK as DRIVE_TICK
from host import fwsend
from host.delivery import OUT, PHASES, RATE, SEEDS, _run, ripple
from host.dynamics import Dynamics
from host.plan import budget


def test_lumped_drives_chatter_as_even_steps(rig_json):
    s = Dynamics(rig_json).servo
    assert ripple(None, live=False, quant=None).max() == pytest.approx(s["kv"] * s["kp"] / (2 * RATE), rel=0.05)  # 112 vs 109.5


def test_the_budget_carries_the_live_timings_measured_chatter(rig_json):
    js = json.loads(OUT.read_text())
    assert len(js["runs"]) == PHASES * len(SEEDS)
    worst = max(js["runs"], key=lambda r: r["max"])
    assert _run((worst["seed"], round(worst["phase"] * PHASES)))["max"] == pytest.approx(worst["max"], rel=1e-9)
    dyn = Dynamics(rig_json)
    s, N = dyn.servo, dyn.drive["ratio"]
    peak = worst["max"]
    assert budget(dyn, RATE).chatter == pytest.approx(N * peak * s["kv"] * s["kp"] / js["kvkp"], rel=1e-12)
    hold = s["kv"] * s["kp"] * DRIVE_TICK * (fwsend.PATTERN - fwsend.F5N + 1) / 2  # the longest hold, centred (3 ticks of the 3-tick pattern): 261 per motor rad/s
    assert hold < peak < 1.4 * hold  # measured 1.30× (the plant's 0.1 ms steps, the loop's own response)
    assert np.isfinite(js["spread"]) and js["spread"] > 0
