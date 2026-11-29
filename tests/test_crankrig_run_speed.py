"""The crank rig's run delivers what was asked: a short run is not time-warped. A 250 °/s roundtrip of 0.302 s (the Master's real run, 2026-11-29)
ran 0.69 s with its peak at 0.76 of the asked speed, because the run began at rate 0 and eased in over EASE 0.8 s. A run now begins at full
rate; the ease stays for a pause or a resume (host/scriptrun.py)."""

from __future__ import annotations

import numpy as np
import pytest

from host.admit import parse_start, size_run
from host.scriptrun import ScriptRun

TH0 = np.full(6, 16.0)
PEAK = 200.0  # deg/s: 2·peak²/far under the 5,000 deg/s² cap at this duration (accel_bound)  # deg/s
DUR = 0.302  # s: the run's duration at that peak (a roundtrip covers A = peak·dur/π, and its peak is A·π/dur)


def _run(tmp_path, mode="roundtrip", peak=PEAK, dur=DUR, amax_dps2=None):
    a = peak * dur / np.pi  # the roundtrip's excursion for that peak and duration (size_run inverts this)
    st = parse_start({"mode": mode, "to": (TH0 + a).tolist(), "peak": peak}, TH0)
    assert abs(size_run(st, TH0) - dur) < 1e-9  # the sizing agrees with the requested duration
    run = ScriptRun.for_start(st, size_run(st, TH0))
    run.begin(0.0, TH0, str(tmp_path), machine="emu", scale=1.0, hz=200.0)
    return run


def test_a_short_roundtrip_delivers_its_asked_peak_and_its_duration(tmp_path):
    run = _run(tmp_path)
    dt = 0.001
    t, th_prev, peak_speed = 0.0, None, 0.0
    while run.phase != "done":
        t += dt
        th, _ = run.step(t)
        if th_prev is not None:
            peak_speed = max(peak_speed, float(np.abs(th - th_prev).max()) / dt)
        th_prev = th
        if run.prog >= run.dur:
            run.phase = "done"
    assert abs(t - DUR) < 0.005, f"ran {t:.3f} s, the run is {DUR} s"  # not 0.69 s
    assert abs(peak_speed - PEAK) / PEAK < 0.02, f"delivered peak {peak_speed:.1f} °/s, asked {PEAK:g}"  # within 2%
    run.end("done", "", t)


def test_a_run_starts_at_its_full_rate(tmp_path):
    run = _run(tmp_path)
    assert run.rate == 1.0 and run.prog == 0.0


def test_a_pause_still_eases_to_rest_and_a_resume_back_to_speed(tmp_path):
    from host.scriptrun import EASE

    run = _run(tmp_path, dur=2.0, peak=60.0)  # a long run, so there is room to pause
    t = 0.0
    for _ in range(200):
        t += 0.005
        run.step(t)
    run.want = False
    for _ in range(int(run.ease / 0.005) + 5):
        t += 0.005
        run.step(t)
    assert run.phase == "paused" and run.rate == 0.0
    run.want = True
    t += 0.005
    run.step(t)
    assert 0.0 < run.rate < 1.0  # back up to speed over its ease, not in a step
    run.end("aborted", "test", t)


def test_the_ease_is_the_paths_peak_speed_over_the_drives_acceleration(tmp_path):
    """ease = peak / amax at the crank: a pause changes the crank speed at no more than the drive's acceleration ceiling (no constant)."""
    from host.crankrig.run import amax_crank, ease_time, peak_speed

    run = _run(tmp_path, peak=PEAK, dur=DUR)
    assert run.ease == pytest.approx(PEAK / amax_crank(), rel=1e-9)
    assert run.ease == pytest.approx(ease_time(peak_speed(run.start, TH0, DUR), amax_crank()), rel=1e-9)
    assert peak_speed(run.start, TH0, DUR) == pytest.approx(PEAK, rel=1e-6)  # a roundtrip's peak is A·π/dur, the asked peak
    run.end("aborted", "test", 0.0)
