"""host/served/routinerun.py: a saved routine as a run: loaded once as it was compiled, params without its table, refused (never slowed) past its stored limits."""

import json

import numpy as np
import pytest

from host.routines import compiled, model, store
from tests.helpers import stamp
from host.served import realrecord, routinerun, runbundle
from host.served import realscripts as RS


@pytest.fixture(autouse=True)
def folders(tmp_path, monkeypatch):
    monkeypatch.setenv("SP2_ROUTINES_DIR", str(tmp_path / "routines"))
    monkeypatch.setenv("SP2_STATE_DIR", str(tmp_path / "state"))


def saved(name="wobble", a=4.0, n=101, **check):
    rows = np.zeros((n, 6))
    rows[1:, 2] = a * np.sin(np.arange(1, n) * 0.05)
    r = model.from_offsets(rows, 10_000)
    from core import paths

    st = stamp(**check)
    store.save(paths.routines_dir(), name, r, {"gen": "sweep"}, st)
    return r, st


def test_a_run_is_f_of_the_saved_routine_alone_and_its_params_carry_no_table():
    r, st = saved()
    got = routinerun.resolve({"routine": "wobble"})
    rid = compiled.id_of(r.id, st)
    assert got.id == rid != r.id and got.routine.n == r.n and got.stamp == st
    assert np.array_equal(got.routine.samples, r.samples)  # (the table as it was saved: nothing scales it)
    assert got.params == {"routine": "wobble", "id": rid, "n": 101, "dt_us": 10_000}
    assert (
        "name" not in got.params
    )  # (s.log.add("script", name=name, **params): a `name` key is a TypeError after the drive)
    assert got.meta == {
        "routine": {"name": "wobble", "id": rid},
        "recipe": {"gen": "sweep"},
    }  # (the recipe labels the score only: not in params, not run)


def test_a_routine_saved_before_routines_carried_their_conditions_loads_without_a_stamp_and_is_never_run():
    from core import paths

    r, _ = saved()
    doc = json.loads((paths.routines_dir() / "wobble.routine.json").read_text())
    v1 = {k: v for k, v in doc.items() if k not in ("table", "compiled")} | {"schema": model.SCHEMA_V1, "id": r.id}
    (paths.routines_dir() / "wobble.routine.json").write_text(json.dumps(v1))
    got = routinerun.resolve({"routine": "wobble"})
    assert got.stamp is None and got.id == r.id
    assert "recompile" in (compiled.refusal(got.stamp, compiled.conditions("s" * 16, 800.0, [0, 0, 30, 0, 0, 0])) or "")


def test_a_routine_that_is_not_there_or_is_damaged_or_unnamed_is_refused_with_the_reason(tmp_path):
    with pytest.raises(ValueError, match="no such routine"):
        routinerun.resolve({"routine": "nothing"})
    with pytest.raises(ValueError, match="routine name"):
        routinerun.resolve({})
    saved()
    from core import paths

    (paths.routines_dir() / "wobble.samples.bin").write_bytes(b"\0" * 10)
    with pytest.raises(ValueError, match="bytes"):
        routinerun.resolve({"routine": "wobble"})


def test_the_script_command_names_the_routine_and_nothing_else_is_a_platform_script():
    assert RS.ROUTINE == routinerun.NAME == "routine"


def test_a_routine_is_refused_not_slowed_past_its_limits_by_its_stored_verdict():
    saved()
    routinerun.refuse(routinerun.resolve({"routine": "wobble"}))
    for k in (1.0000001, 1.5):
        saved(f"fast{k}", k=k)
        with pytest.raises(ValueError, match="never run slower|gentler"):
            routinerun.refuse(routinerun.resolve({"routine": f"fast{k}"}))
    saved("outside", bad=[1.19, [0, 0, 0, 60, 0, 0]])
    with pytest.raises(ValueError, match="leaves the motion space at 1.19"):
        routinerun.refuse(routinerun.resolve({"routine": "outside"}))


def test_a_routine_longer_than_a_recording_holds_is_refused():
    from core import paths

    rows = np.zeros((int(routinerun.ROUTINE_MAX_S * 100) + 200, 6))
    rows[1:, 2] = 1.0
    r = model.from_offsets(rows, 10_000)
    store.save(paths.routines_dir(), "long", r, None, stamp())
    with pytest.raises(ValueError, match="at most"):
        routinerun.refuse(routinerun.resolve({"routine": "long"}))


def test_the_longest_run_is_what_the_recording_holds():
    """ROUTINE_MAX_S from the one derivation (realrecord.tap_limit_s) over the same budget the session recording's limit is held to."""
    from host.base.rate import HOST_HZ

    assert (
        routinerun.ROUTINE_MAX_S * HOST_HZ * realrecord.TICK_BYTES + realrecord.EVENTS_MAX * realrecord.EVENT_BYTES
        <= realrecord.TAP_BUDGET
    )
    assert (
        routinerun.ROUTINE_MAX_S + 1
    ) * HOST_HZ * realrecord.TICK_BYTES + realrecord.EVENTS_MAX * realrecord.EVENT_BYTES > realrecord.TAP_BUDGET
    assert realrecord.tap_limit_s(150e6, 800.0, 1000.0) == pytest.approx(187.5)


def test_the_run_name_is_the_routine_and_a_stamp_and_a_taken_one_gets_a_number(tmp_path):
    assert routinerun.run_name("wobble", 0).startswith("wobble-") and len(routinerun.run_name("x" * 40, 0)) == 51
    a = routinerun.run_name("wobble", 1_000_000)
    runbundle.tape_file(a).parent.mkdir(parents=True)
    runbundle.tape_file(a).write_bytes(b"x")
    assert routinerun.run_name("wobble", 1_000_000) == f"{a}-2"
    realrecord.doc_path(f"{a}-2").parent.mkdir(parents=True)
    realrecord.doc_path(f"{a}-2").write_text("{}")
    assert routinerun.run_name("wobble", 1_000_000) == f"{a}-3"
    from core import paths

    assert paths.RECORD_NAME.fullmatch(routinerun.run_name("x" * 40, 0) + "-99")  # (every name it makes is a record's)


def test_the_crank_level_rig_refuses_a_routine_instead_of_playing_something_else():
    from host.cranklevel import rigverbs
    from host.cranklevel.rigverbs import Refused

    for args in (
        {"name": "routine", "routine": "wobble"},
        {"name": "arrive", "routine": "wobble"},
    ):  # (never `arrive` under a routine's name)
        with pytest.raises(Refused, match="platform rig"):
            rigverbs.script(None, args, 0)  # type: ignore[arg-type]  # (refused before the engine is touched)
