"""The run file (host/legs/record.py) as the daemon writes it: the writer thread's format and drop accounting, and the readers'
tolerance of the additive keys (git, calibration_sha, hz; loop_*, overruns, dropped)."""

import json

import numpy as np

from host.legs import record


def test_run_writer_lines_are_byte_identical_to_the_old_format(tmp_path):
    w = record.RunWriter(str(tmp_path / "run.jsonl"))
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
    import threading
    import time

    monkeypatch.setattr(record, "QUEUE", 4)
    gate = threading.Event()
    real_emit = record.RunWriter._emit

    def stalled(self, kind, fields):  # a disk that does not answer until released
        gate.wait(30)
        real_emit(self, kind, fields)

    monkeypatch.setattr(record.RunWriter, "_emit", stalled)
    w = record.RunWriter(str(tmp_path / "run.jsonl"))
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
    ra, rb = record.read(str(a)), record.read(str(b))
    assert rb.header["git"] == "abc-dirty" and rb.end["overruns"] == 1
    assert np.array_equal(record.command(ra), record.command(rb))
    assert record.recording_hash(ra) == record.recording_hash(rb)
    assert record.stat_of(ra) == record.stat_of(rb)
