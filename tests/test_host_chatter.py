"""The chatter budget (host/plan.py) against the drives' α_cmd ripple on the
machine model (host/delivery.py: the C firmware on host/emu/cmachine.py): the live timing's is measured over
the G474's phases into web/assets/delivery.json, which must reproduce from the model and which the budget must
carry. Locked to each drive's tick (firmware/g474/core fw_send.c) the worst is the pattern's gap: the reference
held about the trajectory for the pattern's ticks, a peak of KV·KP·TICK·(PATTERN − F5N + 1)/2 per motor rad/s."""

import json

import numpy as np
import pytest

from balance.drive import TICK as DRIVE_TICK
from host.delivery import OUT, PHASES, RATE, SEEDS, _run
from host.dynamics import Dynamics
from host.fwcfg import const
from host.plan import budget


def test_the_budget_carries_the_live_timings_measured_chatter(rig_json):
    js = json.loads(OUT.read_text())
    assert len(js["runs"]) == PHASES * len(SEEDS)
    worst = max(js["runs"], key=lambda r: r["max"])
    assert _run((worst["seed"], round(worst["phase"] * PHASES)))["max"] == pytest.approx(worst["max"], rel=1e-9)
    dyn = Dynamics(rig_json)
    s, N = dyn.servo, dyn.drive["ratio"]
    peak = worst["max"]
    assert budget(dyn, RATE).chatter == pytest.approx(N * peak * s["kv"] * s["kp"] / js["kvkp"], rel=1e-12)
    hold = s["kv"] * s["kp"] * DRIVE_TICK * (const("PATTERN") - const("F5N") + 1) / 2  # the longest hold, centred (3 ticks of the 3-tick pattern)
    assert hold < peak < 1.4 * hold  # measured 1.30× (the plant's 0.1 ms steps, the loop's own response)
    assert np.isfinite(js["spread"]) and js["spread"] > 0
