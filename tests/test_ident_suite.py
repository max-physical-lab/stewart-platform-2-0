"""ident/suite.py: the same script on two machines, the same metrics, a verdict per metric — and the metrics see a
drive that is not the one fitted (the point of the suite: a mismatch must show)."""

import json

import numpy as np
import pytest

from hw.params import drive
from hw.servo import load
from ident import sim, suite, validate
from host.sense.marker import MARKS


@pytest.fixture(scope="module")
def rig(rig_json):
    return rig_json


def metrics(rig, servo=None, name="fast"):
    pose_of_t, T = suite.scripted(name)
    w = sim.World(servo=servo, seed=1)
    run, marks, cam = sim.stream_marked(w, pose_of_t, T, MARKS)
    p, _ = load()
    return suite.script_metrics(run, marks, cam, pose_of_t, drive(rig, 1.28e-5)["ratio"], 0.9e-3, w.camera.latency)


def test_a_machine_agrees_with_itself_and_not_with_a_slower_drive(rig):
    p, _ = load()
    a, b = metrics(rig), metrics(rig)
    ok = suite.compare(a, b)
    assert all(v["ok"] for v in ok.values()) and a == b  # deterministic: the same run twice
    slow = metrics(rig, {"kp": p["kp"] * 0.6, "kv": p["kv"] * 0.6, "td": p["td"] + 3e-3})
    bad = suite.compare(slow, a)
    assert not bad["crank_rms_deg"]["ok"] and not bad["plate_rms_deg"]["ok"], {k: v["diff"] for k, v in bad.items()}


def test_a_case_limit_holds_for_its_case_only():
    sim, real = {"peak_tilt": 0.2}, {"peak_tilt": 0.65}
    assert suite.compare(sim, real, case="balance:level")["peak_tilt"]["ok"]
    assert not suite.compare(sim, real, case="balance:offset")["peak_tilt"]["ok"]
    assert not suite.compare(sim, {"peak_tilt": 0.75}, case="balance:level")["peak_tilt"]["ok"]


def test_balance_metrics_read_a_log():
    t = np.arange(0, 3, 0.005)
    pos = np.c_[20 * np.exp(-t / 0.3), np.zeros_like(t)]
    log = {"t": t, "pos": pos, "cmd": np.zeros((len(t), 6)), "gap": np.zeros(len(t))}
    m = suite.balance_metrics(log)
    assert m["max_r"] == pytest.approx(20.0) and 0.3 < m["settle"] < 0.6 and m["final_rms"] < 0.1
    assert json.dumps(suite.compare(m, m))  # serialisable verdicts


def test_a_perturbation_of_no_parameter_is_refused(monkeypatch):
    monkeypatch.setattr("sys.argv", ["validate", "--selftest", "--perturb", "J0=1.3"])
    with pytest.raises(SystemExit):
        validate.main()
