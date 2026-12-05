"""host/served/routinerun.py: a saved routine as a run: loaded and scaled once, params without its table, refused (never slowed) past its limits."""

import numpy as np
import pytest

from host.routines import model, store
from host.served import realrecord, routinerun
from host.served import realscripts as RS


@pytest.fixture(autouse=True)
def folders(tmp_path, monkeypatch):
    monkeypatch.setenv("SP2_ROUTINES_DIR", str(tmp_path / "routines"))
    monkeypatch.setenv("SP2_STATE_DIR", str(tmp_path / "state"))


def saved(name="wobble", a=4.0, n=101):
    rows = np.zeros((n, 6))
    rows[1:, 2] = a * np.sin(np.arange(1, n) * 0.05)
    r = model.from_offsets(rows, 10_000)
    from core import paths

    store.save(paths.routines_dir(), name, r, {"gen": "sweep"})
    return r


def test_a_run_is_f_of_the_saved_routine_and_amp_and_its_params_carry_no_table():
    r = saved()
    got = routinerun.resolve({"routine": "wobble", "amp": 0.5})
    assert got.id == r.id and got.amp == 0.5 and got.routine.n == r.n
    assert np.array_equal(got.routine.samples, model.scale_samples(r.samples, 0.5)) and got.routine.id != r.id  # (the run's table is the scaled one; the identity it is filed under, the saved one)
    assert got.params == {"routine": "wobble", "id": r.id, "n": 101, "dt_us": 10_000, "amp": 0.5}
    assert "name" not in got.params  # (s.log.add("script", name=name, **params): a `name` key is a TypeError after the drive)
    assert got.meta == {"routine": {"name": "wobble", "id": r.id}, "amp": 0.5}
    assert routinerun.resolve({"routine": "wobble"}).amp == 1.0


@pytest.mark.parametrize("amp", [0, -0.5, 1.5, "1", True, float("nan"), None])
def test_an_amp_that_is_not_a_fraction_is_refused_before_anything_is_certified(amp):
    saved()
    with pytest.raises(ValueError, match="amp"):
        routinerun.resolve({"routine": "wobble", "amp": amp})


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


def test_the_script_command_names_it_but_the_registry_and_hello_do_not():
    assert RS.ROUTINE == "routine" and RS.ROUTINE in RS.KNOWN and RS.ROUTINE not in RS.REGISTRY  # (hello.scripts lists the registry: no card for it)


def test_a_routine_is_refused_not_slowed_past_its_limits_and_past_what_a_recording_holds():
    saved()
    loaded = routinerun.resolve({"routine": "wobble"})
    ok = {"k": 1.0, "peak": 50.0, "cap": 200.0, "accel": 100.0}
    routinerun.refuse(loaded, ok, 2.0)
    for k in (1.0000001, 1.5):
        with pytest.raises(ValueError, match="never run slower|lower amp"):
            routinerun.refuse(loaded, {**ok, "k": k}, 2.0)
    with pytest.raises(ValueError, match="at most"):
        routinerun.refuse(loaded, ok, routinerun.ROUTINE_MAX_S)


def test_the_longest_run_is_what_the_recording_holds():
    """ROUTINE_MAX_S from the one derivation (realrecord.tap_limit_s) over the same budget the session recording's limit is held to."""
    from host.base.rate import HOST_HZ

    assert routinerun.ROUTINE_MAX_S * HOST_HZ * realrecord.TICK_BYTES + realrecord.EVENTS_MAX * realrecord.EVENT_BYTES <= realrecord.TAP_BUDGET
    assert (routinerun.ROUTINE_MAX_S + 1) * HOST_HZ * realrecord.TICK_BYTES + realrecord.EVENTS_MAX * realrecord.EVENT_BYTES > realrecord.TAP_BUDGET
    assert realrecord.tap_limit_s(150e6, 800.0, 1000.0) == pytest.approx(187.5)


def test_the_run_name_is_the_routine_and_a_stamp_and_a_taken_one_gets_a_number(tmp_path):
    assert routinerun.run_name("wobble", 0).startswith("wobble-") and len(routinerun.run_name("x" * 40, 0)) == 51
    a = routinerun.run_name("wobble", 1_000_000)
    realrecord.tape_path(a).parent.mkdir(parents=True)
    realrecord.tape_path(a).write_bytes(b"x")
    assert routinerun.run_name("wobble", 1_000_000) == f"{a}-2"
    realrecord.doc_path(f"{a}-2").parent.mkdir(parents=True)
    realrecord.doc_path(f"{a}-2").write_text("{}")
    assert routinerun.run_name("wobble", 1_000_000) == f"{a}-3"
    from core import paths

    assert paths.RECORD_NAME.fullmatch(routinerun.run_name("x" * 40, 0) + "-99")  # (every name it makes is a record's)


def test_the_crank_level_rig_refuses_a_routine_instead_of_playing_something_else():
    from host.cranklevel import rigverbs
    from host.cranklevel.rigverbs import Refused

    for args in ({"name": "routine", "routine": "wobble"}, {"name": "arrive", "routine": "wobble"}):  # (never `arrive` under a routine's name)
        with pytest.raises(Refused, match="platform rig"):
            rigverbs.script(None, args, 0)  # type: ignore[arg-type]  # (refused before the engine is touched)


def test_a_routine_start_without_a_recording_is_refused_so_always_recorded_holds_at_the_one_door_it_does_not_have_to_guard():
    with pytest.raises(ValueError, match="always recorded"):
        RS.start(None, 7, RS.ROUTINE, {"routine": "wobble"})  # type: ignore[arg-type]  # (refused before the live is touched)
