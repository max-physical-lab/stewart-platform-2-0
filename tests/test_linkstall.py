"""host/analysis/linkstall.py: health metric #8 (#1110 SC7), the REAL link reader's silences per hub hour, read once from the event logs."""

from __future__ import annotations

import json
import os

import pytest

from host.analysis import linkstall

WALL = 1_797_000_000.0  # the log's clock: link time 0 is this wall second


def _log(folder, name, events, machine="real:sn:X", mtime=None, git=None):
    folder.mkdir(parents=True, exist_ok=True)
    head = [
        {"t": 0.0, "kind": "clock", "wall": WALL, "mono": 1.0, "scale": 1.0, "segment": 0},
        {"t": 0.05, "kind": "session", "machine": machine} | ({"git": git} if git else {}),
    ]
    path = folder / name
    path.write_text(
        "".join(json.dumps(e) + "\n" for e in head + events) + '{"t": 9, "kind": "thread_st\n'
    )  # (a torn last line)
    os.utime(path, (mtime or WALL + 7200, mtime or WALL + 7200))
    return path


def _stall(t, ms, thread="real-link", opened=False):
    return {"t": t, "kind": "thread_stall", "thread": thread, "ms": ms, "load1": 12.0, "stacks": {}} | (
        {"open": True} if opened else {}
    )


def _session_hours_2(tmp_path):
    events = [
        {"t": 10.0, "kind": "health", "seq": 1},
        _stall(100.0, 120.0),  # under STALL_MS: the longest only
        _stall(1000.0, 1000.0, opened=True),  # still open at 1 s ...
        _stall(1002.0, 2905.0),  # ... and its end: one silence
        _stall(3000.0, 300.0),
        _stall(3100.0, 400.0, thread="target"),
        {
            "t": 3500.0,
            "kind": "clock",
            "wall": WALL + 3600.0,
            "mono": 3601.0,
            "scale": 1.0,
            "segment": 1,
        },  # (link time drifts 100 s behind)
        _stall(5000.0, 260.0),  # wall + 5100
        {
            "t": 7100.0,
            "kind": "ticks",
            "n": 5_000_000,
            "p50_ms": 0.03,
            "p99_ms": 0.4,
            "max_ms": 12.0,
            "overruns": 3,
            "skipped": 0,
        },
    ]
    return _log(tmp_path / "links", "link-20261214-000000.jsonl", events)


def test_one_silence_is_counted_once_per_hub_hour_and_the_ticks_are_listed_beside(tmp_path):
    d = linkstall.daily(tmp_path, now=WALL + 7201, hours=2)  # (the ticks line is at wall + 7200)
    assert d["sessions"] == 0  # (the log is not there yet)
    _session_hours_2(tmp_path)
    _log(
        tmp_path / "links", "link-20261214-000001.jsonl", [_stall(50.0, 9000.0)], machine="emu"
    )  # another machine's: not this metric
    d = linkstall.daily(tmp_path, now=WALL + 7201, hours=2)  # (the ticks line is at wall + 7200)
    assert d["sessions"] == 1 and d["hours"] == 2.0
    assert d["reader"] == {"n": 3, "per_hour": 1.5, "max_ms": 2905.0, "at_least": False}
    assert d["target"] == {"n": 1, "per_hour": 0.5, "max_ms": 400.0, "at_least": False}
    assert d["ticks"] == {"sessions": 1, "p50_ms": 0.03, "p99_ms": 0.4, "max_ms": 12.0}
    assert "3 (1.5/h, longest 2905 ms) over 2 h of 1 session(s)" in linkstall.line(d)


def test_only_the_span_asked_is_counted_by_wall_time(tmp_path):
    _session_hours_2(tmp_path)
    first = linkstall.daily(
        tmp_path, now=WALL + 3600, hours=1
    )  # [WALL, WALL + 3600): the open/end pair and the 300 ms one
    assert first["reader"]["n"] == 2 and first["hours"] == 1.0 and first["ticks"] is None
    later = linkstall.daily(
        tmp_path, now=WALL + 7200, hours=1
    )  # the 260 ms one at wall + 5100 (its clock line, not link time 5000)
    assert later["reader"] == {"n": 1, "per_hour": 1.0, "max_ms": 260.0, "at_least": False}


def test_a_log_from_before_the_clock_lines_is_put_on_the_wall_by_its_name(tmp_path):
    """12-14: every REAL log before 2167b803e has no clock line; the name is the UTC second its link time began."""
    path = _session_hours_2(tmp_path)
    lines = [line for line in path.read_text().splitlines(keepends=True) if '"kind": "clock"' not in line]
    path.write_text("".join(lines))
    named = path.rename(path.with_name("link-20261213-140000.jsonl"))  # 1797170400: 13 h 20 min before WALL
    begun = 1_797_170_400.0
    os.utime(named, (begun + 7200, begun + 7200))
    d = linkstall.daily(tmp_path, now=begun + 3600, hours=1)
    assert d["sessions"] == 1 and d["reader"]["n"] == 2  # the open/end pair and the 300 ms one, by link time alone


def test_a_live_session_counts_its_hours_to_its_last_line(tmp_path):
    """12-14: the hub's own log had no event of the kinds read for 71 min while its health lines ran on: its hours were short by that."""
    health = [{"t": float(t), "kind": "health", "seq": t} for t in range(1200, 3601, 600)]
    _log(tmp_path / "links", "link-20261214-000000.jsonl", [_stall(1000.0, 600.0), *health])
    d = linkstall.daily(tmp_path, now=WALL + 3600.05, hours=1)
    assert d["hours"] == 1.0 and d["reader"]["per_hour"] == 1.0


def test_a_log_last_written_before_the_span_is_not_opened(tmp_path, monkeypatch):
    path = _session_hours_2(tmp_path)
    os.utime(path, (WALL, WALL))
    monkeypatch.setattr(linkstall, "session", lambda p: pytest.fail(f"opened {p}"))
    assert linkstall.daily(tmp_path, now=WALL + 86400 * 2, hours=24)["sessions"] == 0


def test_a_log_moved_to_the_offload_disk_is_read_there_once(tmp_path, monkeypatch):
    state, offload = tmp_path / "state", tmp_path / "offload"
    _session_hours_2(offload)
    _session_hours_2(state)  # (both disks hold it while retention checks the copy)
    monkeypatch.setattr(linkstall.storage, "offload_root", lambda: offload)
    monkeypatch.setattr(linkstall.storage.paths, "state_dir", lambda: state)
    assert [p.parent.parent for p in linkstall.logs(state)] == [state]
    (state / "links" / "link-20261214-000000.jsonl").unlink()
    assert [p.parent.parent for p in linkstall.logs(state)] == [offload]
    assert linkstall.daily(state, now=WALL + 7200, hours=2)["reader"]["n"] == 3


def _process_stall(t, ms):
    return {"t": t, "kind": "process_stall", "ms": ms, "cpu_ms": 1.0, "load1": 20.0, "stacks": {}}


def test_process_stalls_are_counted_apart_from_the_reader_and_split_by_deploy(tmp_path):
    folder = tmp_path / "links"
    _log(
        folder,
        "link-20261214-000000.jsonl",
        [_stall(100.0, 400.0), _process_stall(200.0, 900.0), _process_stall(300.0, 100.0)],
        git="deploy/A-aaa",
    )
    _log(folder, "link-20261214-010000.jsonl", [_process_stall(100.0, 300.0)], git="deploy/B-bbb", mtime=WALL + 3600)
    d = linkstall.daily(tmp_path, now=WALL + 7200, hours=2)
    assert (
        d["reader"]["n"] == 1 and d["process"]["n"] == 2 and d["process"]["max_ms"] == 900.0
    )  # (100 ms is under STALL_MS)
    a, b = d["deploys"]
    assert (a["git"], a["reader"]["n"], a["process"]["n"]) == ("deploy/A-aaa", 1, 1)
    assert (b["git"], b["reader"]["n"], b["process"]["n"], b["process"]["max_ms"]) == ("deploy/B-bbb", 0, 1, 300.0)
    assert "deploy deploy/B-bbb" in linkstall.line(d)


def test_a_daemon_run_gap_is_counted_apart_from_the_hub_process_run_gap(tmp_path):
    """#1303 (log:process_stall): the daemon's `process_stall` (who="rust") is one watch thread waking late, not the whole process (the RT
    tick may have run), so it is counted under its own key, never added to the hub process's run gaps."""
    events = [
        _process_stall(100.0, 900.0),  # the Python hub's own: no thread of it ran
        _process_stall(200.0, 400.0) | {"who": "rust", "thermal": 1},  # the daemon's watch thread
        _process_stall(300.0, 100.0) | {"who": "rust"},  # under STALL_MS
    ]
    _log(tmp_path / "links", "link-20261214-000000.jsonl", events, git="deploy/A-aaa")
    d = linkstall.daily(tmp_path, now=WALL + 3600, hours=1)
    assert (d["process"]["n"], d["process"]["max_ms"]) == (1, 900.0)
    assert (d["daemon_watch"]["n"], d["daemon_watch"]["max_ms"]) == (1, 400.0)
    assert d["thermal"]["daemon_watch"] == {"1": {"n": 1, "max_ms": 400.0}}
    (row,) = d["deploys"]
    assert (row["process"]["n"], row["daemon_watch"]["n"]) == (1, 1)
    text = linkstall.line(d)
    assert "whole process not run: 1 (" in text and "daemon watch thread woke >= 250 ms late: 1 (" in text


def test_stalls_are_counted_per_thermal_level_and_an_older_hub_counts_as_unknown(tmp_path):
    hot = _stall(100.0, 400.0) | {"thermal": 2}
    events = [
        hot,
        _stall(200.0, 500.0) | {"thermal": 0},
        _stall(300.0, 900.0),
        _process_stall(400.0, 2000.0) | {"thermal": 2},
        _stall(500.0, 100.0) | {"thermal": 2},
    ]
    _log(tmp_path / "links", "link-20261214-000000.jsonl", events)
    d = linkstall.daily(tmp_path, now=WALL + 3600, hours=1)
    assert d["thermal"]["reader"] == {
        "0": {"n": 1, "max_ms": 500.0},
        "2": {"n": 1, "max_ms": 400.0},
        "?": {"n": 1, "max_ms": 900.0},
    }  # (100 ms is under STALL_MS)
    assert d["thermal"]["process"] == {"2": {"n": 1, "max_ms": 2000.0}}
    assert (
        "thermal level at the stall (reader): 0: 1 (max 500 ms), 2: 1 (max 400 ms), ?: 1 (max 900 ms)"
        in linkstall.line(d)
    )


def test_a_session_with_no_stall_watch_is_not_measured_and_never_zero(tmp_path):
    """#1272: the Rust-era logs had no silence events and no watch line, so the metric read 0 by construction. Now: NOT MEASURED."""
    ticks = {
        "t": 7100.0,
        "kind": "ticks",
        "n": 5_000_000,
        "p50_ms": 0.03,
        "p99_ms": 0.4,
        "max_ms": 0.1,
        "overruns": 0,
        "skipped": 0,
    }
    _log(tmp_path / "links", "link-20261214-000000.jsonl", [ticks])
    d = linkstall.daily(tmp_path, now=WALL + 7200, hours=2)
    assert d["sessions"] == 1 and d["measured"] == 0
    assert d["reader"] is None and d["target"] is None and d["process"] is None and d["hours"] is None
    text = linkstall.line(d)
    assert "NOT MEASURED" in text and "p50 0.03" in text and "0 (" not in text


def test_a_stall_watch_line_with_no_silence_is_a_real_zero(tmp_path):
    """The watch ran (its `stall_watch` line) and no silence reached STALL_MS: 0 is then a measurement."""
    _log(tmp_path / "links", "link-20261214-000000.jsonl", [{"t": 50.0, "kind": "stall_watch", "who": "python"}])
    d = linkstall.daily(tmp_path, now=WALL + 3600, hours=1)
    assert d["measured"] == 1 and d["reader"] == {"n": 0, "per_hour": 0.0, "max_ms": 0.0, "at_least": False}
    assert "0 (0/h" in linkstall.line(d) and "NOT MEASURED" not in linkstall.line(d)


def test_a_session_whose_daemon_lost_events_counts_at_least_never_exactly(tmp_path):
    """The daemon's silences reach the log through its event ring (link_watch.rs, ipc.rs); a full ring refuses one and counts it in the
    running total the host logs as `rt_events_dropped` (host/rtclient/machine.py). A session with such a loss read as an exact count would be
    the false zero #1272 forbids (the ring fills when the IPC thread is starved, when silences happen): its counts are lower bounds. A total
    of 0 lost nothing."""
    watch = {"t": 50.0, "kind": "stall_watch", "who": "rust"}
    _log(
        tmp_path / "links",
        "link-20261214-000000.jsonl",
        [watch, _stall(100.0, 900.0), {"t": 200.0, "kind": "rt_events_dropped", "dropped": 3}],
    )
    d = linkstall.daily(tmp_path, now=WALL + 3600, hours=1)
    assert d["measured"] == 1 and d["reader"]["n"] == 1
    assert d["reader"]["at_least"] and d["target"]["at_least"] and d["process"]["at_least"]
    assert d["deploys"][0]["reader"]["at_least"]
    text = linkstall.line(d)
    assert "silent >= 250 ms: >=1 (" in text and "TARGET gaps >= 250 ms: >=0 (" in text and "rt_events_dropped" in text
    _log(
        tmp_path / "links",
        "link-20261214-000000.jsonl",
        [watch, {"t": 200.0, "kind": "rt_events_dropped", "dropped": 0}],
    )
    d = linkstall.daily(tmp_path, now=WALL + 3600, hours=1)
    assert not d["reader"]["at_least"] and ": 0 (" in linkstall.line(d) and "rt_events_dropped" not in linkstall.line(d)
    _log(  # a total the daemon did not send is logged as None (host/rtclient/machine.py `_measured`): a loss of unknown size, never none
        tmp_path / "links",
        "link-20261214-000000.jsonl",
        [watch, {"t": 200.0, "kind": "rt_events_dropped", "dropped": None}],
    )
    assert linkstall.daily(tmp_path, now=WALL + 3600, hours=1)["reader"]["at_least"]


def test_a_daemon_silence_event_alone_marks_the_session_measured(tmp_path):
    _log(
        tmp_path / "links",
        "link-20261214-000000.jsonl",
        [_stall(100.0, 900.0), {"t": 3000.0, "kind": "health", "seq": 1}],
    )
    d = linkstall.daily(tmp_path, now=WALL + 3600, hours=1)
    assert d["measured"] == 1 and d["reader"]["n"] == 1


def test_unmeasured_sessions_are_counted_apart_and_add_no_hours(tmp_path):
    folder = tmp_path / "links"
    _log(folder, "link-20261214-000000.jsonl", [_stall(100.0, 400.0), {"t": 3000.0, "kind": "health", "seq": 1}])
    _log(
        folder,
        "link-20261214-010000.jsonl",
        [{"t": 3000.0, "kind": "ticks", "n": 9, "p50_ms": 0.1, "p99_ms": 0.2, "max_ms": 0.3}],
    )
    d = linkstall.daily(tmp_path, now=WALL + 3600, hours=1)
    assert d["sessions"] == 2 and d["measured"] == 1
    assert d["hours"] == 0.83 and d["reader"]["n"] == 1  # (the measured one only: 3000 s)
    assert "1 NOT MEASURED" in linkstall.line(d)
