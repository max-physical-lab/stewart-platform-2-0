"""A tape as MCAP (host/tapes/mcaptape.py): the same lines, the same arrays, one topic per declared source (host/tapes/sources.py), and no
field on file that its source does not declare."""

from __future__ import annotations

import json

import numpy as np
import pytest
from mcap.reader import make_reader

from host.tapes import lineio, mcaptape, sources, tape
from host.tapes.runlog import RunLog
from host.tapes.tapeout import write_run
from tests.test_tape_export import LEGACY_HEADER, served_run

ARRAYS = ("tick_t", "sent", "setpoint", "stamp", "theta", "read_q")


def _a_tape(tmp_path):
    """A tape with every kind of line a recording writes: ticks (one read missing), frames, HEALTH, sent samples, the log, a stream target, an ESP line, the end."""
    run = served_run(300)
    run.read_q[3, 2] = np.nan
    events = [
        {"t": 50.01, "kind": "mode", "mode": "balance"},
        {"t": 50.02, "kind": "stream_in", "ask": 1, "target": [0.0] * 6, "omega": None},
        {"t": 50.03, "kind": "aux", "seq": 7, "text": "imu 1 2 3"},
    ]
    sent = [(50.0, np.zeros(6)), (50.005, np.full(6, 0.25))]
    return write_run(tmp_path / "a.tape.jsonl.gz", LEGACY_HEADER, run, trim=np.arange(6) * 0.001, loop={"ticks": 300}, ended="done", sent=sent, events=events)


def test_an_mcap_tape_reads_back_as_the_tape_it_was_made_from(tmp_path):
    made = _a_tape(tmp_path)
    converted = lineio.convert(made, tmp_path / "a.mcap")
    want = list(lineio.lines(made))
    assert {d.get("type", d["kind"]) for d in want} == {"header", "tick", "frame", "health", "sent", "log", "stream_in", "aux", "end"}
    assert list(lineio.lines(converted)) == want  # every line, in order
    (a, ra), (b, rb) = RunLog.read_tape(made), RunLog.read_tape(converted)
    assert a.trim is not None and b.trim is not None and b.sent_log is not None
    for name in ARRAYS:
        assert getattr(a, name).tobytes() == getattr(b, name).tobytes(), name  # bit for bit, NaN included
    assert (ra.header, ra.end, ra.events) == (rb.header, rb.end, rb.events) and tape.header_of(str(converted)) == ra.header
    assert a.trim.tobytes() == b.trim.tobytes() and len(b.sent_log) == 2


def test_each_source_is_a_topic_and_no_field_is_on_file_that_its_source_does_not_declare(tmp_path):
    converted = lineio.convert(_a_tape(tmp_path), tmp_path / "a.mcap")
    declared = {f"/{s.topic}": {f.name for f in s.fields} for s in sources.SOURCES}
    seen: dict[str, list[int]] = {}
    with open(converted, "rb") as f:
        for schema, channel, message in make_reader(f).iter_messages(log_time_order=False):
            payload = json.loads(message.data)
            seen.setdefault(channel.topic, []).append(message.log_time)
            if channel.topic in declared:
                assert schema is not None
                assert set(payload) <= declared[channel.topic], channel.topic
                assert set(json.loads(schema.data)["properties"]) == declared[channel.topic]
                if "t" in payload:
                    assert message.log_time == round(payload["t"] * 1e9)
    assert set(seen) == set(declared) | {"/env", "/end"}
    assert seen["/env"] == [seen["/encoder"][0]]  # the header takes the first line's time, not zero


def test_a_line_no_source_declares_is_kept_whole_and_a_stat_stays(tmp_path):
    rows = [
        {"kind": "header", "schema": tape.SCHEMA},
        {"kind": "tick", "t": 1.0, "theta_cmd": [1.0] * 6},  # (a legs-bench tick: none of the encoder's fields)
        {"kind": "event", "type": "later", "t": 1.1, "x": 2},
        {"kind": "new", "a": None},
        {"kind": "stat", "rms": 0.1},
    ]
    assert list(lineio.lines(mcaptape.write(tmp_path / "b.mcap", rows))) == rows


def test_a_conversion_replaces_nothing(tmp_path):
    made = _a_tape(tmp_path)
    lineio.convert(made, tmp_path / "a.mcap")
    with pytest.raises(FileExistsError):
        lineio.convert(made, tmp_path / "a.mcap")
    with pytest.raises(ValueError, match="mcap"):
        lineio.convert(made, tmp_path / "other.gz")
