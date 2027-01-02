"""host/routines/compile.py and every generator of host/routines/generators: one set of checks run on each entry of GENERATORS (a new generator is tested
by being listed), then what is particular to the sweep and the waypoints."""

import json

import numpy as np
import pytest
from hwc.serve.routines import compile as compiling
from hwc.serve.routines.generators import catalogue
from hwc.serve.routines.model import RoutineError
from hwc.serve.routines.schema import Param, defaults, describe, validate
from hwc.serve.routines.shape import waypoints

from host import routines
from host.client.help import generators_help

NAMES = sorted(routines.generators())


@pytest.fixture(params=NAMES)
def gen(request):
    return routines.generators()[request.param]


def test_a_generator_is_a_module_with_the_whole_interface(gen):
    assert routines.generators()[gen.NAME] is gen and isinstance(gen.VERSION, int) and gen.DOC and gen.SCHEMA
    assert len({p.key for p in gen.SCHEMA}) == len(gen.SCHEMA) and all(isinstance(p, Param) for p in gen.SCHEMA)
    assert json.loads(json.dumps(describe(gen.SCHEMA))) == describe(
        gen.SCHEMA
    )  # plain JSON, what the hello message carries


def test_its_defaults_compile_to_a_routine_that_starts_at_home_and_follows_the_ideal_path(gen):
    c = routines.compile_routine(gen.NAME, {})
    r = c.routine
    assert (
        r.samples[0].tolist() == [0] * 6
        and r.duration > 0
        and c.recipe == {"gen": gen.NAME, "gen_ver": gen.VERSION, "params": defaults(gen.SCHEMA)}
    )
    assert c.roundtrip < 0.05 and np.isfinite(r.offsets).all()
    assert r.dt_us == compiling.dt_for(
        gen.f_max(c.recipe["params"])
    )  # the spacing is the generator's frequency's, not a free choice


def test_compiling_twice_gives_the_same_id_and_the_recipe_alone_reproduces_it(gen):
    a = routines.compile_routine(gen.NAME, {})
    b = routines.compile_routine(a.recipe["gen"], a.recipe["params"])
    assert a.routine.id == b.routine.id and a.recipe == b.recipe


def test_a_catalogue_entry_per_generator_is_plain_json():
    cat = catalogue(routines.generators())
    assert [g["name"] for g in cat] == list(routines.generators()) and json.loads(json.dumps(cat)) == cat


def _numeric(schema, path=()):
    for p in schema:
        if p.kind in ("num", "int", "vec6"):
            yield (*path, p.key), p
        if p.kind == "table":
            yield from _numeric(p.columns, (*path, p.key, 0))


def _set(params, path, value):
    cur = params
    for k in path[:-1]:
        cur = cur[k]
    cur[path[-1]] = value


def test_a_value_out_of_its_range_is_refused_by_name_and_never_clamped(gen):
    for path, p in _numeric(gen.SCHEMA):
        for bad in (p.lo - 1.0, p.hi + 1.0, float("nan"), float("inf"), True, "1"):
            params = json.loads(json.dumps(defaults(gen.SCHEMA)))
            _set(params, path, [bad] * 6 if p.kind == "vec6" else bad)
            with pytest.raises(RoutineError, match=str(path[-1])):
                routines.compile_routine(gen.NAME, params)


def test_an_unknown_parameter_or_generator_is_refused(gen):
    with pytest.raises(RoutineError, match="unknown"):
        routines.compile_routine(gen.NAME, {"nope": 1})
    with pytest.raises(RoutineError, match="generator 'nope'"):
        routines.compile_routine("nope", {})
    with pytest.raises(RoutineError, match="object"):
        routines.compile_routine(gen.NAME, [1])  # pyright: ignore[reportArgumentType] the wrong kind is the point


def test_schema_validation_normalizes_and_refuses_by_kind():
    schema = (
        Param("v", "vec6", 1.0, "", 0, 10),
        Param("n", "int", 3, "", 0, 9),
        Param("e", "enum", "a", choices=("a", "b")),
        Param("t", "table", [{"x": 1.0}], columns=(Param("x", "num", 1.0, "", 0, 5),), max_rows=2),
    )
    assert validate(schema, {"v": 2, "n": 4.0}) == {"v": [2.0] * 6, "n": 4, "e": "a", "t": [{"x": 1.0}]}
    assert validate(schema, {"t": [{}, {"x": 2}]})["t"] == [{"x": 1.0}, {"x": 2.0}]
    for bad, why in (
        ({"v": [1, 2]}, "one number or six"),
        ({"n": 2.5}, "integer"),
        ({"e": "c"}, "not one of"),
        ({"t": []}, "rows"),
        ({"t": [{}, {}, {}]}, "rows"),
        ({"t": [{"y": 1}]}, "unknown"),
        ({"t": [{"x": 9}]}, "outside"),
        ({"t": [3]}, "object"),
        ({"t": "x"}, "list"),
    ):
        with pytest.raises(ValueError, match=why):
            validate(schema, bad)
    with pytest.raises(ValueError, match="limits"):
        Param("x", "num", 1.0)
    with pytest.raises(ValueError, match="kind"):
        Param("x", "text", "")


# ---- the sweep


def sweep(rows, secs=4.0, ramp=0.5):
    return routines.compile_routine("sweep", {"components": rows, "secs": secs, "ramp": ramp})


def row(axis="z", amp=5.0, f0=1.0, f1=1.0, law="linear", phase=0.0):
    return {"axis": axis, "amp": amp, "f0": f0, "f1": f1, "law": law, "phase": phase}


def test_a_sweep_with_the_same_frequency_at_both_ends_is_the_plain_sine():
    for law in ("linear", "log"):
        r = sweep([row(f0=2.0, f1=2.0, law=law, phase=30.0)]).routine
        t = np.arange(r.n) * r.dt_us / 1e6
        from hwc.serve.routines.shape import fade

        want = 5.0 * np.sin(2 * np.pi * 2.0 * t + np.radians(30.0)) * np.array([fade(x, 4.0, 0.5) for x in t])
        assert np.abs(r.offsets[:, 2] - want).max() < 1e-5 and not r.offsets[:, [0, 1, 3, 4, 5]].any()


def test_the_phase_is_the_integral_of_the_frequency_in_closed_form_and_log_meets_linear_as_f1_nears_f0():
    from hwc.serve.routines.generators.sweep import phase_fn

    T, t = 8.0, np.linspace(0, 8.0, 9)
    lin = phase_fn([row(f0=0.5, f1=3.0)], T)(t)[:, 0]
    assert np.allclose(lin, 2 * np.pi * (0.5 * t + (3.0 - 0.5) * t**2 / (2 * T)))
    lg = phase_fn([row(f0=0.5, f1=3.0, law="log")], T)(t)[:, 0]
    L = np.log(3.0 / 0.5)
    assert np.allclose(lg, 2 * np.pi * 0.5 * T * np.expm1(L * t / T) / L)
    near = phase_fn([row(f0=1.0, f1=1.0 + 1e-7, law="log")], T)(t)[
        :, 0
    ]  # 0/0 in the naive formula; here finite and the plain sine's
    assert np.isfinite(near).all() and np.allclose(near, 2 * np.pi * 1.0 * t, atol=1e-5)
    assert np.allclose(phase_fn([row(f0=1.0, f1=1.0 + 1e-12, law="log")], T)(t)[:, 0], 2 * np.pi * t)


def test_components_on_one_axis_add_and_different_axes_are_independent():
    a, b = row(amp=3.0, f0=1.0, f1=1.0), row(amp=2.0, f0=2.5, f1=2.5, phase=40.0)
    both, only_a, only_b = (sweep(rows).routine.offsets for rows in ([a, b], [a], [b]))
    assert np.abs(both[:, 2] - only_a[:, 2] - only_b[:, 2]).max() < 2e-6
    xy = sweep([row("x", 1.0), row("pitch", 2.0, f0=3.0, f1=3.0)]).routine.offsets
    assert xy[:, [1, 2, 3, 5]].max() == 0 and xy[:, 0].any() and xy[:, 4].any()


def test_a_sweep_moves_through_its_frequencies_and_its_rows_follow_the_fastest():
    r = sweep([row(amp=5.0, f0=0.5, f1=8.0)], secs=10.0).routine
    z = r.offsets[:, 2]
    crossings = np.flatnonzero(np.diff(np.sign(z)) != 0) * r.dt_us / 1e6  # the zero crossings: ever closer together
    gaps = np.diff(crossings)
    assert gaps[-3:].mean() < 0.25 * gaps[:3].mean() and r.dt_us == compiling.dt_for(8.0) == 6250


def test_the_spacing_follows_the_fastest_frequency_between_the_floor_and_ten_ms():
    assert [compiling.dt_for(f) for f in (None, 0.5, 5.0, 10.0, 20.0, 80.0)] == [
        10_000,
        10_000,
        10_000,
        5_000,
        2_500,
        2_500,
    ]


def test_an_empty_table_a_bad_ramp_and_a_path_the_table_cannot_follow_are_refused_with_the_reason():
    with pytest.raises(RoutineError, match="rows"):
        sweep([])
    with pytest.raises(RoutineError, match="ramp"):
        sweep([row()], secs=2.0, ramp=1.5)
    with pytest.raises(RoutineError, match=r"does not follow it.*would not hold") as e:
        sweep([row(amp=50.0, f0=60.0, f1=100.0)])  # 100 Hz in rows 2.5 ms apart: 4 rows per period
    assert "z" in str(e.value)


def test_the_longest_a_routine_may_be_is_refused_by_name():
    with pytest.raises(RoutineError, match="secs"):
        sweep([row()], secs=601.0)


# ---- the waypoints

POINTS = [
    {"x": 3.0, "z": 5.0, "roll": 2.0, "move": 1.0, "dwell": 0.5},
    {"x": -2.0, "y": 1.0, "yaw": -4.0, "move": 0.8, "dwell": 1.0},
]


def test_waypoints_start_at_home_move_to_each_pose_and_end_held_on_the_last():
    r = routines.compile_routine("waypoints", {"points": POINTS}).routine
    assert r.duration == pytest.approx(1.0 + 0.5 + 0.8 + 1.0)
    assert r.at(0.0).tolist() == [0.0] * 6
    assert np.allclose(r.at(1.2), [3, 0, 5, 2, 0, 0], atol=1e-3) and np.allclose(
        r.at(r.duration), [-2, 1, 0, 0, 0, -4], atol=1e-3
    )
    assert r.dt_us == 10_000


def test_waypoints_refuse_a_move_that_is_a_step_and_mismatched_lists():
    with pytest.raises(ValueError, match="moves"):
        waypoints([[0] * 6], [0.1], [0.0])
    with pytest.raises(ValueError, match="dwells"):
        waypoints([[0] * 6], [1.0], [-1.0])
    with pytest.raises(ValueError, match="each of the 2 poses"):
        waypoints([[0] * 6] * 2, [1.0], [0.0])
    with pytest.raises(RoutineError, match="move"):
        routines.compile_routine("waypoints", {"points": [{"move": 0.1}]})


# ---- brown


def test_brown_is_the_hubs_own_brown_sampled_and_the_same_seed_is_the_same_routine():
    from hwc.serve.routines.generators.brown import brown

    c = routines.compile_routine("brown", {"amp": 2.0, "fc": 0.5, "secs": 10.0, "seed": 3, "ramp": 1.0})
    ideal = brown(2.0, 0.5, 10.0, 3, 1.0, n_axes=6)
    t = np.arange(0, 10.0, 0.37)
    assert np.abs(c.routine.at(t) - np.array([ideal.trajectory(float(x)) for x in t])).max() < 2e-3
    assert (
        routines.compile_routine("brown", {"amp": 2.0, "fc": 0.5, "secs": 10.0, "seed": 3, "ramp": 1.0}).routine.id
        == c.routine.id
    )
    assert (
        routines.compile_routine("brown", {"amp": 2.0, "fc": 0.5, "secs": 10.0, "seed": 4, "ramp": 1.0}).routine.id
        != c.routine.id
    )


def test_a_huge_integer_is_a_refusal_not_an_overflow():
    with pytest.raises(RoutineError, match="finite number"):
        routines.compile_routine("sweep", {"secs": 10**400})


def test_the_last_row_is_held_past_the_end_not_stretched():
    """A path whose length is not a whole number of rows: the last row is the held end value, the check reads the spline where it is, not clamped."""
    c = routines.compile_routine("waypoints", {"points": [{"z": 2.0, "move": 1.0, "dwell": 0.505}]})
    assert c.routine.duration >= 1.505 and abs(c.routine.offsets[-1, 2] - 2.0) < 1e-6


def test_the_compile_verb_names_every_generator_to_a_cold_agent():
    """`routines compile --help` is where an agent learns GEN (cold-agent run: it learnt the names from a refusal): every generator is named in the row."""
    from host.contract.verbtable import VERBS as verbs

    row = next(v for v in verbs.rows() if (v.type, v.action) == ("routines", "compile"))
    assert all(name in row.summary for name in routines.generators()), (sorted(routines.generators()), row.summary)


def test_the_compile_help_says_the_frame_of_a_pose_and_how_one_run_sizes_every_move():
    """A cold agent wrote an absolute z and lost a recorded run, and spent three runs finding a tour's move times."""
    said = generators_help()
    assert (
        "offsets from home" in said
        and "not the absolute pose `move --target` takes" in said
        and "in proportion" in said
    )


def test_the_help_says_each_default_and_range_once_and_its_table_defaults_compile_to_the_declared_ones():
    said = generators_help()
    assert "x,y,z=0 [-1000..1000 mm], roll,pitch,yaw=0 [-180..180 deg]" in said
    tables = 0
    for g in catalogue(routines.generators()):
        for p in g["params"]:
            if p["kind"] != "table":
                continue
            line = next(x for x in said.splitlines() if x.strip().startswith(f"{p['key']}="))
            printed, _ = json.JSONDecoder().raw_decode(line.strip().split("=", 1)[1])
            assert [{c["key"]: c["default"] for c in p["columns"]} | row for row in printed] == p["default"], (
                g["name"],
                line,
            )
            tables += 1
    assert tables >= 2
