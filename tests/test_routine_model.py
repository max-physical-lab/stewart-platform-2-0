"""host/routines/model.py: a Routine is whole numbers with a hash; its path is a clamped spline; what a file claims is checked before it is used."""

import numpy as np
import pytest

from host.routines import model
from host.routines.model import Routine, RoutineError
from host.safety.accel import peak_accel

from core.profile import smoothstep


def ideal(t):
    """1 Hz, 5 mm on z over 1 s, faded in and out over 0.3 s: at rest at both ends, a smooth path."""
    return 5.0 * np.sin(2 * np.pi * t) * smoothstep(t / 0.3) * smoothstep((1.0 - t) / 0.3)


SINE = np.zeros((101, 6))
SINE[:, 2] = ideal(np.arange(101) * 0.01)


def test_quantized_to_micro_units_with_a_stable_id():
    r = model.from_offsets(SINE, 10_000)
    assert r.samples.dtype == np.dtype("<i4") and r.samples.shape == (101, 6) and not r.samples.flags.writeable
    assert r.samples[0].tolist() == [0] * 6 and abs(r.offsets[50, 2] - SINE[50, 2]) <= 0.5e-6
    assert r.id == model.from_offsets(SINE, 10_000).id and len(r.id) == 64
    assert r.id != model.from_offsets(SINE, 10_001).id  # the same rows at another spacing are another routine
    assert (r.n, r.duration_us, r.duration) == (101, 1_000_000, 1.0)


def test_the_id_is_the_hash_of_n_dt_and_the_bytes():
    import hashlib
    import struct

    r = model.from_offsets(SINE, 10_000)
    assert r.id == hashlib.sha256(struct.pack("<QQ", 101, 10_000) + r.samples.tobytes()).hexdigest()


@pytest.mark.parametrize(
    "rows, dt, why",
    [
        (np.ones((5, 6)), 10_000, "starts at home"),
        (np.zeros((1, 6)), 10_000, "rows"),
        (np.zeros((0, 6)), 10_000, "rows"),
        (np.zeros((5, 6)), 2500.9, "dt_us"),
        (np.zeros((5, 6)), 999, "dt_us"),
        (np.zeros((5, 6)), 100_001, "dt_us"),
        (np.zeros((5, 6)), True, "dt_us"),
        (np.zeros((5, 5)), 10_000, r"\(n, 6\)"),
        (np.where(np.arange(5)[:, None] == 2, np.nan, 0.0) * np.ones((5, 6)), 10_000, "finite"),
        (np.where(np.arange(5)[:, None] == 2, 3000.0, 0.0) * np.ones((5, 6)), 10_000, "range"),
    ],
)
def test_a_table_that_is_not_a_routine_is_refused_with_the_reason(rows, dt, why):
    with pytest.raises(RoutineError, match=why):
        model.from_offsets(rows, dt)


def test_the_path_is_a_clamped_spline_at_rest_at_both_ends_and_rests_on_the_last_row_after_the_end():
    r = model.from_offsets(SINE, 10_000)
    assert np.allclose(r.at(0.0), 0.0) and np.allclose(r.at(0.5), r.offsets[50], atol=1e-9)
    h = 1e-6
    assert np.abs(r.at(h) - r.at(0.0)).max() / h < 1e-3 and np.abs(r.at(1.0) - r.at(1.0 - h)).max() / h < 1e-2  # zero slope at the ends
    assert np.array_equal(r.at(5.0), r.at(1.0)) and np.array_equal(r.at(-1.0), r.at(0.0))
    s = r.script()
    assert s.duration == 1.0 and np.allclose(s.trajectory(0.3), r.at(0.3)) and s.label.startswith("routine ")


def test_the_spline_hands_the_acceleration_check_the_paths_own_acceleration_where_a_straight_line_hands_it_a_step_at_every_row():
    """What the design's claim rests on, measured the way the speed rule reads a script (host/rules/scriptmath.py: FINE samples per host tick of 800 Hz)."""
    r = model.from_offsets(SINE, 10_000)
    fine = 1 / (800 * 8)
    t = np.arange(0.0, 1.0 + fine / 2, fine)
    spline = r.at(t)
    straight = np.stack([np.interp(t, np.arange(101) * 0.01, r.offsets[:, a]) for a in range(6)], axis=1)
    own = peak_accel(np.stack([ideal(t)] * 6, axis=1), fine)[0]  # the path's own peak acceleration, mm/s²
    a_spline, a_line = peak_accel(spline, fine)[0], peak_accel(straight, fine)[0]
    assert a_spline < 1.15 * own and a_line > 10 * own


def test_amp_scales_to_whole_micro_units_once_and_refuses_what_is_not_a_fraction():
    r = model.from_offsets(SINE, 10_000)
    half = model.scale_samples(r.samples, 0.5)
    assert half.dtype == np.dtype("<i4") and np.abs(half - r.samples * 0.5).max() <= 0.5 and half[0].tolist() == [0] * 6
    assert np.array_equal(model.scale_samples(r.samples, 1), r.samples)
    for bad in (0, -0.1, 1.01, float("nan"), float("inf"), True, "1", None):
        with pytest.raises(ValueError, match="amp"):
            model.scale_samples(r.samples, bad)


def test_the_document_carries_the_id_the_size_the_peak_and_a_small_preview():
    r = model.from_offsets(SINE, 10_000)
    d = model.meta_of("sine", r, {"gen": "x"}, now=1234.9)
    assert (d["schema"], d["name"], d["id"], d["n"], d["dt_us"], d["duration_us"], d["created"]) == (
        "sp2.routine/1",
        "sine",
        r.id,
        101,
        10_000,
        1_000_000,
        1234,
    )
    assert d["peak"][2] == pytest.approx(np.abs(SINE[:, 2]).max(), abs=1e-3) and d["recipe"] == {"gen": "x"}
    assert len(d["preview"]["t"]) == len(d["preview"]["v"]) <= model.PREVIEW_POINTS and d["preview"]["t"][0] == 0.0 and d["preview"]["t"][-1] == 1.0
    assert model.check_meta(d) is d


def test_a_document_is_checked_before_it_is_trusted():
    good = model.meta_of("a", model.from_offsets(SINE, 10_000), None)
    model.check_meta({**good, "future_key": [1, 2]})  # a key added later is ignored
    for patch, why in (
        ({"schema": "sp2.routine/2"}, "schema"),
        ({"schema": None}, "schema"),
        ({"n": True}, "integer"),
        ({"n": 1}, "agree"),
        ({"dt_us": 5}, "dt_us"),
        ({"created": "x"}, "created"),
        ({"created": None}, "created"),
        ({"id": "x"}, "id"),
        ({"name": 3}, "id"),
        ({"n": model.MAX_N + 1, "duration_us": model.MAX_N * good["dt_us"]}, "agree"),
    ):
        with pytest.raises(RoutineError, match=why):
            model.check_meta({**good, **patch})
    with pytest.raises(RoutineError, match="object"):
        model.check_meta([good])
    assert isinstance(Routine, type)
