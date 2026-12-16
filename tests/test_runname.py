"""A campaign's name (host/analysis/runname.py): made when none is given, refused when in use before anything is claimed or powered, and moved
aside (never deleted) with --overwrite."""

import re
import sys

import pytest

from core import paths
from host.analysis import imurec, runname
from host.client import api
from host.served import runbundle


@pytest.fixture(autouse=True)
def _state(tmp_path, monkeypatch):
    monkeypatch.setenv("SP2_STATE_DIR", str(tmp_path))


def _records(name):
    return [f"imu-{name}-0", f"imu-{name}-1"]


def _leftover(path):
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text("raw")
    return path


def test_no_name_makes_a_step_and_time_name_that_is_free():
    first = runname.settle(None, "level", paths.imu_dir, _records)
    assert re.fullmatch(r"level-\d{4}-\d{6}(-\d+)?", first)
    paths.imu_dir(first).mkdir(parents=True)
    assert runname.settle(None, "level", paths.imu_dir, _records) != first


def test_a_name_whose_folder_or_hub_recording_is_there_is_refused_with_the_ways_out():
    paths.imu_dir("a").mkdir(parents=True)
    with pytest.raises(SystemExit, match=r"'a' is in use .*nothing was powered or moved.*--overwrite"):
        runname.settle("a", "level", paths.imu_dir, _records)
    tape = _leftover(runbundle.tape_file("imu-b-1"))  # the folder is gone, a motion's recording is not
    with pytest.raises(SystemExit, match=r"'b' is in use"):
        runname.settle("b", "level", paths.imu_dir, _records)
    assert tape.read_text() == "raw" and runname.settle("c", "level", paths.imu_dir, _records) == "c"


def test_a_name_too_long_for_its_recordings_is_refused_before_anything():
    with pytest.raises(SystemExit, match="at most 64; nothing was powered or moved"):
        runname.settle("n" * 60, "level", paths.imu_dir, _records)


def test_overwrite_moves_the_old_files_to_the_trash_and_deletes_nothing():
    old = [
        _leftover(paths.imu_dir("a") / "holds.jsonl"),
        _leftover(runbundle.tape_file("imu-a-0")),
        _leftover(runbundle.doc_file("imu-a-1")),
    ]
    assert runname.settle("a", "level", paths.imu_dir, _records, overwrite=True) == "a"
    assert not paths.imu_dir("a").exists() and not old[1].exists() and not old[2].exists()
    (kept,) = runbundle.trash_dir().iterdir()
    assert sorted(f.relative_to(kept).as_posix() for f in kept.rglob("*") if f.is_file()) == [
        "a/holds.jsonl",
        "imu-a-0.tape.mcap",
        "imu-a-1.json",
    ]


def test_imurec_refuses_a_used_name_before_it_reaches_the_hub(monkeypatch):
    monkeypatch.setattr(api, "Client", lambda *a, **k: pytest.fail("the hub was reached: the name check came too late"))
    _leftover(runbundle.tape_file("imu-used-0"))  # a motion of the record step would record under this name
    monkeypatch.setattr(sys, "argv", ["imurec", "record", "used"])
    with pytest.raises(SystemExit, match="'used' is in use"):
        imurec.main()
