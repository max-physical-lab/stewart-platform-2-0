"""host/routines/store.py: two files per routine, written exclusively samples first, read back only after their size, schema and hash agree; delete moves."""

import json
import threading

import numpy as np
import pytest
from hwc.serve.routines import model, store
from hwc.serve.routines.model import RoutineError
from hwc.serve.routines.store import NameTaken, Shelf

from host import routines
from tests.helpers import stamp


def routine(a=5.0, n=51):
    rows = np.zeros((n, 6))
    rows[1:, 2] = a * np.sin(np.arange(1, n) * 0.1)
    return model.from_offsets(rows, 10_000)


def test_save_then_load_round_trips_the_table_and_the_document(tmp_path):
    r = routine()
    doc = Shelf(tmp_path / "r", routines.kind()).save("sine", r, {"gen": "sweep"}, stamp(), now=100.0)
    assert sorted(f.name for f in (tmp_path / "r").iterdir() if f.name != ".lock") == [
        "sine.routine.json",
        "sine.samples.bin",
    ]
    assert (tmp_path / "r" / "sine.samples.bin").stat().st_size == 51 * 6 * 4
    got_doc, got = Shelf(tmp_path / "r", routines.kind()).load("sine")
    assert (
        got_doc == doc == Shelf(tmp_path / "r", routines.kind()).meta("sine")
        and got.id == r.id
        and np.array_equal(got.samples, r.samples)
        and got.dt_us == 10_000
    )
    assert json.loads((tmp_path / "r" / "sine.routine.json").read_text())["recipe"] == {"gen": "sweep"}


def test_a_taken_name_and_a_saved_routine_are_refused_and_nothing_is_written_over(tmp_path):
    r = routine()
    Shelf(tmp_path, routines.kind()).save("a", r, None, stamp())
    before = (tmp_path / "a.samples.bin").read_bytes()
    with pytest.raises(NameTaken, match="taken") as e:
        Shelf(tmp_path, routines.kind()).save("a", routine(2.0), None, stamp())
    assert e.value.existing == "a" and (tmp_path / "a.samples.bin").read_bytes() == before
    with pytest.raises(NameTaken, match="already saved as 'a'") as e:
        Shelf(tmp_path, routines.kind()).save("b", r, None, stamp())  # the same numbers under another name
    assert e.value.existing == "a" and not (tmp_path / "b.samples.bin").exists()
    (tmp_path / "left.samples.bin").write_bytes(b"x")  # a table left by a crash before its document
    with pytest.raises(NameTaken, match="left.samples.bin"):
        Shelf(tmp_path, routines.kind()).save("left", routine(3.0), None, stamp())


def test_a_failed_document_write_takes_its_table_back(tmp_path, monkeypatch):
    from hwc.ops import durable

    real = durable.write_file

    def flaky(path, write, **kw):
        if str(path).endswith(".routine.json"):
            raise OSError("disk full")
        return real(path, write, **kw)

    monkeypatch.setattr(durable, "write_file", flaky)
    with pytest.raises(OSError, match="disk full"):
        Shelf(tmp_path, routines.kind()).save("a", routine(), None, stamp())
    assert [f.name for f in tmp_path.iterdir() if f.name != ".lock"] == []


@pytest.mark.parametrize("bad", ["", "../x", "a/b", ".hidden", "x" * 41, 3, None])
def test_a_name_is_a_record_name_of_at_most_forty(tmp_path, bad):
    with pytest.raises(RoutineError, match="routine name"):
        Shelf(tmp_path, routines.kind()).save(bad, routine(), None, stamp())
    with pytest.raises(RoutineError, match="routine name"):
        Shelf(tmp_path, routines.kind()).load(bad)


def test_what_is_read_back_is_checked(tmp_path):
    Shelf(tmp_path, routines.kind()).save("a", routine(), None, stamp())
    Shelf(tmp_path, routines.kind()).save("b", routine(2.0), None, stamp())
    with pytest.raises(FileNotFoundError, match="no such"):
        Shelf(tmp_path, routines.kind()).load("nope")
    data = bytearray((tmp_path / "a.samples.bin").read_bytes())
    data[100] ^= 1
    (tmp_path / "a.samples.bin").write_bytes(bytes(data))
    with pytest.raises(RoutineError, match="hash"):
        Shelf(tmp_path, routines.kind()).load("a")
    (tmp_path / "a.samples.bin").write_bytes(bytes(data) + b"\0")
    with pytest.raises(RoutineError, match="bytes"):
        Shelf(tmp_path, routines.kind()).load("a")
    (tmp_path / "a.samples.bin").unlink()
    with pytest.raises(RoutineError, match="missing"):
        Shelf(tmp_path, routines.kind()).load("a")
    doc = json.loads((tmp_path / "b.routine.json").read_text())
    (tmp_path / "b.routine.json").write_text(json.dumps({**doc, "name": "other"}))
    with pytest.raises(RoutineError, match="says it is 'other'"):
        Shelf(tmp_path, routines.kind()).load("b")
    (tmp_path / "b.routine.json").write_text(json.dumps({**doc, "schema": "sp2.routine/9"}))
    with pytest.raises(RoutineError, match="schema"):
        Shelf(tmp_path, routines.kind()).load("b")
    (tmp_path / "b.routine.json").write_text(json.dumps(doc).replace('"n": 51', '"n": NaN'))
    with pytest.raises(RoutineError, match="NaN"):
        Shelf(tmp_path, routines.kind()).load("b")
    (tmp_path / "b.routine.json").write_text("x" * (store.MAX_DOC_BYTES + 1))
    with pytest.raises(RoutineError, match="most read"):
        Shelf(tmp_path, routines.kind()).load("b")


def test_the_listing_is_newest_first_and_shows_a_broken_routine_instead_of_hiding_it(tmp_path):
    assert Shelf(tmp_path / "none", routines.kind()).listing() == []
    Shelf(tmp_path, routines.kind()).save("old", routine(1.0), None, stamp(), now=10.0)
    Shelf(tmp_path, routines.kind()).save("new", routine(2.0), None, stamp(), now=20.0)
    (tmp_path / "bad.routine.json").write_text("{")
    (tmp_path / ".x.routine.json.123.tmp").write_text("partial")
    got = Shelf(tmp_path, routines.kind()).listing()
    assert [d["name"] for d in got if "error" not in d] == ["new", "old"]
    broken = [d for d in got if "error" in d]
    assert [d["name"] for d in broken] == ["bad"] and "bad" in broken[0]["error"]


def test_delete_moves_both_files_to_the_trash_and_frees_the_name(tmp_path):
    r = routine()
    Shelf(tmp_path, routines.kind()).save("a", r, None, stamp())
    Shelf(tmp_path, routines.kind()).delete("a")
    assert not (tmp_path / "a.routine.json").exists() and not (tmp_path / "a.samples.bin").exists()
    (trashed,) = list((tmp_path / ".trash").iterdir())
    assert sorted(f.name for f in trashed.iterdir()) == ["a.routine.json", "a.samples.bin"] and trashed.name.endswith(
        "-a"
    )
    assert Shelf(tmp_path, routines.kind()).listing() == []
    Shelf(tmp_path, routines.kind()).save("a", r, None, stamp())  # the name and the numbers are free again
    Shelf(tmp_path, routines.kind()).delete("a")
    assert len(list((tmp_path / ".trash").iterdir())) == 2  # a second trash folder, the first untouched
    with pytest.raises(FileNotFoundError, match="no such"):
        Shelf(tmp_path, routines.kind()).delete("a")


def test_a_delete_that_cannot_finish_puts_the_routine_back(tmp_path, monkeypatch):
    import os

    Shelf(tmp_path, routines.kind()).save("a", routine(), None, stamp())
    real, calls = os.replace, []

    def flaky(a, b):
        calls.append(a)
        if len(calls) == 2:
            raise OSError("another volume")
        real(a, b)

    monkeypatch.setattr(os, "replace", flaky)
    with pytest.raises(OSError, match="another volume"):
        Shelf(tmp_path, routines.kind()).delete("a")
    monkeypatch.undo()
    assert Shelf(tmp_path, routines.kind()).load("a")[1].id == routine().id and not list(
        (tmp_path / ".trash").iterdir()
    )


def test_a_listing_survives_a_document_it_cannot_read_and_one_without_a_created_time(tmp_path, monkeypatch):
    root = tmp_path / "r"
    Shelf(root, routines.kind()).save("a", routine(), None, stamp(), now=1.0)
    (root / "b.routine.json").write_text(
        json.dumps({**model.meta_of(routines.kind(), "b", routine(2.0), None, stamp()), "created": "x"})
    )
    (root / "c.routine.json").write_text("{}")
    names = [d["name"] for d in Shelf(root, routines.kind()).listing()]
    assert sorted(names) == ["a", "b", "c"]
    real = Shelf.meta

    def deny(shelf, name):
        if name == "a":
            raise PermissionError("no")
        return real(shelf, name)

    monkeypatch.setattr(Shelf, "meta", deny)
    got = {d["name"]: d for d in Shelf(root, routines.kind()).listing()}
    assert "error" in got["a"] and sorted(got) == ["a", "b", "c"]


def _race(tmp_path, jobs):
    """Each of `jobs` (name, routine) saved by a thread of its own, started together (two hubs' pages saving into one folder): the results, in order."""
    out: list = [None] * len(jobs)
    gate = threading.Barrier(len(jobs))

    def go(i, name, r):
        gate.wait()
        try:
            out[i] = Shelf(tmp_path, routines.kind()).save(name, r, None, stamp())
        except NameTaken as e:
            out[i] = e

    threads = [threading.Thread(target=go, args=(i, n, r)) for i, (n, r) in enumerate(jobs)]
    for t in threads:
        t.start()
    for t in threads:
        t.join()
    return out


@pytest.mark.parametrize("round_", range(5))
def test_two_hubs_saving_one_name_leave_one_routine_and_one_is_told_the_name_is_taken(tmp_path, round_):
    got = _race(tmp_path, [("same", routine(1.0 + round_)), ("same", routine(7.0 + round_))])
    assert sum(isinstance(g, NameTaken) for g in got) == 1 and sum(isinstance(g, dict) for g in got) == 1
    assert [d["name"] for d in Shelf(tmp_path, routines.kind()).listing()] == ["same"] and "error" not in Shelf(
        tmp_path, routines.kind()
    ).listing()[0]
    Shelf(tmp_path, routines.kind()).load("same")  # the winner is whole: its table agrees with its document


@pytest.mark.parametrize("round_", range(5))
def test_two_hubs_saving_one_routine_under_two_names_store_it_once(tmp_path, round_):
    r = routine(2.0 + round_)
    got = _race(tmp_path, [("first", r), ("second", r)])
    assert (
        sum(isinstance(g, NameTaken) for g in got) == 1 and len(Shelf(tmp_path, routines.kind()).listing()) == 1
    )  # (the id check and the write are one step)
    loser = next(g for g in got if isinstance(g, NameTaken))
    assert loser.existing == Shelf(tmp_path, routines.kind()).listing()[0]["name"]


def test_a_routine_one_hub_saved_is_listed_and_deleted_by_another(tmp_path):
    """The folder is the catalogue: nothing is kept per process (a second process reads the same files, a delete there is a delete here)."""
    Shelf(tmp_path, routines.kind()).save("a", routine(), None, stamp())
    assert [d["name"] for d in Shelf(tmp_path, routines.kind()).listing()] == ["a"]
    Shelf(tmp_path, routines.kind()).delete("a")
    assert Shelf(tmp_path, routines.kind()).listing() == [] and any((tmp_path / store.TRASH).iterdir())
