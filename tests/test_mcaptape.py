"""A tape as MCAP (host/tapes/mcaptape.py): what a recording is written as, the same lines and arrays as the gzip tape of older recordings,
one topic per declared source (host/tapes/sources.py), and no field on file that its source does not declare."""

from __future__ import annotations

import gzip
import json

import numpy as np
import pytest
from mcap.reader import make_reader

from host.served import runbundle
from host.tapes import lineio, mcaptape, sources, tape, tapename
from host.tapes.runlog import RunLog
from host.tapes.tapeout import write_run
from tests.test_tape_export import LEGACY_HEADER, served_run

ARRAYS = ("tick_t", "sent", "setpoint", "stamp", "theta", "read_q", "aim_age_ms")


def _a_tape(tmp_path):
    """A tape with every kind of line a recording writes: ticks (one read missing, no stream followed in the first hundred), frames, HEALTH, sent samples, the log, a stream target, an ESP line, the end."""
    run = served_run(300)
    run.read_q[3, 2] = np.nan
    run.aim_age_ms = np.where(np.arange(300) < 100, np.nan, np.arange(300) * 0.5)
    events = [
        {"t": 50.01, "kind": "mode", "mode": "balance"},
        {"t": 50.02, "kind": "stream_in", "ask": 1, "target": [0.0] * 6, "omega": None},
        {"t": 50.03, "kind": "aux", "seq": 7, "text": "imu 1 2 3"},
    ]
    sent = [(50.0, np.zeros(6)), (50.005, np.full(6, 0.25))]
    return write_run(
        tmp_path / "a.tape.mcap",
        LEGACY_HEADER,
        run,
        trim=np.arange(6) * 0.001,
        loop={"ticks": 300},
        ended="done",
        sent=sent,
        events=events,
    )


def _old(tmp_path, made):
    """The same lines as the gzip file a recording from before MCAP left."""
    old = tmp_path / "a.tape.jsonl.gz"
    with gzip.open(old, "wt") as f:
        for line in lineio.lines(made):
            f.write(json.dumps(line) + "\n")
    return old


def test_a_recording_is_mcap_and_an_old_gzip_tape_converts_to_the_same(tmp_path):
    made = _a_tape(tmp_path)
    with open(made, "rb") as f:
        summary = make_reader(f).get_summary()
        assert summary is not None and {c.compression for c in summary.chunk_indexes} == {"zstd"}
    old = _old(tmp_path, made)
    converted = lineio.convert(old, tmp_path / "b.tape.mcap")
    want = list(lineio.lines(old))
    assert {d.get("type", d["kind"]) for d in want} == {
        "header",
        "tick",
        "frame",
        "health",
        "sent",
        "log",
        "stream_in",
        "aux",
        "end",
    }
    assert list(lineio.lines(made)) == want and list(lineio.lines(converted)) == want  # every line, in order
    (a, ra), (b, rb) = RunLog.read_tape(old), RunLog.read_tape(converted)
    assert a.trim is not None and b.trim is not None and b.sent_log is not None
    for name in ARRAYS:
        assert getattr(a, name).tobytes() == getattr(b, name).tobytes(), name  # bit for bit, NaN included
    assert (ra.header, ra.end, ra.events) == (rb.header, rb.end, rb.events) and tape.header_of(
        str(converted)
    ) == ra.header
    assert a.trim.tobytes() == b.trim.tobytes() and len(b.sent_log) == 2


def test_a_recording_is_found_under_its_name_old_or_new(tmp_path):
    new, old = tmp_path / "r.tape.mcap", tmp_path / "r.tape.jsonl.gz"
    assert runbundle.tape_file("r", tmp_path) == new  # none there: what a new one is written as
    old.write_bytes(b"x")
    assert runbundle.tape_file("r", tmp_path) == old
    new.write_bytes(b"x")
    assert runbundle.tape_file("r", tmp_path) == new
    assert [tapename.stem_of(p) for p in (new, old, tmp_path / "r.jsonl")] == ["r", "r", "r"]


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
    with pytest.raises(FileExistsError):
        write_run(made, LEGACY_HEADER, served_run(10), trim=None, loop=None, ended="done")


def test_the_age_of_the_command_followed_is_kept_through_the_tape_the_array_file_and_a_cut_and_an_older_one_has_none(
    tmp_path,
):
    run, _ = RunLog.read_tape(_a_tape(tmp_path))
    assert run.aim_age_ms is not None and np.isnan(run.aim_age_ms[:100]).all()
    np.testing.assert_array_equal(run.aim_age_ms[100:], np.arange(100, 300) * 0.5)
    run.save(tmp_path / "a.npz")
    kept = RunLog.load(tmp_path / "a.npz").aim_age_ms
    assert kept is not None and kept.tobytes() == run.aim_age_ms.tobytes()
    cut = run.between(run.tick_t[150], run.tick_t[160])
    assert cut.aim_age_ms is not None and len(cut.aim_age_ms) == len(cut.tick_t) and cut.aim_age_ms[0] == 75.0

    older = write_run(tmp_path / "old.tape.mcap", LEGACY_HEADER, served_run(10), trim=None, loop=None, ended="done")
    assert all("aim_age_ms" not in line for line in lineio.lines(older))
    before, _ = RunLog.read_tape(older)
    assert before.aim_age_ms is None
    before.save(tmp_path / "old.npz")
    assert RunLog.load(tmp_path / "old.npz").aim_age_ms is None and before.between(50.0, 50.02).aim_age_ms is None
