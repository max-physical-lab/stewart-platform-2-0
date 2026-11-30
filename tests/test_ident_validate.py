"""ident/validate.py: the dossier's files, the metrics on a log with no estimate yet, and (slow) the whole command on a
simulated machine with a hidden drive: the refit sim must agree with it metric by metric (docs/bringup.md §6)."""

import os
import subprocess
import sys

import numpy as np
import pytest

from ident import suite
from host.cal.calibrate import Cal
from ident.dossier import Dossier


def test_a_dossier_round_trips_its_balance_logs_and_cal(tmp_path):
    d = Dossier(tmp_path)
    t = np.arange(0, 1, 0.01)
    d.put_balance("offset", {"t": t, "est_pos": np.c_[t, -t], "cmd": np.zeros((len(t), 6))})
    d.put_cal(Cal(np.arange(6) * 0.01, np.eye(6), 5))
    cal = d.cal()
    assert np.allclose(d.balance("offset")["pos"][:, 1], -t) and cal is not None and cal.n == 5
    assert Dossier(tmp_path / "other").cal() is None


def test_balance_metrics_skip_the_frames_before_the_first_estimate():
    t = np.arange(0, 3, 0.005)
    pos = np.c_[20 * np.exp(-t / 0.3), np.zeros_like(t)]
    pos[:20] = np.nan  # the filter has no value until the first frame
    log = {"t": t, "pos": pos, "cmd": np.zeros((len(t), 6))}
    m = suite.balance_metrics(log)
    assert np.isfinite(list(m.values())).all() and "hop" not in m and m["max_r"] == pytest.approx(20 * np.exp(-0.1 / 0.3), rel=0.05)


@pytest.mark.slow
def test_the_command_passes_on_a_machine_with_a_hidden_drive(tmp_path):
    """Heavy (≈ 14 plants): `sh tools/lane.sh 8 uv run pytest tests/test_ident_validate.py`."""
    r = subprocess.run([sys.executable, "-m", "ident.validate", "--selftest", "--out", str(tmp_path)], capture_output=True, text=True,
                       env={**os.environ, "SP2_WORKERS": os.environ.get("SP2_WORKERS", "4")})
    assert r.returncode == 0, r.stdout[-3000:] + r.stderr[-1000:]
