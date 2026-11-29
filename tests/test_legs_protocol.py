"""The identification protocol (host/analysis/protocol.py) and the coherence-gated FRF (host/analysis/frf.py)."""

import json

import numpy as np
import pytest

from host import tape
from host.analysis import frf, protocol
from host.crankplan import parse_start
from host.refused import Refused

REAL = "tests/fixtures/legs_realrun.jsonl.gz"
HOME = np.full(6, protocol.HOME)


@pytest.mark.parametrize("name, n", [("p1_chirp_lin", 8001), ("p2_chirp_log_holdout", 6001), ("p3_steps", 1223)])
def test_each_trajectory_rests_at_home_and_keeps_its_speed(name, n):
    x, vmax = protocol.PROTOCOL[name]
    assert len(x) == n and x[0] == protocol.HOME and x[-1] == protocol.HOME  # (the numbers of the bench's first protocol files)
    # the sampled speed: <= vmax (a chirp's fade-in/out slope adds at most A/ramp to the sweep's own: within 0.1 %)
    assert np.abs(np.diff(x)).max() / protocol.DT <= vmax * 1.001
    assert x.min() > 0.0 and x.max() < 100.0


# FINDING (P1.14b2 step 5, the cap of host/accel_bound.py: 5,000 deg/s² at the crank): these two identification trajectories, as the protocol
# writes them, are over the cap (the chirp at its top frequency: 5,414 deg/s²; the steps' slew: 40,000). The admission refuses them, and says where.
# Reshaping them under the cap is the identification step's work (docs/unify-plan/16, P3); until then they cannot run on the real machine.
OVER_CAP = {"p1_chirp_lin", "p3_steps"}


@pytest.mark.parametrize("name", list(protocol.PROTOCOL))
def test_the_admission_takes_each_trajectory_or_names_its_acceleration(name):
    tr = protocol.trajectories()[name]
    if name in OVER_CAP:
        with pytest.raises(Refused, match="acceleration"):
            parse_start({"mode": "traj", "traj": tr["traj"], "dt": tr["dt"], "peak": 600}, HOME)
        return
    st = parse_start({"mode": "traj", "traj": tr["traj"], "dt": tr["dt"], "peak": 600}, HOME)  # (starts at home, in range, under RUN_PEAK)
    assert st.traj is not None and st.traj.shape == (len(tr["traj"]), 6)


def test_the_steps_reach_their_levels_and_the_chirp_is_swept():
    x, _ = protocol.PROTOCOL["p3_steps"]
    assert {round(float(v), 6) for v in x} >= {19.0, 13.0, 26.0, 6.0, 36.0, 11.0, 16.0}
    p1, _ = protocol.PROTOCOL["p1_chirp_lin"]
    zc = np.flatnonzero(np.diff(np.sign(p1 - protocol.HOME)) != 0)  # zero crossings: ~2 f per second, f from 0.2 to 15 Hz
    assert 550 < len(zc) < 700  # 40 s x mean 7.6 Hz x 2 = 608


def test_the_cli_writes_name_dt_traj(tmp_path, capsys):
    assert protocol.main([str(tmp_path / "out")]) == 0
    for name in protocol.PROTOCOL:
        d = json.loads((tmp_path / "out" / f"{name}.json").read_text())
        assert set(d) == {"name", "dt", "traj"} and d["name"] == name and d["dt"] == 0.005 and np.array(d["traj"]).shape[1] == 6
    assert "p1_chirp_lin" in capsys.readouterr().out


def test_frf_of_a_delayed_chirp_is_the_delay_where_it_is_coherent():
    x, _ = protocol.PROTOCOL["p2_chirp_log_holdout"]
    th = np.tile(x[:, None], (1, 6))
    t = np.arange(len(x)) * protocol.DT
    rng = np.random.default_rng(0)
    read = np.stack([np.interp(t - 0.0127, t, th[:, i]) + rng.normal(0, 0.01, len(t)) for i in range(6)], 1)
    r = frf.frf(t, th, read)
    assert set(r) == {"f", "mag", "phase_deg", "delay_ms", "coh", "n_bins", "n_pass"} and r["n_bins"] == 256
    assert 10 < r["n_pass"] < 60 and min(r["coh"]) >= 0.9 and max(r["f"]) <= 10.5  # (the 0.5-10 Hz sweep: nothing is reported above it)
    mid = [(m, d) for f, m, d in zip(r["f"], r["mag"], r["delay_ms"]) if 1.0 < f < 8.0]
    assert mid and all(abs(m - 1.0) < 0.05 and abs(d - 12.7) < 1.0 for m, d in mid)


def test_frf_of_the_real_smooth_run_reports_only_its_low_band():
    r = frf.of_recording(tape.read(REAL))
    assert 3 <= r["n_pass"] < 12 and max(r["f"]) < 3.0 and min(r["coh"]) >= 0.9  # no energy above ~2 Hz: nothing else is reported
    assert all(0.9 < m < 1.1 and 5.0 < d < 20.0 for m, d in zip(r["mag"], r["delay_ms"]))
    assert frf.of_recording(tape.read(REAL), coh_min=1.01)["n_pass"] == 0
    assert "no response to report" in frf.table(frf.of_recording(tape.read(REAL), coh_min=1.01))[-1]


def test_frf_needs_enough_samples():
    t = np.arange(100) * 0.005
    with pytest.raises(ValueError, match="at least 512"):
        frf.frf(t, np.zeros((100, 6)), np.zeros((100, 6)))
