"""hwc.ops.jsonlog: the host's one log format. Every line the server writes through `logging` is one JSON object with ts, level and
event (issue #153). The converted call sites (eventlog, readypush) are the ones exercised: no server is started."""

import io
import json
import logging
import sys
from datetime import datetime

import pytest

from hwc.ops import jsonlog
from host.base.eventlog import EventLog, io_error
from host.served import readypush


@pytest.fixture
def stream():
    """The host's handler on a buffer, removed again after the test (the root logger is shared)."""
    buf = io.StringIO()
    jsonlog.configure(stream=buf, level=logging.DEBUG)
    yield buf
    root = logging.getLogger()
    for h in list(root.handlers):
        if h.name == jsonlog.HANDLER:
            root.removeHandler(h)


def _lines(buf: io.StringIO) -> list[dict]:
    return [json.loads(line) for line in buf.getvalue().splitlines()]


def test_every_server_log_line_is_json_with_ts_level_and_event(stream):
    jsonlog.event(logging.getLogger("host.test"), logging.WARNING, "thing_failed", "a thing failed", why="x", n=3)
    logging.getLogger("host.test.plain").error("plain stdlib call, no event name")
    io_error(
        "the event log", "cannot write", OSError(28, "No space left on device")
    )  # a converted call site (host/base/eventlog.py)
    readypush.say("readiness: RuntimeError: x")  # a converted call site (host/served/readypush.py)
    rows = _lines(stream)
    assert [r["event"] for r in rows] == ["thing_failed", "host.test.plain", "log_write_failed", "readiness_failed"]
    for r in rows:
        assert set(r) >= {"ts", "level", "event", "logger", "msg"}, r
        datetime.fromisoformat(r["ts"])  # ISO 8601 with an offset
        assert r["level"] in ("WARNING", "ERROR", "DEBUG", "INFO", "CRITICAL"), r
    assert rows[0]["level"] == "WARNING" and rows[0]["fields"] == {"why": "x", "n": 3}
    assert "fields" not in rows[1]  # no structured detail: the key is absent, not empty
    assert rows[2]["fields"] == {"owner": "the event log"} and "No space left" in rows[2]["msg"]


def test_configure_twice_leaves_one_host_handler(stream):
    jsonlog.configure(stream=stream)
    ours = [h for h in logging.getLogger().handlers if h.name == jsonlog.HANDLER]
    assert len(ours) == 1
    logging.getLogger("host.test").warning("once")
    assert len(_lines(stream)) == 1  # one line, not one per configure


def test_a_field_that_is_not_json_is_written_as_text(stream):
    jsonlog.event(logging.getLogger("host.test"), logging.INFO, "odd", "odd field", value=object())
    assert "object object" in _lines(stream)[0]["fields"]["value"] or "object" in _lines(stream)[0]["fields"]["value"]


def test_a_readiness_failure_the_log_cannot_take_is_recorded_in_the_event_log(tmp_path, monkeypatch):
    """The stream failed where the log call itself raised: the reason goes to the live's event log (no silent handler)."""

    def broken(*_a, **_k):
        raise RuntimeError("the log call broke")

    monkeypatch.setattr(jsonlog, "event", broken)
    path = tmp_path / "events.jsonl"
    log = EventLog(path)
    readypush.say("readiness: x", log)
    log.close()
    rows = [json.loads(line) for line in path.read_text().splitlines()]
    assert [r["kind"] for r in rows] == ["readiness_print_failed"]
    assert rows[0]["why"] == "readiness: RuntimeError: the log call broke"


def test_no_stderr_means_no_log_line_and_no_error(monkeypatch):
    monkeypatch.setattr(sys, "stderr", None)
    readypush.say("readiness: x")  # returns: no stream, nothing written, nothing raised
