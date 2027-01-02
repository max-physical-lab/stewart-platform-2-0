"""The signals the old script registry ran, as routine generators (host/routines/generators): wave, brown, excite, and the chirp that is a sweep.
Each rests on home at both ends, peaks within `amp`, and is the same path whatever the table's spacing."""

import numpy as np
import pytest
from hwc.serve.routines.generators import brown as B
from hwc.serve.routines.generators import wave as W
from hwc.serve.routines.model import RoutineError

from host import routines
from host.routines import excite as E
from host.rules import excite as stream
from host.rules import scriptmath

AMP = np.array([5, 5, 10, 3, 3, 4.0])


def _path(s):
    return np.array([s.trajectory(t) for t in np.arange(0, s.duration + 1e-9, 0.01)])


def test_wave_and_brown_rest_on_home_at_both_ends_and_peak_within_amp():
    for s in (W.wave(AMP, 0.3, 10, mix=3, seed=1, n_axes=6), B.brown(AMP, 0.5, 10, seed=2, n_axes=6)):
        x = _path(s)
        assert (
            np.abs(x[[0, -1]]).max() < 1e-9
            and np.all(np.abs(x).max(0) <= AMP + 1e-6)
            and np.abs(x).max(0)[2] > 0.4 * AMP[2]
        ), s.label
    for bad in (
        lambda: W.wave(AMP, 0, 10, n_axes=6),
        lambda: B.brown(-1, 0.5, 10, n_axes=6),
        lambda: W.wave(AMP, 0.3, 10, ramp=6, n_axes=6),
    ):
        with pytest.raises(ValueError):
            bad()


def test_wave_is_a_golden_ratio_sum_whose_lines_are_never_in_step_and_its_seed_is_its_phases():
    a, b = W.wave(AMP, 0.3, 10, mix=3, seed=1, n_axes=6), W.wave(AMP, 0.3, 10, mix=3, seed=1, n_axes=6)
    assert np.array_equal(_path(a), _path(b)) and not np.array_equal(
        _path(a), _path(W.wave(AMP, 0.3, 10, mix=3, seed=2, n_axes=6))
    )
    assert W.f_max({"hz": 0.3, "mix": 3}) == pytest.approx(0.3 * W.PHI**2)
    one = routines.compile_routine(
        "wave", {"amp": 2.0, "hz": 0.5, "secs": 8.0, "mix": 1, "seed": 0, "ramp": 1.0}
    ).routine
    assert one.n > 100 and np.abs(one.offsets).max() <= 2.0 + 1e-6


def test_a_wave_too_fast_for_the_table_is_refused_with_the_spacing_that_would_hold():
    with pytest.raises(RoutineError, match="does not follow"):
        routines.compile_routine("wave", {"amp": 5.0, "hz": 20.0, "secs": 4.0, "mix": 6, "seed": 0, "ramp": 1.0})


def test_brown_acceleration_is_its_paths_not_its_sampling_kinks():
    """#383: brown's path between its NOISE_DT samples is smooth, so the speed rule's peak acceleration (FINE × the tick) is the path's own."""
    from hwc.motor.rate import HOST_HZ

    s = B.brown([36, 36, 22.5, 22.5, 22.5, 27], 2.0, 20, seed=7, n_axes=6)
    dt = 1 / (HOST_HZ * scriptmath.FINE)
    fine = np.array([s.trajectory(t) for t in np.arange(0, s.duration, dt)])
    knots = np.array([s.trajectory(t) for t in np.linspace(0, s.duration, int(round(s.duration / B.NOISE_DT)) + 1)])
    a_fine = np.abs(np.diff(fine, 2, axis=0)).max(0) / dt**2
    a_knots = np.abs(np.diff(knots, 2, axis=0)).max(0) / B.NOISE_DT**2
    assert np.allclose(a_fine, a_knots, rtol=0.05), (a_fine, a_knots)


def test_the_chirp_is_a_sweep_one_component_per_axis():
    """scipy's linear chirp (phi -90) is sin(2π(f0·t + (f1 − f0)·t²/2T)): the sweep's linear law, so there is no chirp generator."""
    from hwc.serve.routines.shape import fade
    from scipy import signal

    secs, ramp, f0, f1 = 10.0, 1.0, 0.1, 2.0
    rows = [
        {"axis": a, "amp": 3.0, "f0": f0, "f1": f1, "law": "linear", "phase": 0.0}
        for a in ("x", "y", "z", "roll", "pitch", "yaw")
    ]
    r = routines.compile_routine("sweep", {"components": rows, "secs": secs, "ramp": ramp}).routine
    t = np.arange(0, secs, 0.37)
    want = np.array(
        [3.0 * float(signal.chirp(x, f0, secs, f1, method="linear", phi=-90)) * fade(x, secs, ramp) for x in t]
    )
    assert np.abs(r.at(t) - want[:, None]).max() < 5e-3


def test_excite_is_the_streams_multisine_about_home_faded_out_over_its_taper(monkeypatch):
    s = E.build({"secs": 6.0, "taper": 1.0, "scale": 1.0})
    assert s.duration == 6.0 and np.abs(s.trajectory(0.0)).max() == 0.0 and np.abs(s.trajectory(6.0)).max() < 1e-12
    t = 3.3  # inside the multisine, before the taper: exactly the stream's offset about home
    assert np.array_equal(s.trajectory(t), stream.offset(t))
    h = np.array([1.0, 2.0, 3.0, 4.0, 5.0, 6.0])
    monkeypatch.setattr(stream, "home", lambda: h)  # (the built motion space's home: any home does here)
    assert np.allclose(h + stream.offset(t), stream.excite(t))  # (the stream is home plus this)
    assert E.f_max({}) == 79.0


def test_excite_compiles_and_nothing_past_the_multisine_is_a_routine():
    c = routines.compile_routine("excite", {})
    assert c.routine.dt_us == 2500 and c.roundtrip < 0.05 and c.routine.samples[0].tolist() == [0] * 6
    with pytest.raises(RoutineError, match="secs"):
        routines.compile_routine("excite", {"secs": stream.T_MULTI + 1.0})
    with pytest.raises(RoutineError, match="taper"):
        routines.compile_routine("excite", {"secs": 2.0, "taper": 3.0})


def test_excite_scale_is_a_routine_of_its_own_not_a_multiplier_on_a_run():
    """A dry run (0.25) is the same multisine times its scale, compiled to its own table and so its own id (the run has no amp: routines are immutable)."""
    full, quarter = (
        E.build({"secs": 6.0, "taper": 1.0, "scale": 1.0}),
        E.build({"secs": 6.0, "taper": 1.0, "scale": 0.25}),
    )
    t = np.linspace(0.0, 6.0, 601)
    assert np.allclose(
        quarter.many(t) if quarter.many else np.array([quarter.trajectory(x) for x in t]),
        0.25 * np.array([full.trajectory(x) for x in t]),
    )
    assert (
        routines.compile_routine("excite", {"scale": 0.25}).routine.id
        != routines.compile_routine("excite", {}).routine.id
    )
    with pytest.raises(ValueError, match="scale"):
        routines.compile_routine("excite", {"scale": 1.5})
