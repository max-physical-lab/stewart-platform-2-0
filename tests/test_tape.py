"""The run tape (host/tapes/tape.py, sp2.tape/1): the writer's format and drop accounting (moved from
test_legs_record (removed)), the tape/0 files of the first runs read as the current format, one header builder for the provenance, the
legs-record shim, and the import rule (a tape reader never loads a simulator)."""

import json
import queue
import subprocess
import sys
import threading
import time
from pathlib import Path

import numpy as np
import pytest

from host.tapes import tape, tapestat

ROOT = Path(__file__).resolve().parent.parent
FIX = ROOT / "tests" / "fixtures" / "tape0"


def test_run_writer_lines_are_byte_identical_to_the_old_format(tmp_path):
    w = tape.RunWriter(str(tmp_path / "run.jsonl"))
    w.line("header", wall=1.5, t=2.0, th0=[1.0, 2.0])
    w.line("tick", t=2.005, theta_cmd=None, g474_t=[None, 3.25])
    w.close("end", phase="done", why="", wall=9.0, t=3.0, prog=1.0)
    assert w.join(10) == ""  # the file is whole: no write error
    text = open(tmp_path / "run.jsonl").read()
    head = json.dumps({"kind": "header", "wall": 1.5, "t": 2.0, "th0": [1.0, 2.0]}) + "\n"
    tick = json.dumps({"kind": "tick", "t": 2.005, "theta_cmd": None, "g474_t": [None, 3.25]}) + "\n"
    end = json.dumps({"kind": "end", "phase": "done", "why": "", "wall": 9.0, "t": 3.0, "prog": 1.0, "dropped": 0}) + "\n"
    assert text == head + tick + end


def test_run_writer_never_blocks_the_tick_and_counts_drops(tmp_path, monkeypatch):
    monkeypatch.setattr(tape, "QUEUE", 4)
    held, gate = threading.Event(), threading.Event()
    expired = []  # set when the guard below runs out: the producer had waited on a stalled writer
    real_emit = tape.RunWriter.emit

    def stalled(self, kind, fields, **kw):  # a disk that does not answer until released (the close's `final` passes through)
        held.set()
        if not gate.wait(30):  # (a deadlock guard only: a producer that waits on the writer shows up in `expired`)
            expired.append(True)
        real_emit(self, kind, fields, **kw)

    monkeypatch.setattr(tape.RunWriter, "emit", stalled)
    w = tape.RunWriter(str(tmp_path / "run.jsonl"))
    w.line("tick", i=0)
    assert held.wait(30)  # the writer has taken line 0 and is stalled in the disk: from here until `gate` is set
    for i in range(1, 50):  # the tick queues 49 more against a queue of 4 and the stalled writer
        w.line("tick", i=i)
    # asserted while the writer is still stalled: the loop returned, the writer had not moved, and no producer waited on it
    assert held.is_set() and not gate.is_set() and not expired
    # the writer holds line 0 and the queue 4 (lines 1-4): lines 5-49, 45 of them, are dropped and counted
    assert w.dropped == 45
    dropped_before_close = w.dropped
    gate.set()
    w.close("end", phase="aborted", why="test")
    assert w.join(10) == ""  # the file is whole: no write error
    rows = [json.loads(x) for x in open(tmp_path / "run.jsonl")]
    assert rows[-1]["kind"] == "end", (rows[-3:], w.error, w.done)  # the failure shows the file's tail and the writer's state
    assert rows[-1]["dropped"] == dropped_before_close
    assert len(rows) - 1 + dropped_before_close == 50  # every tick line is written or counted as dropped


def test_unknown_header_and_end_keys_are_ignored(tmp_path):
    # a file with the additive keys (git, calibration_sha, hz; loop_*, overruns, dropped) reads like one without them
    base = [
        {"kind": "header", "t": 0.0, "th0": [0.0] * 6, "to": [1.0] * 6, "mode": "arrive", "dur": 1.0, "gate": "x", "wall": 0.0},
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


def test_v0_files_read_as_tape0():
    for name in ("scalar_to", "no_mode", "proto_latest"):
        rec = tape.read(str(FIX / f"{name}.jsonl"))
        assert rec.schema == tape.LEGACY
        assert len(rec.header["to"]) == 6 and rec.header["mode"] in {"arrive", "roundtrip", "traj"}
        assert rec.end is not None and rec.end["dropped"] is None  # the end line of a tape/0 file has no drop count
    assert tape.read(str(FIX / "no_mode.jsonl")).header["mode"] == "roundtrip"  # from its shape's text
    assert tape.read(str(FIX / "scalar_to.jsonl")).header["to"] == [70.0] * 6  # a scalar `to`: one angle for all six legs


def test_header_has_the_provenance_keys_from_one_builder(monkeypatch):
    monkeypatch.setattr(tape, "static_provenance", lambda: {"git": "g", "host_role": None, "rig_sha": None, "robot_hash": None, "crank_mm": 108.6})
    monkeypatch.setattr(tape, "calibration_identity", lambda: {"calibration_sha": "c" * 64})
    h = tape.header("legs-run", channels={}, machine="emu", scale=0.25, hz=200.0, fw=1, cfg=2, to=[1.0])
    assert {"schema", "run_kind", "channels", "git", "calibration_sha", "machine", "rig", "scale", "hz", "fw", "cfg"} <= h.keys()
    assert h["schema"] == tape.SCHEMA and h["run_kind"] == "legs-run" and h["to"] == [1.0]


def test_tape_modules_import_no_simulator():
    code = "import importlib, sys\nfor m in ('host.tapes.tape', 'host.tapes.tapeout'): importlib.import_module(m)\nprint(sorted(m for m in ('mujoco', 'coal', 'scipy', 'numba') if m in sys.modules))"
    r = subprocess.run([sys.executable, "-I", "-c", "import sys; sys.path.insert(0, %r)\n%s" % (str(ROOT), code)], capture_output=True, text=True, cwd=ROOT)
    assert r.returncode == 0, r.stderr[-800:]
    assert r.stdout.strip() == "[]", r.stdout.strip()


def test_write_run_is_exclusive_and_atomic(tmp_path, monkeypatch):
    import os

    from host.tapes.tapeout import write_run
    from tests.test_ident_from_tape import HDR, make_run

    run = make_run()
    final = tmp_path / "x.tape.jsonl.gz"
    write_run(final, HDR, run, trim=None, loop=None, ended="done")
    with pytest.raises(FileExistsError):  # a recording is never replaced
        write_run(final, HDR, run, trim=None, loop=None, ended="done")

    def broken(src, dst):  # the commit (an exclusive link of the hidden temporary) fails: the temporary goes, the name stays unwritten
        raise OSError("disk gone")

    monkeypatch.setattr(os, "link", broken)
    other = tmp_path / "y.tape.jsonl.gz"
    with pytest.raises(OSError, match="disk gone"):
        write_run(other, HDR, run, trim=None, loop=None, ended="done")
    assert not other.exists() and os.listdir(tmp_path) == ["x.tape.jsonl.gz"]  # no hidden temporary left behind


def test_a_tape_is_gzipped_at_level_6_and_reads_the_same(tmp_path):
    """#493: a tape is written at gzip level 6 (the header's XFL byte 0; level 9 is 2): level 9 took about twice the time for 1 % less size.
    The lines are the same whatever the level, so the level changes the file's bytes and nothing the reader sees."""
    import gzip

    from host.tapes.runlog import RunLog
    from host.tapes.tapeout import write_run
    from tests.test_ident_from_tape import HDR, make_run

    run = make_run()
    p = write_run(tmp_path / "l.tape.jsonl.gz", HDR, run, trim=None, loop=None, ended="done")
    raw = p.read_bytes()
    assert raw[8] == 0  # XFL: 0 for a level other than 9 (CPython's gzip), 2 for 9
    assert json.loads(gzip.decompress(raw).decode().splitlines()[0])["kind"] == "header"
    assert np.array_equal(RunLog.from_tape(p).tick_t, run.tick_t)  # reads back as the run it was written from


def test_a_run_file_stays_readable_after_a_crash_mid_run(tmp_path):
    """The tape is a stream: a crash before `close` keeps every line the writer had written (the raw record is never lost to a rename)."""
    path = tmp_path / "run.jsonl"
    w = tape.RunWriter(str(path))
    w.line("header", schema=tape.SCHEMA, run_kind="t", channels={})
    w.line("tick", t=0.0, theta_cmd=[0.0] * 6, theta_read=[0.0] * 6, phase="running", prog=0.0, rate=1.0, wall=0.0)
    deadline = time.time() + 5
    while sum(1 for ln in open(path) if ln.strip()) < 2 and time.time() < deadline:
        time.sleep(0.01)
    rec = tape.read(str(path))  # no close: the process is gone; the file as it stands is the record
    assert rec.header["run_kind"] == "t" and len(rec.ticks) == 1 and rec.end is None
    w.close("end", phase="aborted", why="crash", wall=0.0, t=0.0, prog=0.0)
    assert w.join(10) == ""


def test_a_write_error_is_recorded_passed_on_and_returned_by_join(tmp_path, monkeypatch):
    """A failed write: the error is in the file's end line (write_error), passed to on_error, and join returns it; the lines after it are
    dropped and counted, never silently."""
    seen = []

    class Flaky:
        def __init__(self, fh):
            self.fh, self.n = fh, 0

        def write(self, text):
            self.n += 1
            if self.n == 2:
                raise OSError("disk gone")
            return self.fh.write(text)

        def flush(self):
            return self.fh.flush()

        def close(self):
            return self.fh.close()

    path = tmp_path / "run.jsonl"
    w = tape.RunWriter(str(path), on_error=seen.append)
    monkeypatch.setattr(w, "fh", Flaky(w.fh))  # (swapped before any line is queued)
    w.line("header", schema=tape.SCHEMA, run_kind="t", channels={})
    w.line("tick", t=0.0, theta_cmd=None, theta_read=[0.0] * 6)  # the second write: refused
    w.line("tick", t=0.005, theta_cmd=None, theta_read=[0.0] * 6)  # dropped, counted
    w.close("end", phase="done", why="", wall=0.0, t=0.0, prog=0.0)
    err = w.join(10)
    assert "disk gone" in err and seen == [err]
    lines = [json.loads(ln) for ln in open(path) if ln.strip()]
    assert [ln["kind"] for ln in lines] == ["header", "end"]
    assert "disk gone" in lines[-1]["write_error"] and lines[-1]["dropped"] >= 1


def test_a_line_queued_before_close_is_written_when_the_writer_times_out_on_an_empty_queue(tmp_path, monkeypatch):
    """The interleaving forced, not timed: the writer's first get is parked; the producer's line and close land while it is parked; then
    the get reports empty. The writer must still write that line (the producer's lines are all before the closing flag it reads)."""
    real_get = queue.Queue.get
    entered, release, parked = threading.Event(), threading.Event(), []

    def get(self, block=True, timeout=None):  # (the writer thread's first get parks, then reports empty; every other get is real)
        if threading.current_thread().name == "run-writer" and not parked:
            parked.append(True)
            entered.set()
            release.wait(30)
            raise queue.Empty
        return real_get(self, block, timeout)

    monkeypatch.setattr(queue.Queue, "get", get)
    w = tape.RunWriter(str(tmp_path / "run.jsonl"))
    assert entered.wait(30)
    w.line("tick", i=1)
    w.close("end", phase="done", why="", wall=0.0, t=0.0, prog=0.0)
    release.set()
    assert w.join(10) == ""
    rows = [json.loads(ln) for ln in open(tmp_path / "run.jsonl") if ln.strip()]
    assert [r["kind"] for r in rows] == ["tick", "end"], rows
    assert rows[-1]["dropped"] == 0
