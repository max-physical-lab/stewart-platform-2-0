"""The chatter budget (host/rules/plan.py) against the drives' α_cmd ripple on the
machine model (host/session/delivery.py: the C firmware on host/emu/cmachine.py): the live timing's is measured over
the G474's phases into delivery JSON (generated in web/assets/), which must reproduce from the model and which the budget must
carry. Locked to each drive's tick (firmware/g474/core fw_send.c) the worst is the pattern's gap: the reference
held about the trajectory for the pattern's ticks, a peak of KV·KP·DRIVE_TICK·(PATTERN − F5N + 1)/2 per motor rad/s at least."""

import json

import numpy as np
import pytest

from hwc.motor.emu.drive import DRIVE_TICK
from host.session.delivery import OUT, PHASES, RATE_INT, SEEDS, run_one
from host.rules.dynamics import Dynamics
from hwc.motor.fwcfg import const
from host.rules.plan import budget


def test_the_budget_carries_the_live_timings_measured_chatter(rig_json):
    js = json.loads(OUT.read_text())
    assert len(js["runs"]) == PHASES * len(SEEDS)
    worst = max(js["runs"], key=lambda r: r["max"])
    # the table is one sample of a band: the power-up gap is drawn from the enabled time (#576), so the same run gives 326.5 (the table, 12:00), 327.9 and
    # 319.2 on three codes of 12-12 (tests/test_delivery_version.py: VERSION kept); the reproduction is held to the band, the budget to the table exactly (#614)
    assert run_one((worst["seed"], round(worst["phase"] * PHASES)))["max"] == pytest.approx(worst["max"], rel=0.05)
    dyn = Dynamics(rig_json)
    s, N = dyn.servo, dyn.drive["ratio"]
    peak = worst["max"]
    assert budget(dyn, RATE_INT).chatter == pytest.approx(N * peak * s["kv"] * s["kp"] / js["kvkp"], rel=1e-12)
    hold = (
        s["kv"] * s["kp"] * DRIVE_TICK * (const("PATTERN") - const("F5N") + 1) / 2
    )  # the longest hold, centred (3 ticks of the 3-tick pattern)
    # measured 11-30 on the C firmware with the drives' reply jitter: typical 1.75× the pattern's hold (the reference's own beats), the worst
    # phases 2.7× (a rare F5 held behind a read's reply on a busy bus reaches its drive a tick late: a 4-then-2 hold)
    assert hold < peak < 3 * hold
    assert np.isfinite(js["spread"]) and js["spread"] > 0
