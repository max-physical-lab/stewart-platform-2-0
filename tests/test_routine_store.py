"""host/routines/store.py: two files per routine, written exclusively samples first, read back only after their size, schema and hash agree; delete moves."""

import json

import numpy as np
import pytest

from host.routines import model, store
from host.routines.model import RoutineError
from host.routines.store import NameTaken


def routine(a=5.0, n=51):
    rows = np.zeros((n, 6))
    rows[1:, 2] = a * np.sin(np.arange(1, n) * 0.1)
    return model.from_offsets(rows, 10_000)


def test_save_then_load_round_trips_the_table_and_the_document(tmp_path):
    r = routine()
    doc = store.save(tmp_path / "r", "sine", r, {"gen": "sweep"}, now=100.0)
    assert sorted(f.name for f in (tmp_path / "r").iterdir()) == ["sine.routine.json", "sine.samples.bin"]
    assert (tmp_path / "r" / "sine.samples.bin").stat().st_size == 51 * 6 * 4
    got_doc, got = store.load(tmp_path / "r", "sine")
    assert got_doc == doc == store.meta(tmp_path / "r", "sine") and got.id == r.id and np.array_equal(got.samples, r.samples) and got.dt_us == 10_000
    assert json.loads((tmp_path / "r" / "sine.routine.json").read_text())["recipe"] == {"gen": "sweep"}


def test_a_taken_name_and_a_saved_routine_are_refused_and_nothing_is_written_over(tmp_path):
    r = routine()
    store.save(tmp_path, "a", r, None)
    before = (tmp_path / "a.samples.bin").read_bytes()
    with pytest.raises(NameTaken, match="taken") as e:
        store.save(tmp_path, "a", routine(2.0), None)
    assert e.value.existing == "a" and (tmp_path / "a.samples.bin").read_bytes() == before
    with pytest.raises(NameTaken, match="already saved as 'a'") as e:
        store.save(tmp_path, "b", r, None)  # the same numbers under another name
    assert e.value.existing == "a" and not (tmp_path / "b.samples.bin").exists()
    (tmp_path / "left.samples.bin").write_bytes(b"x")  # a table left by a crash before its document
    with pytest.raises(NameTaken, match="left.samples.bin"):
        store.save(tmp_path, "left", routine(3.0), None)


def test_a_failed_document_write_takes_its_table_back(tmp_path, monkeypatch):
    from core import durable

    real = durable.write_file

    def flaky(path, write, **kw):
        if str(path).endswith(".routine.json"):
            raise OSError("disk full")
        return real(path, write, **kw)

    monkeypatch.setattr(durable, "write_file", flaky)
    with pytest.raises(OSError, match="disk full"):
        store.save(tmp_path, "a", routine(), None)
    assert list(tmp_path.iterdir()) == []


@pytest.mark.parametrize("bad", ["", "../x", "a/b", ".hidden", "x" * 41, 3, None])
def test_a_name_is_a_record_name_of_at_most_forty(tmp_path, bad):
    with pytest.raises(RoutineError, match="routine name"):
        store.save(tmp_path, bad, routine(), None)
    with pytest.raises(RoutineError, match="routine name"):
        store.load(tmp_path, bad)


def test_what_is_read_back_is_checked(tmp_path):
    store.save(tmp_path, "a", routine(), None)
    store.save(tmp_path, "b", routine(2.0), None)
    with pytest.raises(FileNotFoundError, match="no such"):
        store.load(tmp_path, "nope")
    data = bytearray((tmp_path / "a.samples.bin").read_bytes())
    data[100] ^= 1
    (tmp_path / "a.samples.bin").write_bytes(bytes(data))
    with pytest.raises(RoutineError, match="hash"):
        store.load(tmp_path, "a")
    (tmp_path / "a.samples.bin").write_bytes(bytes(data) + b"\0")
    with pytest.raises(RoutineError, match="bytes"):
        store.load(tmp_path, "a")
    (tmp_path / "a.samples.bin").unlink()
    with pytest.raises(RoutineError, match="missing"):
        store.load(tmp_path, "a")
    doc = json.loads((tmp_path / "b.routine.json").read_text())
    (tmp_path / "b.routine.json").write_text(json.dumps({**doc, "name": "other"}))
    with pytest.raises(RoutineError, match="says it is 'other'"):
        store.load(tmp_path, "b")
    (tmp_path / "b.routine.json").write_text(json.dumps({**doc, "schema": "sp2.routine/9"}))
    with pytest.raises(RoutineError, match="schema"):
        store.load(tmp_path, "b")
    (tmp_path / "b.routine.json").write_text(json.dumps(doc).replace('"n": 51', '"n": NaN'))
    with pytest.raises(RoutineError, match="NaN"):
        store.load(tmp_path, "b")
    (tmp_path / "b.routine.json").write_text("x" * (store.MAX_DOC_BYTES + 1))
    with pytest.raises(RoutineError, match="most read"):
        store.load(tmp_path, "b")


def test_the_listing_is_newest_first_and_shows_a_broken_routine_instead_of_hiding_it(tmp_path):
    assert store.listing(tmp_path / "none") == []
    store.save(tmp_path, "old", routine(1.0), None, now=10.0)
    store.save(tmp_path, "new", routine(2.0), None, now=20.0)
    (tmp_path / "bad.routine.json").write_text("{")
    (tmp_path / ".x.routine.json.123.tmp").write_text("partial")
    got = store.listing(tmp_path)
    assert [d["name"] for d in got if "error" not in d] == ["new", "old"]
    broken = [d for d in got if "error" in d]
    assert [d["name"] for d in broken] == ["bad"] and "bad" in broken[0]["error"]


def test_delete_moves_both_files_to_the_trash_and_frees_the_name(tmp_path):
    r = routine()
    store.save(tmp_path, "a", r, None)
    store.delete(tmp_path, "a")
    assert not (tmp_path / "a.routine.json").exists() and not (tmp_path / "a.samples.bin").exists()
    (trashed,) = list((tmp_path / ".trash").iterdir())
    assert sorted(f.name for f in trashed.iterdir()) == ["a.routine.json", "a.samples.bin"] and trashed.name.endswith("-a")
    assert store.listing(tmp_path) == []
    store.save(tmp_path, "a", r, None)  # the name and the numbers are free again
    store.delete(tmp_path, "a")
    assert len(list((tmp_path / ".trash").iterdir())) == 2  # a second trash folder, the first untouched
    with pytest.raises(FileNotFoundError, match="no such"):
        store.delete(tmp_path, "a")


def test_a_delete_that_cannot_finish_puts_the_routine_back(tmp_path, monkeypatch):
    import os

    store.save(tmp_path, "a", routine(), None)
    real, calls = os.replace, []

    def flaky(a, b):
        calls.append(a)
        if len(calls) == 2:
            raise OSError("another volume")
        real(a, b)

    monkeypatch.setattr(os, "replace", flaky)
    with pytest.raises(OSError, match="another volume"):
        store.delete(tmp_path, "a")
    monkeypatch.undo()
    assert store.load(tmp_path, "a")[1].id == routine().id and not list((tmp_path / ".trash").iterdir())


def test_a_listing_survives_a_document_it_cannot_read_and_one_without_a_created_time(tmp_path, monkeypatch):
    root = tmp_path / "r"
    store.save(root, "a", routine(), None, now=1.0)
    (root / "b.routine.json").write_text(json.dumps({**model.meta_of("b", routine(2.0), None), "created": "x"}))
    (root / "c.routine.json").write_text("{}")
    names = [d["name"] for d in store.listing(root)]
    assert sorted(names) == ["a", "b", "c"]
    real = store._read_doc

    def deny(r, name):
        if name == "a":
            raise PermissionError("no")
        return real(r, name)

    monkeypatch.setattr(store, "_read_doc", deny)
    got = {d["name"]: d for d in store.listing(root)}
    assert "error" in got["a"] and sorted(got) == ["a", "b", "c"]
