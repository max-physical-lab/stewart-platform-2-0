"""#214: a unit that is itself a primitive (a def named as one, e.g. caltrim.trim) is a writer whatever its body calls. Dropping its Stop
admission (the commit) must leave it an unguarded writer, which the exact-list test then reports. Before this the guard saw only the calls in
a body: a trim whose memory write called no primitive was no writer at all, and its commit could go with the guard green."""

from __future__ import annotations

from tests import test_write_path_guard as guard


def test_a_trim_with_its_commit_removed_is_an_unguarded_writer(tmp_path, monkeypatch):
    rel = "host/calrun/caltrim.py"
    src = (guard.ROOT / rel).read_text()
    mutated = src.replace("live.stops.commit(epoch, s.runner.lock, write, trim=True)", "write()")
    assert mutated != src, "the commit line moved: update this mutation"
    (tmp_path / rel).parent.mkdir(parents=True)
    (tmp_path / rel).write_text(mutated)
    monkeypatch.setattr(guard, "ROOT", tmp_path)
    monkeypatch.setattr(guard, "SCANNED", [rel])
    found = guard.writers_by_unit()
    assert found.get((rel, "trim")) is False, f"caltrim.trim without its commit is not an unguarded writer: {found}"


def test_the_real_caltrim_trim_is_a_guarded_writer():
    """The trim's memory write is admitted by its Stop check (the commit under the runner's lock): the guard sees that commit."""
    assert guard.writers_by_unit()[("host/calrun/caltrim.py", "trim")] is True
