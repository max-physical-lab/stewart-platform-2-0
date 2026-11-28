"""motion/: any motion becomes one θ path whose only limit is the speed cap — waypoints reached exactly, paths slowed (never
reshaped) to the cap, a lead-in from where the legs are, continuous sources at rest at both ends, poses through the one IK."""

import json

import numpy as np

from balance.kin import CrankIK
from motion import shape, sources
from motion.__main__ import main
from motion.pose import PoseMap

DT, CAP = shape.DT, 250.0


def test_points_reach_every_target_together_under_the_cap():
    start, ts = np.full(6, 80.0), [np.full(6, 16.0), np.array([20, 30, 40, 50, 60, 70.0])]
    p = shape.points(start, ts, CAP, DT, dwell=0.5)
    assert np.allclose(p[0], start) and np.allclose(p[-1], ts[-1]) and shape.speed(p, DT) <= CAP
    assert (np.abs(p - ts[0]).max(1) < 1e-9).sum() >= 100  # it rests 0.5 s on the first target
    assert 0.9 * CAP <= shape.speed(p, DT)  # as fast as the cap allows


def test_cap_slows_a_path_without_reshaping_it_and_fit_also_speeds_one_up():
    t = np.arange(0, 2, DT)
    fast = 16 + 40 * np.sin(2 * np.pi * 3 * t)[:, None] * np.ones(6)  # 754 deg/s
    slow, k = shape.cap(fast, DT, CAP)
    assert k > 3 and shape.speed(slow, DT) <= CAP and np.isclose(slow[0], fast[0]).all() and np.isclose(slow[-1], fast[-1]).all()
    assert abs(slow.max() - fast.max()) < 0.1 and abs(slow.min() - fast.min()) < 0.1
    same, k1 = shape.cap(fast / 10 + 14.4, DT, CAP)
    assert k1 == 1.0 and same.shape == fast.shape
    tight, kf = shape.cap(fast / 10, DT, CAP, fit=True)
    assert kf < 1 and 0.95 * CAP <= shape.speed(tight, DT) <= CAP


def test_a_lead_in_starts_where_the_legs_are():
    body = 30 + sources.wave(10, DT, 10, 0.3)
    p = shape.lead_in(np.full(6, 80.0), body, CAP, DT)
    assert np.allclose(p[0], 80) and np.allclose(p[-len(body):], body) and shape.speed(p, DT) <= CAP


def test_sources_rest_at_both_ends_and_peak_at_amp():
    amp = np.array([5, 5, 10, 3, 3, 4.0])
    for x in (sources.wave(20, DT, amp, 0.3, mix=3, seed=1), sources.brown(20, DT, amp, 0.5, seed=2), sources.chirp(20, DT, amp, 0.1, 2)):
        assert np.abs(x[[0, -1]]).max() < 1e-9 and np.all(np.abs(x).max(0) <= amp + 1e-9) and np.abs(x).max(0)[2] > 0.5 * amp[2]


def test_poses_map_to_the_daemons_theta(rig_json):
    pm, ik = PoseMap(rig_json), CrankIK(rig_json)
    poses = np.array([[0, 0, 0, 0, 0, 0], [5, -3, 20, 2, -1, 4.0]])
    th = pm.theta(poses)
    assert np.allclose(th[0], 16.0, atol=1e-6)
    q = np.degrees(ik.solve(poses[1]))
    assert np.allclose(th[1], [16 - q[i] if i % 2 == 0 else 16 + q[i] for i in range(6)], atol=1e-4)


def test_the_cli_builds_a_capped_path_from_where_the_legs_are(tmp_path, capsys):
    out = tmp_path / "m.json"
    assert main(["points", "16", "40", "16", "--space", "theta", "--from", "80", "--vmax", "120", "--dry", "--out", str(out)]) == 0
    d = json.loads(out.read_text())
    p = np.array(d["theta"])
    assert np.allclose(p[0], 80) and np.allclose(p[-1], 16) and shape.speed(p, d["dt"]) <= 120
    assert "cap 120" in capsys.readouterr().out
