"""tools/calimport.py: felix's hand-made calibration snapshots enter the history as rev-0 imports, bytes verbatim, in mtime order, once."""

import fcntl
import importlib.util
import json
import os
from pathlib import Path

import pytest

from host import calhist
from host.calstore import CalStore
from tests.conftest import ROOT

spec = importlib.util.spec_from_file_location("calimport", ROOT / "tools" / "calimport.py")
assert spec is not None and spec.loader is not None
calimport = importlib.util.module_from_spec(spec)
spec.loader.exec_module(calimport)

BASE = 1_800_000_000  # the fixture's mtimes, set out of name order on purpose
FULL = {"version": 1, "legmap": [2, 1, 3, 4, 5, 6], "sign": [1, 1, 1, 1, -1, 1], "turns": [0, 1, -2, 0, 0, 3],
        "zero": [0.01, -0.02, 0.0, 0.003, 0.0, -0.1], "current_ma": [1000] * 6, "meta": {"measured": False}, "signed_off": True}
OLD = {k: v for k, v in FULL.items() if k != "current_ma"}  # (12 of felix's 17 snapshots have no current_ma)
FILES = [  # (path under DIR, mtime offset, content): the import order is by offset, not by name
    ("calibrations/b.json", 50, {"version": 1, "sign": [1, 1, 1, 1, 1, 1]}),
    ("calibration.pre-skiptest-20261128.json", 100, FULL),
    ("calibrations/a.json", 200, OLD),
    ("calibration.pre-board-20261128.json", 300, FULL),
    ("calibrations/c.json", 400, FULL),
]


def make_felix(tmp_path: Path) -> tuple[Path, list[Path]]:
    """A DIR like felix's ~/tmp/sp2, the files in import (mtime) order. Their bytes are not canonical JSON: they are kept as written."""
    src = tmp_path / "sp2"
    out = []
    for rel, off, doc in FILES:
        p = src / rel
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_bytes(json.dumps({**doc, "note": rel}, indent=2).encode())  # (distinct bytes per file: no sha256 dedupe)
        os.utime(p, (BASE + off, BASE + off))
        out.append(p)
    return src, out


def hdir_of(into: Path) -> Path:
    return CalStore(into).history_dir


def test_import_preserves_bytes_and_order(tmp_path):
    src, files = make_felix(tmp_path)
    before = {p: (p.read_bytes(), p.stat().st_mtime_ns, p.stat().st_size) for p in files}
    into = tmp_path / "state" / "calibration.json"
    assert calimport.main(["--from", str(src), "--into", str(into)]) == 0
    imports = [e for e in calhist.history(hdir_of(into), 0) if e.import_seq is not None]
    assert [e.import_seq for e in imports] == [1, 2, 3, 4, 5]
    assert [calhist.read_entry(e) for e in imports] == [before[p][0] for p in files]  # bytes verbatim, mtime order
    assert all(e.rev == 0 and p.name in e.file.name for e, p in zip(imports, files))
    assert {p: (p.read_bytes(), p.stat().st_mtime_ns, p.stat().st_size) for p in files} == before  # sources untouched
    assert not into.exists()  # the live file is not written


def test_import_is_idempotent(tmp_path, capsys):
    src, files = make_felix(tmp_path)
    into = tmp_path / "state" / "calibration.json"
    assert calimport.main(["--from", str(src), "--into", str(into)]) == 0
    hdir = hdir_of(into)
    listing, index = sorted(p.name for p in hdir.iterdir()), (hdir / calhist.INDEX).read_text()
    capsys.readouterr()
    assert calimport.main(["--from", str(src), "--into", str(into), "--dry"]) == 0
    assert capsys.readouterr().out.count("imported as import-") == 5  # the dry run reports what is already there
    assert calimport.main(["--from", str(src), "--into", str(into)]) == 0
    assert "0 imported, 5 already there" in capsys.readouterr().out
    assert sorted(p.name for p in hdir.iterdir()) == listing and (hdir / calhist.INDEX).read_text() == index


def test_dry_writes_nothing(tmp_path, capsys):
    src, files = make_felix(tmp_path)
    st = tmp_path / "st"
    st.mkdir()
    (st / "sentinel").write_bytes(b"state")  # an existing state dir: a dry run may not add to it
    into = st / "calibration.json"
    assert calimport.main(["--from", str(src), "--into", str(into), "--dry"]) == 0
    out = capsys.readouterr().out
    assert out.count("new: import-") == 5 and "5 sources" in out
    assert sorted(p.name for p in st.iterdir()) == ["sentinel"] and (st / "sentinel").read_bytes() == b"state"  # no history, no lock file


def test_import_does_not_validate_key_sets(tmp_path):
    src = tmp_path / "sp2"
    (src / "calibrations").mkdir(parents=True)
    p = src / "calibrations" / "old.json"
    p.write_bytes(b'{"version": 1, "sign": [1, 1, 1, 1, -1, 1], "odd": true}')  # no legmap, turns, zero, current_ma
    os.utime(p, (1, 1))
    into = tmp_path / "state" / "calibration.json"
    assert calimport.main(["--from", str(src), "--into", str(into)]) == 0
    [e] = calhist.history(hdir_of(into), 0)
    assert calhist.read_entry(e) == p.read_bytes()


def test_import_takes_the_store_lock(tmp_path, capsys, monkeypatch):
    monkeypatch.setattr(calimport, "LOCK_TIMEOUT", 0.05)  # (the default waits 10 s)
    src, _ = make_felix(tmp_path)
    into = tmp_path / "state" / "calibration.json"
    into.parent.mkdir()
    fd = os.open(CalStore(into).lock_path, os.O_CREAT | os.O_RDWR)
    fcntl.flock(fd, fcntl.LOCK_EX)  # another open file description holds it: flock excludes it within this process too
    try:
        assert calimport.main(["--from", str(src), "--into", str(into)]) == 3
    finally:
        os.close(fd)
    assert "busy" in capsys.readouterr().err and not hdir_of(into).exists()
    assert calimport.main(["--from", str(src), "--into", str(into)]) == 0  # and it works once the lock is free


def test_torn_index_tail_loses_no_row(tmp_path, capsys):
    """A crash cut the last index row (no newline): the next import starts a new line, so its row survives, and seqs stay unique."""
    src, _ = make_felix(tmp_path)
    into = tmp_path / "state" / "calibration.json"
    assert calimport.main(["--from", str(src), "--into", str(into)]) == 0
    hdir = hdir_of(into)
    idx = hdir / calhist.INDEX
    lines = idx.read_text().splitlines(keepends=True)
    idx.write_text("".join(lines[:-1]) + lines[-1][:25])  # the last row, cut short, no newline
    extra = src / "calibrations" / "d.json"
    extra.write_bytes(b'{"version": 1, "extra": true}')
    os.utime(extra, (BASE + 500, BASE + 500))
    assert calimport.main(["--from", str(src), "--into", str(into)]) == 0
    assert "1 imported, 5 already there" in capsys.readouterr().out
    assert [e.import_seq for e in calhist.history(hdir, 0) if e.import_seq is not None] == [1, 2, 3, 4, 5, 6]
    assert sorted(r["import_seq"] for r in calhist._rows(hdir) if r.get("import_seq") is not None) == [1, 2, 3, 4, 6]  # (seq 5's row was the torn one)
    assert len(list(hdir.glob("import-*.json.gz"))) == 6


def test_refuses_a_non_object_before_writing_anything(tmp_path, capsys):
    src, _ = make_felix(tmp_path)
    bad = src / "calibrations" / "bad.json"
    bad.write_text("[1, 2]")
    os.utime(bad, (BASE + 1, BASE + 1))  # the oldest: it would be first if the run went on
    into = tmp_path / "state" / "calibration.json"
    assert calimport.main(["--from", str(src), "--into", str(into)]) == 2
    assert "not a JSON object" in capsys.readouterr().err and not hdir_of(into).exists()


@pytest.mark.parametrize("arg", ["missing", "empty"])
def test_bad_source_directory_is_refused(tmp_path, arg):
    src = tmp_path / "sp2"
    if arg == "empty":
        src.mkdir()
    assert calimport.main(["--from", str(src), "--into", str(tmp_path / "c.json"), "--dry"]) == 2
