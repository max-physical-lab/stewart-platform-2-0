"""A real sp2-daemon session keeps a raw link log the host can map to wall time (#1319, #1444): the daemon writes `<log>.raw`, tells the
host each segment's anchor (`raw_segment`), and the host's `clock` rows are what `wall_time` maps the raw records by. Nothing here is fed by
hand: the daemon runs over a fake board on a pty (tests/test_rtclient_e2e.py)."""

from __future__ import annotations

import time
from pathlib import Path

import numpy as np

from core.rig import rig_of
from host.base.clock import Clock
from host.base.eventlog import EventLog, read_raw, segments, wall_time
from host.link import wire
from host.link.calmodel import IDENTITY
from host.rtclient.machine import RtMachine
from kin.crank import CrankIK
from tests.rtstub import sp2_daemon_binary
from tests.test_rtclient_e2e import FakeG474Pty, named, wait_until

HUB_AHEAD_S = 0.5  # s: the hub's link time starts this long before the daemon's, as on REAL (0.5 to 2.2 s, #1892)


def test_a_real_daemon_session_keeps_a_raw_log_whose_clock_rows_map_it_to_wall_time(tmp_path: Path) -> None:
    bin_path = sp2_daemon_binary()
    q0 = CrankIK(rig_of()).solve(np.zeros(6))
    board = FakeG474Pty(q0, wire.config_crc(IDENTITY.legmap, IDENTITY.sign, IDENTITY.turns, IDENTITY.current_ma))
    path = tmp_path / "link.jsonl"
    log = EventLog(path, Clock(), raw=True, raw_by_daemon=True)
    time.sleep(HUB_AHEAD_S)
    machine = RtMachine(board.slave_path, IDENTITY, named(bin_path), rate_hz=400.0, link_timeout=0.3, log=log)
    try:
        machine.open()
        # The daemon told this client the anchor of segment 0 when it connected: it opened before any client did.
        assert wait_until(lambda: bool(log.events("clock")), 3.0), "the daemon's raw_segment never became a clock row"
        assert wait_until(lambda: machine.lost is None, 3.0)
        marked = log.add("marked", wall=time.time())
        time.sleep(0.3)  # the link's bytes: the board streams STATUS, the daemon sends CONFIG
    finally:
        machine.close()
        board.close()
    assert log.events("raw_segment_untimed") == [], "the daemon's anchor carried no time"
    assert log.raw is None, "the host kept a raw writer beside the daemon's"
    assert segments(f"{path}.raw"), "the daemon wrote no raw segment"
    records = list(read_raw(f"{path}.raw"))
    assert records, "the raw segment holds no record of the link"
    [first, *_] = log.events("clock")
    assert first["segment"] == 0 and first["scale"] > 0
    # The last record's link time maps to a wall time at about the moment it was recorded.
    t_last = records[-1][0]
    wall = wall_time(log.events(), t_last, raw=True)
    assert wall is not None and abs(wall - time.time()) < 30.0, (wall, time.time())
    # A row of the log maps to the moment it was written, though the hub's link time is ahead of the daemon's.
    wall = wall_time(log.events(), marked["t"])
    assert wall is not None and abs(wall - marked["wall"]) < HUB_AHEAD_S / 2, (wall, marked)
    assert first["t"] - first["link_t"] >= HUB_AHEAD_S
    # And the clock rows are in the event file the log wrote, not only in its ring.
    assert any('"kind": "clock"' in line for line in path.read_text().splitlines()), "no clock row reached the log file"
