"""host/routines/compiled.py and the store: a compiled routine is an immutable executable. Its id covers its table, the conditions it was compiled under and the
verdict of the walk; a Run compares the conditions with the machine's, and the verdict stands or the table is judged again, never rewritten."""

import json

import numpy as np
import pytest
from hwc.serve.routines import model
from hwc.serve.routines.model import RoutineError
from hwc.serve.routines.store import NameTaken, Shelf

from host import routines
from host.routines import compiled
from space.scene import home_pose
from tests.helpers import stamp

HOME = home_pose().tolist()


def routine(a=5.0, n=51):
    rows = np.zeros((n, 6))
    rows[1:, 2] = a * np.sin(np.arange(1, n) * 0.1)
    return model.from_offsets(rows, 10_000)


def now_of(st):
    """The machine whose conditions are exactly the stamp's."""
    return json.loads(json.dumps(st["conditions"]))


def test_the_same_table_compiled_under_two_setups_is_two_routines_and_one_setup_is_one():
    r = routine()
    a = model.id_of(r.id, stamp())
    assert a == model.id_of(r.id, stamp()) and a != r.id
    assert a != model.id_of(r.id, stamp(space="b" * 16))
    assert a != model.id_of(routine(6.0).id, stamp())  # (another table, the same setup)


@pytest.mark.parametrize(
    "change",
    [
        {"space": "x" * 16},
        {"rig": "x" * 64},
        {"rate": 400.0},
        {"home": [*HOME[:2], HOME[2] + 1.0, *HOME[3:]]},
        {"accel_cap": 4000.0},
        {"judge": "x" * 64},
    ],
    ids=["space", "rig", "rate", "home", "accel_cap", "judge"],
)
def test_a_verdict_stands_only_under_every_condition_it_was_judged_under(change):
    st = stamp()
    assert compiled.stands(st, now_of(st))
    assert not compiled.stands(st, {**now_of(st), **change})


def test_every_condition_is_in_the_id_so_another_setup_is_another_routine():
    r, ids = routine(), set()
    for k, v in (
        ("space", "x" * 16),
        ("rig", "x" * 64),
        ("rate", 400.0),
        ("home", [1.0, 0, 30.0, 0, 0, 0]),
        ("accel_cap", 4000.0),
        ("judge", "x" * 64),
    ):
        st = stamp()
        st["conditions"][k] = v
        ids.add(model.id_of(r.id, st))
    assert len(ids) == 6 and model.id_of(r.id, stamp()) not in ids


def test_the_machines_own_conditions_are_the_stamps_when_it_compiles_and_runs_on_the_same_assets():
    """conditions() is what both the compile and the Run read: the same call twice gives the same, and the rig, judge and caps are read from files and code."""
    a = compiled.conditions("sig", 800.0, HOME)
    assert a == compiled.conditions("sig", 800.0, HOME) and set(a) == set(compiled.WORDS)
    assert len(a["rig"]) == 64 and len(a["judge"]) == 16 and a["accel_cap"] == pytest.approx(4943.0, abs=1.0)


def test_a_routine_without_a_stamp_has_no_verdict_and_says_so():
    assert not compiled.stands(None, now_of(stamp()))
    assert "not judged yet" in compiled.brief(None)


def test_the_brief_is_one_line_of_the_stamped_conditions():
    b = compiled.brief(stamp(space="3fa9c1d2" + "0" * 8, rate=800.0, cap=1370.4))
    home_text = (
        "(" + ", ".join(f"{round(float(x), 2):g}" for x in HOME) + ")"
    )  # (the brief's own rendering of a pose: the words are the page's)
    assert b.startswith(f"space 3fa9c1d2 · rig rrrrrrrr · 800 Hz · home {home_text} · caps ") and "\n" not in b


def test_a_stamp_is_checked_before_it_is_trusted():
    good = stamp()
    assert compiled.problem_of(good) is None
    for bad in (
        None,
        {},
        {**good, "extra": 1},
        {**good, "conditions": {**good["conditions"], "home": [0] * 5}},
        {**good, "conditions": {**good["conditions"], "space": ""}},
        {**good, "check": {**good["check"], "peak": float("inf")}},
        {**good, "check": {**good["check"], "k": True}},
        {**good, "check": {**good["check"], "bad": "x"}},
    ):
        assert compiled.problem_of(bad) is not None
    with pytest.raises(ValueError, match="not a stamp"):
        compiled.stamp_of(good["conditions"], {"bad": None, "peak": 1.0})


def test_a_stored_routine_is_never_written_over_and_a_recompile_is_saved_beside_it(tmp_path):
    r = routine()
    first = Shelf(tmp_path, routines.kind()).save("a", r, {"gen": "x"}, stamp(space="a" * 16))
    files = {f.name: f.read_bytes() for f in tmp_path.iterdir() if f.name != ".lock"}
    with pytest.raises(NameTaken):
        Shelf(tmp_path, routines.kind()).save(
            "a", r, {"gen": "x"}, stamp(space="b" * 16)
        )  # (no edit path: the same name is refused)
    with pytest.raises(NameTaken, match="already saved as 'a'"):
        Shelf(tmp_path, routines.kind()).save(
            "b", r, {"gen": "x"}, stamp(space="a" * 16)
        )  # (the same compiled routine is not stored twice)
    assert {f.name: f.read_bytes() for f in tmp_path.iterdir() if f.name != ".lock"} == files
    second = Shelf(tmp_path, routines.kind()).save(
        "b", r, {"gen": "x"}, stamp(space="b" * 16)
    )  # (another setup: another routine, saved beside the first)
    assert first["table"] == second["table"] and first["id"] != second["id"]
    assert {d["name"]: d["compiled"]["conditions"]["space"] for d in Shelf(tmp_path, routines.kind()).listing()} == {
        "a": "a" * 16,
        "b": "b" * 16,
    }
    assert (
        Shelf(tmp_path, routines.kind()).load("a")[0] == first
        and (tmp_path / "a.samples.bin").read_bytes() == files["a.samples.bin"]
    )  # (the old one is as it was)


def test_an_edited_table_or_verdict_or_condition_does_not_load_and_so_never_reuses_a_verdict(tmp_path):
    r = routine()
    Shelf(tmp_path, routines.kind()).save("a", r, None, stamp())
    doc_file, bin_file = tmp_path / "a.routine.json", tmp_path / "a.samples.bin"
    doc, table = doc_file.read_text(), bin_file.read_bytes()

    edited = bytearray(table)
    edited[40] ^= 1
    bin_file.write_bytes(bytes(edited))  # a sample edited: its table hash is not the document's
    with pytest.raises(RoutineError, match="table id"):
        Shelf(tmp_path, routines.kind()).load("a")
    bin_file.write_bytes(table)
    assert Shelf(tmp_path, routines.kind()).load("a")[1].id == r.id

    d = json.loads(doc)
    d["compiled"]["check"]["peak"] = 1.0  # a better verdict than the walk gave
    doc_file.write_text(json.dumps(d))
    with pytest.raises(RoutineError, match="do not hash to its id"):
        Shelf(tmp_path, routines.kind()).load("a")

    d = json.loads(doc)
    d["compiled"]["conditions"]["space"] = "f" * 16  # claimed to be for another space
    doc_file.write_text(json.dumps(d))
    with pytest.raises(RoutineError, match="do not hash to its id"):
        Shelf(tmp_path, routines.kind()).load("a")

    d = json.loads(doc)
    d["table"] = routine(9.0).id  # the table swapped under the document
    doc_file.write_text(json.dumps(d))
    with pytest.raises(RoutineError, match="table id"):
        Shelf(tmp_path, routines.kind()).load("a")


def test_a_routine_saved_before_conditions_are_stamped_lists_without_a_verdict(tmp_path):
    r = routine()
    d = model.meta_of(routines.kind(), "old", r, None, stamp())
    old = {k: v for k, v in d.items() if k not in ("table", "compiled")} | {"schema": routines.SCHEMA_V1, "id": r.id}
    (tmp_path / "old.routine.json").write_text(json.dumps(old))
    (tmp_path / "old.samples.bin").write_bytes(r.samples.tobytes())
    doc, got = Shelf(tmp_path, routines.kind()).load("old")
    assert doc["compiled"] is None and got.id == r.id and not compiled.stands(doc["compiled"], now_of(stamp()))


def test_the_judge_is_all_the_code_its_verdict_comes_from():
    """The speed cap and the cranks' motion come from files the walk only imports: a change there is another judge."""
    assert {
        "host/rules/dynamics.py",
        "host/rules/scriptmath.py",
        "host/safety/accel.py",
        "kin/crank.py",
        "space/space.py",
        "space/walkbatch.py",
        "space/walkcover.py",
        "space/walkkern.py",
    } <= set(compiled.judge_files())
