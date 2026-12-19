"""The acceleration formulas give the peaks of their profiles."""

import numpy as np
import pytest

from host.safety import accel


def test_the_formulas_are_the_profiles_peaks():
    assert accel.MIN_JERK_PEAK == pytest.approx(5.7735, abs=1e-4)
    t = np.linspace(0, 1, 200001)
    u2 = np.abs(60 * t * (1 - t) * (1 - 2 * t))  # host/rules/plan.py's u'' over τ
    assert accel.MIN_JERK_PEAK == pytest.approx(u2.max(), rel=1e-5)
    # a cosine arrive of 90 deg at 600 deg/s: its duration is far·π/(2·peak), its peak acceleration 2·peak²/far
    dur = 90 * np.pi / (2 * 600)
    assert accel.cosine_peak_accel(90, dur, 0.5) == pytest.approx(2 * 600**2 / 90, rel=1e-9)
