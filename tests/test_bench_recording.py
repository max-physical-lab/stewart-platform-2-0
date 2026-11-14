"""The journal retains raw observations and legacy readers still load exported data."""
import gzip
import json
import queue

from bench import lab_runs
from bench.bridge import Bridge, Capture
from bench.lab_record import Recording
from bench.metrics import load


def test_journal_and_legacy_capture_are_saved(tmp_path, monkeypatch):
    monkeypatch.setattr(lab_runs, "ROOT", tmp_path)
    rec = Recording({"kind": "test", "config": {"hz": 10}}, root=tmp_path)
    cap = Capture(sink=rec.emit)
    cap.emit({"kind": "host_submit", "host_monotonic_ns": 123, "data": "3134"})
    cap.emit({"kind": "bridge_line", "host_receive_monotonic_ns": 456, "board_us": 789, "line": "K 789 3134"})
    cap.emit({"kind": "sample", "t": 0.2, "angle": 1.5})
    cap.emit({"kind": "sample_gap", "elapsed_s": 0.3, "source": "position_0x31"})
    cap.frames.append((1000, 3, "3100000000000034"))
    cap.sends.append((789, "3134", "read"))
    rec.finish(cap, "completed")
    manifest = json.loads((rec.path / "manifest.json").read_text())
    assert manifest["status"] == "completed" and manifest["dropped_events"] == 0
    with gzip.open(rec.path / "events.jsonl.gz", "rt") as f:
        events = [json.loads(line) for line in f]
    assert events[0]["host_monotonic_ns"] == 123
    assert events[1]["board_us"] == 789
    assert load(rec.path / "raw" / "experiment.json.gz")["p"].tolist() == [0]
    assert lab_runs.history()[0]["id"] == rec.id
    raw = lab_runs.artifact(rec.id, "raw")
    assert raw is not None and raw.is_file()
    assert lab_runs.artifact("../other", "raw") is None
    samples = lab_runs.samples(rec.id)
    assert samples is not None
    assert [event["kind"] for event in samples["samples"]] == ["sample", "sample_gap"]


def test_record_queue_overflow_marks_experiment_incomplete(tmp_path, monkeypatch):
    rec = Recording({"config": {}}, root=tmp_path)
    original = rec._queue.put_nowait

    def full(_event):
        raise queue.Full

    monkeypatch.setattr(rec._queue, "put_nowait", full)
    assert not rec.emit({"kind": "test"})
    monkeypatch.setattr(rec._queue, "put_nowait", original)
    rec.finish(Capture(), "completed")
    manifest = json.loads((rec.path / "manifest.json").read_text())
    assert manifest["status"] == "incomplete"
    assert manifest["dropped_events"] == 1


def test_raw_bridge_line_keeps_observation_clocks():
    events = []
    bridge = Bridge.__new__(Bridge)
    bridge.cap = Capture(sink=lambda event: not events.append(event))
    bridge._frame_seq = 0
    from collections import deque
    bridge._recent = deque(maxlen=4)
    bridge._handle("F 3 3100000000000034 12345")
    assert bridge.cap.frames == [(12345, 3, "3100000000000034")]
    assert events[0]["board_us"] == 12345
    assert events[0]["host_receive_monotonic_ns"] > 0
