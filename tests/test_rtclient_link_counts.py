"""The link's counters on the daemon path (#1325): sp2-daemon's serial thread counts what the Python link counts (host/rtclient/protocol.py
`LINK_COUNTS`), under the same names, and the telemetry carries them to RtMachine.stats, the frame's host.link. Each count is checked against what
the fake G474 itself sent and saw, and the close writes the `closed` row with them, as the Python link's close does (parity log:closed)."""

from __future__ import annotations

import ast
import re
import time
from pathlib import Path

import numpy as np

from core.rig import rig_of
from host.link import wire
from host.link.calmodel import IDENTITY
from host.rtclient.machine import RtMachine
from host.rtclient.protocol import ENGINE_COUNTS, LINK_COUNTS
from kin.crank import CrankIK
from tests.rtstub import sp2_daemon_binary
from tests.test_rtclient_e2e import FakeG474Pty, named, wait_until

ROOT = Path(__file__).resolve().parent.parent


def _python_link_keys() -> set[str]:
    """The keys of the Python link's `self.stats = {...}` (host/rtclient/protocol.py LINK_COUNTS): the names the daemon's counters must keep."""
    tree = ast.parse((ROOT / "host" / "link" / "linkcore.py").read_text(encoding="utf-8"))
    for node in ast.walk(tree):
        if (
            isinstance(node, ast.Assign)
            and isinstance(node.value, ast.Dict)
            and any(isinstance(t, ast.Attribute) and t.attr == "stats" for t in node.targets)
        ):
            return {k.value for k in node.value.keys if isinstance(k, ast.Constant) and isinstance(k.value, str)}
    raise AssertionError("host/link/linkcore.py has no `self.stats = {...}`")


def _monitor_keys() -> set[str]:
    """The keys the monitor's link panel reads (web/monitor/view.js linkFacts)."""
    src = (ROOT / "web" / "monitor" / "view.js").read_text(encoding="utf-8")
    body = src[src.index("const linkFacts") :].split(";", 1)[0]
    return set(re.findall(r"link\.(\w+)", body))


def test_the_daemons_link_counts_carry_the_python_links_names_and_what_their_readers_read():
    named_ = set(LINK_COUNTS) | {"max_gap"}
    assert named_ <= _python_link_keys(), (
        named_ - _python_link_keys()
    )  # one name, one meaning (no daemon-only spelling)
    readers = _monitor_keys() | {"enables_acked"}  # (host/client/powerwait.py reads enables_acked)
    assert readers <= named_, readers - named_
    assert len(_monitor_keys()) == 6, (
        _monitor_keys()
    )  # status, missed, bad, losses, reconnects, max_gap: the panel's facts were found


def _quiet(machine: RtMachine, board: FakeG474Pty) -> tuple[int, int]:
    """(the daemon's STATUS count, the board's) at a point where neither moves: the board is silent for QUIET_S, under the link's 0.3 s timeout,
    with the drives off (a stale STATUS ends only a driving link), and the telemetry has caught up."""
    board.muted = True
    time.sleep(QUIET_S)
    counts = machine.stats["status"], board.statuses_sent
    board.muted = False
    # (fresh reads again before the caller acts: an Enable on a STATUS older than the daemon's staleness bound is refused)
    assert wait_until(lambda: machine.stats["status"] >= counts[0] + 25, 1.0), machine.stats
    return counts


QUIET_S = 0.1


def _check_span(s: dict, ours: int, theirs: int, targets_seen: int) -> None:
    """The counts after `_connected_span`: the STATUS frames counted over it (`ours`) are the ones the board sent (`theirs`), the TARGETs
    sent the ones it read, and each injected fault counted once."""
    assert ours == theirs > 0, (ours, theirs)
    assert s["sent"] == targets_seen and s["sent"] >= 20, (s, targets_seen)
    assert 4 <= s["missed"] <= 6, s  # (5, give or take the race of the injection with the board's own seq step)
    assert s["bad"] >= 1, s
    assert s["enables_acked"] == 1, s
    assert QUIET_S <= s["max_gap"] < 0.25, s  # (the quiet points; STATUS otherwise every 2 ms)
    assert (s["losses"], s["reconnects"]) == (0, 0), s
    assert set(LINK_COUNTS) | {"max_gap", *ENGINE_COUNTS, "log_errors", "raw_dropped"} <= set(s), s
    held = [k for k in ENGINE_COUNTS if k != "resynced"]
    assert [s[k] for k in held] == [0] * len(held), s  # (a held pose: no filter step, no motion abandoned)
    assert s["resynced"] == 1, s  # (the one Enable: the engine re-aims its hold where the machine is, once, #1540)


def _connected_span(machine: RtMachine, board: FakeG474Pty) -> dict:
    """Enable, a held pose, Release, with a seq gap and a corrupt frame injected, between two quiet points; the counts are checked against
    the board's own and returned."""
    assert wait_until(lambda: machine.qok == wire.QOK_ALL, 3.0)
    ours0, board0 = _quiet(machine, board)
    machine.power("enable")
    assert wait_until(lambda: machine.status().state == "on", 2.0)
    assert wait_until(lambda: machine.stats["enables_acked"] == 1, 1.0), machine.stats
    assert wait_until(lambda: machine.stats["sent"] >= 20, 2.0), machine.stats  # (a held pose: a TARGET a tick)
    board.skip_seqs(5)
    assert board.send_raw(b"\x00\x07\x01\x02\x03\x00")  # a frame that is no frame: its CRC fails
    machine.power("release")
    assert wait_until(lambda: machine.status().state == "off", 2.0)
    ours1, board1 = _quiet(machine, board)  # (the TARGETs written before the release have reached the board too)
    s = machine.stats
    _check_span(s, ours1 - ours0, board1 - board0, board.targets_seen)
    return s


def _lose_and_reconnect(machine: RtMachine, board: FakeG474Pty) -> None:
    """The board detached until the link is lost, and back until the daemon reconnects: one loss, one reconnect."""
    board.muted = True
    assert wait_until(lambda: machine.stats["losses"] == 1, 2.0), machine.stats
    board.muted = False
    assert wait_until(lambda: machine.stats["reconnects"] == 1, 5.0), machine.stats
    assert machine.stats["losses"] == 1, machine.stats


def test_the_daemon_counts_what_the_board_sent_and_saw_and_the_close_writes_them():
    """One session on the fake G474 (`_connected_span`, then `_lose_and_reconnect`). The STATUS count is compared with the board's own over a
    connected span (between two quiet points: frames the board writes to a port the daemon has closed are lost on the wire, not to the
    count), the TARGETs with the ones the board read, and the close writes the `closed` row with the counts."""
    q0 = CrankIK(rig_of()).solve(np.zeros(6))
    board = FakeG474Pty(q0, wire.config_crc(IDENTITY.legmap, IDENTITY.sign, IDENTITY.turns, IDENTITY.current_ma))
    try:
        machine = RtMachine(
            board.slave_path, IDENTITY, named(sp2_daemon_binary()), rate_hz=400.0, link_timeout=0.3
        ).open()
        try:
            sent = _connected_span(machine, board)["sent"]
            _lose_and_reconnect(machine, board)
        finally:
            machine.close()
        rows = [(r["losses"], r["reconnects"], r["sent"]) for r in machine.log.events("closed")]
        assert rows == [(1, 1, sent)], rows
    finally:
        board.close()
