"""The run tape (host/tape.py, sp2.tape/1; docs/unify-plan/07 P4.3b): the writer's format and drop accounting (moved from
test_legs_record.py), the tape/0 files of the first runs read as the current format, one header builder for the provenance, the
legs-record shim, and the import rule (a tape reader never loads a simulator)."""

import json
import subprocess
import sys
import threading
import time
from pathlib import Path

import numpy as np
import pytest

from host import tape, tapestat

ROOT = Path(__file__).resolve().parent.parent
FIX = ROOT / "tests" / "fixtures" / "tape0"


def test_run_writer_lines_are_byte_identical_to_the_old_format(tmp_path):
    w = tape.RunWriter(str(tmp_path / "run.jsonl"))
    w.line("header", wall=1.5, t=2.0, th0=[1.0, 2.0])
    w.line("tick", t=2.005, theta_cmd=None, g474_t=[None, 3.25])
    w.close("end", phase="done", why="", wall=9.0, t=3.0, prog=1.0)
    assert w.join(10)
    text = open(tmp_path / "run.jsonl").read()
    head = json.dumps({"kind": "header", "wall": 1.5, "t": 2.0, "th0": [1.0, 2.0]}) + "\n"
    tick = json.dumps({"kind": "tick", "t": 2.005, "theta_cmd": None, "g474_t": [None, 3.25]}) + "\n"
    end = json.dumps({"kind": "end", "phase": "done", "why": "", "wall": 9.0, "t": 3.0, "prog": 1.0, "dropped": 0}) + "\n"
    assert text == head + tick + end


def test_run_writer_never_blocks_the_tick_and_counts_drops(tmp_path, monkeypatch):
    monkeypatch.setattr(tape, "QUEUE", 4)
    gate = threading.Event()
    real_emit = tape.RunWriter._emit

    def stalled(self, kind, fields):  # a disk that does not answer until released
        gate.wait(30)
        real_emit(self, kind, fields)

    monkeypatch.setattr(tape.RunWriter, "_emit", stalled)
    w = tape.RunWriter(str(tmp_path / "run.jsonl"))
    t0 = time.monotonic()
    for i in range(50):  # the tick queues 50 lines against a queue of 4 and a stalled writer
        w.line("tick", i=i)
    assert time.monotonic() - t0 < 1.0  # never waited on the disk
    assert w.dropped >= 40
    dropped_before_close = w.dropped
    gate.set()
    w.close("end", phase="aborted", why="test")
    assert w.join(10)
    rows = [json.loads(x) for x in open(tmp_path / "run.jsonl")]
    assert rows[-1]["kind"] == "end" and rows[-1]["dropped"] == dropped_before_close
    assert len(rows) - 1 + dropped_before_close == 50  # every tick line is written or counted as dropped


def test_unknown_header_and_end_keys_are_ignored(tmp_path):
    # a file with the additive keys (git, calibration_sha, hz; loop_*, overruns, dropped) reads like one without them
    base = [{"kind": "header", "t": 0.0, "th0": [0.0] * 6, "to": [1.0] * 6, "mode": "arrive", "dur": 1.0, "gate": "x", "wall": 0.0},
            {"kind": "tick", "t": 0.0, "phase": "running", "prog": 0.0, "theta_cmd": [0.0] * 6, "theta_read": [0.0] * 6},
            {"kind": "tick", "t": 0.5, "phase": "running", "prog": 0.5, "theta_cmd": [0.5] * 6, "theta_read": [0.5] * 6},
            {"kind": "end", "phase": "done", "why": "", "wall": 1.0, "t": 1.0, "prog": 1.0}]
    extra = [{**base[0], "git": "abc-dirty", "calibration_sha": "ff" * 32, "hz": 200.0},
             base[1], base[2], {**base[3], "loop_ms_max": 6.0, "loop_ms_mean": 5.0, "overruns": 1, "loops": 300, "dropped": 2}]
    a, b = tmp_path / "plain.jsonl", tmp_path / "extra.jsonl"
    a.write_text("".join(json.dumps(x) + "\n" for x in base))
    b.write_text("".join(json.dumps(x) + "\n" for x in extra))
    ra, rb = tape.read(str(a)), tape.read(str(b))
    assert rb.header["git"] == "abc-dirty" and rb.end is not None and rb.end["overruns"] == 1
    assert np.array_equal(tapestat.command(ra), tapestat.command(rb))
    assert tapestat.recording_hash(ra) == tapestat.recording_hash(rb)


def test_v0_files_read_as_tape0():
    for name in ("scalar_to", "no_mode", "proto_latest"):
        rec = tape.read(str(FIX / f"{name}.jsonl"))
        assert rec.schema == tape.LEGACY
        assert len(rec.header["to"]) == 6 and rec.header["mode"] in {"arrive", "roundtrip", "traj"}
        assert rec.end is not None and rec.end["dropped"] is None  # the end line of a tape/0 file has no drop count
    assert tape.read(str(FIX / "no_mode.jsonl")).header["mode"] == "roundtrip"  # from its shape's text
    assert tape.read(str(FIX / "scalar_to.jsonl")).header["to"] == [70.0] * 6  # a scalar `to`: one angle for all six legs


def test_header_has_the_provenance_keys_from_one_builder(monkeypatch):
    monkeypatch.setattr(tape, "static_provenance", lambda: {"git": "g", "host_role": None, "rig_sha": None, "robot_hash": None,
                                                           "crank_mm": 108.6})
    monkeypatch.setattr(tape, "calibration_identity", lambda: {"calibration_sha": "c" * 64})
    h = tape.header("legs-run", channels={}, machine="emu", scale=0.25, hz=200.0, fw=1, cfg=2, to=[1.0])
    assert {"schema", "run_kind", "channels", "git", "calibration_sha", "machine", "rig", "scale", "hz", "fw", "cfg"} <= h.keys()
    assert h["schema"] == tape.SCHEMA and h["run_kind"] == "legs-run" and h["to"] == [1.0]


def test_legs_record_shim_reexports():
    from host.legs import record

    assert record.RunWriter is tape.RunWriter and record.read is tape.read and record.command_hash is tape.command_hash
    assert record.REPLAY_DT == tape.REPLAY_DT and record.recording_hash is tapestat.recording_hash and record.stat_of is tapestat.stat_of
    assert record.command is tapestat.command


def test_tape_modules_import_no_simulator():
    code = ("import importlib, sys\n"
            "for m in ('host.tape', 'host.tapeout'): importlib.import_module(m)\n"
            "print(sorted(m for m in ('mujoco', 'coal', 'scipy', 'numba') if m in sys.modules))")
    r = subprocess.run([sys.executable, "-I", "-c", "import sys; sys.path.insert(0, %r)\n%s" % (str(ROOT), code)],
                       capture_output=True, text=True, cwd=ROOT)
    assert r.returncode == 0, r.stderr[-800:]
    assert r.stdout.strip() == "[]", r.stdout.strip()


def test_write_run_is_exclusive_and_atomic(tmp_path, monkeypatch):
    import os

    from host.tapeout import write_run
    from tests.test_ident_from_tape import HDR, _run

    run = _run()
    final = tmp_path / "x.tape.jsonl.gz"
    write_run(final, HDR, run, trim=None, loop=None, ended="done")
    with pytest.raises(FileExistsError):  # a recording is never replaced
        write_run(final, HDR, run, trim=None, loop=None, ended="done")

    def broken(src, dst):  # the rename fails: the partial file goes, the final name stays unwritten
        raise OSError("disk gone")

    monkeypatch.setattr(os, "replace", broken)
    other = tmp_path / "y.tape.jsonl.gz"
    with pytest.raises(OSError, match="disk gone"):
        write_run(other, HDR, run, trim=None, loop=None, ended="done")
    assert not other.exists() and not (tmp_path / "y.tape.jsonl.gz.part").exists()
