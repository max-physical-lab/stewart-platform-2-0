"""The run tape (host/tapes/tape.py, sp2.tape/1): the tape/0 files of the first runs read as the current format, one header builder for the provenance, the
legs-record shim, and the import rule (a tape reader never loads a simulator)."""

import json
import subprocess
import sys
from pathlib import Path

import numpy as np
import pytest

from host.tapes import mcaptape, tape, tapestat

ROOT = Path(__file__).resolve().parent.parent
FIX = ROOT / "tests" / "fixtures" / "tape0"


def test_unknown_header_and_end_keys_are_ignored(tmp_path):
    # a file with the additive keys (git, calibration_sha, hz; loop_*, overruns, dropped) reads like one without them
    base = [
        {
            "kind": "header",
            "t": 0.0,
            "th0": [0.0] * 6,
            "to": [1.0] * 6,
            "mode": "arrive",
            "dur": 1.0,
            "gate": "x",
            "wall": 0.0,
        },
        {"kind": "tick", "t": 0.0, "phase": "running", "prog": 0.0, "theta_cmd": [0.0] * 6, "theta_read": [0.0] * 6},
        {"kind": "tick", "t": 0.5, "phase": "running", "prog": 0.5, "theta_cmd": [0.5] * 6, "theta_read": [0.5] * 6},
        {"kind": "end", "phase": "done", "why": "", "wall": 1.0, "t": 1.0, "prog": 1.0},
    ]
    extra = [
        {**base[0], "git": "abc-dirty", "calibration_sha": "ff" * 32, "hz": 200.0},
        base[1],
        base[2],
        {**base[3], "loop_ms_max": 6.0, "loop_ms_mean": 5.0, "overruns": 1, "loops": 300, "dropped": 2},
    ]
    a, b = tmp_path / "plain.jsonl", tmp_path / "extra.jsonl"
    a.write_text("".join(json.dumps(x) + "\n" for x in base))
    b.write_text("".join(json.dumps(x) + "\n" for x in extra))
    ra, rb = tape.read(str(a)), tape.read(str(b))
    assert rb.header["git"] == "abc-dirty" and rb.end is not None and rb.end["overruns"] == 1
    assert np.array_equal(tapestat.command(ra), tapestat.command(rb))
    assert tapestat.recording_hash(ra) == tapestat.recording_hash(rb)


def test_v0_files_read_as_tape0_and_an_unknown_schema_is_refused(tmp_path):
    for name in ("scalar_to", "no_mode", "proto_latest"):
        rec = tape.read(str(FIX / f"{name}.jsonl"))
        assert rec.schema == tape.LEGACY
        assert len(rec.header["to"]) == 6 and rec.header["mode"] in {"arrive", "roundtrip", "traj"}
        assert rec.end is not None and rec.end["dropped"] is None  # the end line of a tape/0 file has no drop count
    assert tape.read(str(FIX / "no_mode.jsonl")).header["mode"] == "roundtrip"  # from its shape's text
    assert (
        tape.read(str(FIX / "scalar_to.jsonl")).header["to"] == [70.0] * 6
    )  # a scalar `to`: one angle for all six legs
    newer = tmp_path / "newer.jsonl"
    newer.write_text(json.dumps({"kind": "header", "schema": "sp2.tape/9"}) + "\n")
    with pytest.raises(ValueError, match=rf"{newer}: schema 'sp2.tape/9': this version reads '{tape.SCHEMA}'"):
        tape.read(str(newer))


def test_header_has_the_provenance_keys_from_one_builder(monkeypatch):
    monkeypatch.setattr(
        tape,
        "static_provenance",
        lambda: {"git": "g", "host_role": None, "rig_sha": None, "robot_hash": None, "crank_mm": 108.6},
    )
    monkeypatch.setattr(tape, "calibration_identity", lambda: {"calibration_sha": "c" * 64})
    h = tape.header("legs-run", channels={}, machine="emu", scale=0.25, hz=200.0, fw=1, cfg=2, to=[1.0])
    assert {
        "schema",
        "run_kind",
        "channels",
        "git",
        "calibration_sha",
        "machine",
        "rig",
        "scale",
        "hz",
        "fw",
        "cfg",
    } <= h.keys()
    assert h["schema"] == tape.SCHEMA and h["run_kind"] == "legs-run" and h["to"] == [1.0]


def test_tape_modules_import_no_simulator():
    code = "import importlib, sys\nfor m in ('host.tapes.tape', 'host.tapes.tapeout'): importlib.import_module(m)\nprint(sorted(m for m in ('mujoco', 'coal', 'scipy', 'numba') if m in sys.modules))"
    r = subprocess.run(
        [sys.executable, "-I", "-c", "import sys; sys.path.insert(0, %r)\n%s" % (str(ROOT), code)],
        capture_output=True,
        text=True,
        cwd=ROOT,
    )
    assert r.returncode == 0, r.stderr[-800:]
    assert r.stdout.strip() == "[]", r.stdout.strip()


def test_write_run_is_exclusive_and_atomic(tmp_path, monkeypatch):
    import os

    from host.tapes.tapeout import write_run
    from tests.test_ident_from_tape import HDR, make_run

    run = make_run()
    final = tmp_path / "x.tape.mcap"
    write_run(final, HDR, run, trim=None, loop=None, ended="done")
    with pytest.raises(FileExistsError):  # a recording is never replaced
        write_run(final, HDR, run, trim=None, loop=None, ended="done")

    def broken(
        src, dst
    ):  # the commit (an exclusive link of the hidden temporary) fails: the temporary goes, the name stays unwritten
        raise OSError("disk gone")

    monkeypatch.setattr(os, "link", broken)
    other = tmp_path / "y.tape.mcap"
    with pytest.raises(OSError, match="disk gone"):
        write_run(other, HDR, run, trim=None, loop=None, ended="done")
    assert not other.exists() and os.listdir(tmp_path) == ["x.tape.mcap"]  # no hidden temporary left behind


def test_a_run_file_stays_readable_after_a_crash_mid_run(tmp_path):
    """The tape is a stream: a process that dies before the file is finished keeps every chunk written before (the raw record is never lost
    to a rename); only the chunk being filled is lost."""
    path = tmp_path / "run.mcap"
    with open(path, "wb") as f:
        w = mcaptape.Stream(f, chunk_size=1024)
        w.add({"kind": "header", "schema": tape.SCHEMA, "run_kind": "t", "channels": {}, "t": 0.0})
        for i in range(200):
            w.add({"kind": "tick", "t": i * 0.005, "theta_cmd": [0.0] * 6, "theta_read": [0.0] * 6, "phase": "running"})
        f.flush()
        rec = tape.read(str(path))  # no finish: the file as it stands is the record
    assert rec.header["run_kind"] == "t" and 150 <= len(rec.ticks) < 200 and rec.end is None


def test_a_tick_without_a_finite_time_refuses_the_file(tmp_path):
    """#1382: a clock fault writes a tick's time as null (or NaN). Every reader that takes a tick's time reads through here, so the file is
    refused here, by the kept-ticks path and by the streaming one alike, naming the file and the tick."""
    path = tmp_path / "run.jsonl"
    lines = [
        {"kind": "header", "schema": tape.SCHEMA},
        {"kind": "tick", "t": 0.0, "phase": "running"},
        {"kind": "tick", "t": None, "phase": "running"},
    ]
    path.write_text("\n".join(json.dumps(x) for x in lines) + "\n")
    with pytest.raises(ValueError, match=rf"{path}: tick 1 has no finite time \(t=None\)"):
        tape.read(str(path))
    with pytest.raises(ValueError, match=r"tick 1 has no finite time"):
        tape.read(str(path), on_tick=lambda d: None)
    nan = tmp_path / "nan.jsonl"
    nan.write_text(json.dumps(lines[0]) + "\n" + json.dumps({"kind": "tick", "t": float("nan")}) + "\n")
    with pytest.raises(ValueError, match=r"tick 0 has no finite time \(t=nan\)"):
        tape.read(str(nan))
