"""The chatter budget (host/plan.py) against the drives' α_cmd ripple on the
machine model (host/delivery.py): lumped drives (every frame on its own
step) make the even-step band, KV·KP·ω/(2·rate); the live timing's is
measured over the G474's phases into web/assets/delivery.json, which must
reproduce from the model and which the budget must carry."""

import json

import numpy as np
import pytest

from host.delivery import OUT, PHASES, RATE, _phase, ripple
from host.dynamics import Dynamics
from host.plan import budget


def test_lumped_drives_chatter_as_even_steps(rig_json):
    s = Dynamics(rig_json).servo
    assert ripple(None, live=False).max() == pytest.approx(s["kv"] * s["kp"] / (2 * RATE), rel=0.05)  # 112 vs 109.5


def test_the_budget_carries_the_live_timings_measured_chatter(rig_json):
    js = json.loads(OUT.read_text())
    assert len(js["phases"]) == PHASES
    assert _phase(0)["max"] == pytest.approx(js["phases"][0]["max"], rel=1e-9)  # it reproduces from the model
    dyn = Dynamics(rig_json)
    s, N = dyn.servo, dyn.drive["ratio"]
    peak = max(p["max"] for p in js["phases"])
    assert budget(dyn, RATE).chatter == pytest.approx(N * peak * s["kv"] * s["kp"] / js["kvkp"], rel=1e-12)
    assert peak > 3 * s["kv"] * s["kp"] / (2 * RATE)  # the even-step budget would hold a third of it
    assert np.isfinite(js["spread"]) and js["spread"] > 0
