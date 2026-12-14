"""SC10 (#1118, #1110): incident #1109 replayed from the bytes felix recorded. The hub's reader, starved of CPU, read the G474's STATUS
13 s after they were made and lost most of them; the board ran the planned move on time, and the host's guards judged the old, gappy stream.

The fixture is 0.1 s of healthy reads (the lag baseline) and 0.76 s around the trip, cut from `link-20261214-122446.jsonl.raw.16`. It is
fed to a LinkCore at the times the host read it, so it is host logic only: it says nothing about the G474's timing (the bench check does).

Each test below failed on the host before #1115's fix (the recording is the evidence)."""

from __future__ import annotations

import functools
import math
from itertools import pairwise
from pathlib import Path
from types import SimpleNamespace

from host.cal import zerogate
from host.link import wire
from host.link.calmodel import IDENTITY, TURN
from host.link.linkcore import LinkCore
from host.link.linkio import Clock, EventLog
from host.link.linklog import DOWN, read_raw
from tests.linkkit import StubPipe
from tests.livestub import live_stub, resting_machine, session_stub

FIXTURE = Path(__file__).parent / "fixtures" / "reader_lag_1109.raw"
STOP_SEQ = 195  # the guard's `power stop`, written at link t 3636.951
UNANSWERED = 3637.451  # link t: REPLY_TIMEOUT after it, when the host asked what became of it


class At(Clock):
    """Link time as the replay sets it: each chunk is read at the time the host read it."""

    t = 0.0

    def now(self) -> float:
        return self.t


@functools.cache
def records() -> list[tuple[float, int, bytes]]:
    return list(read_raw(FIXTURE))


def replay(until: float = math.inf) -> tuple[LinkCore, list[tuple[float, wire.StatusMsg]]]:
    """A LinkCore that has read everything the host had read by `until`, and those STATUS with their read times."""
    clock, pipe = At(), StubPipe()
    core = LinkCore(connect=lambda: pipe, calib=IDENTITY, clock=clock, log=EventLog(clock=clock), link_timeout=0.5)
    core.tp = pipe
    core.up = True  # (past the handshake: a connected link is the one that checks what each STATUS says)
    seen: list[tuple[float, wire.StatusMsg]] = []
    for t, direction, data in records():
        if direction == DOWN or t > until:
            continue
        clock.t, pipe.reads = t, [data]
        core.pump(0.0)
        if core.msg is not None and (not seen or core.msg is not seen[-1][1]):
            seen.append((t, core.msg))
    return core, seen


def test_the_recording_is_a_move_the_board_ran_on_time_and_the_host_read_13_s_late():
    """The control the tests below rest on: the lag and the loss are in these bytes, and by the G474's own stamps every step is motion."""
    _, seen = replay()
    late = [t - m.status.now for t, m in seen]
    assert max(late) - min(late) > 13.0, "the fixture holds the lagged stretch and the healthy baseline"
    moving = [m for t, m in seen if t > 3636.0]
    assert max((b.seq - a.seq) & 0xFFFF for a, b in pairwise(moving)) > 50, "STATUS were lost"
    speed = max(
        abs(float(b.status.q[0]) - float(a.status.q[0])) / (float(b.status.t[0]) - float(a.status.t[0]))
        for a, b in pairwise(moving)
        if b.status.t[0] - a.status.t[0] > 0.001  # (two reads a tick apart divide a quantum by almost nothing)
    )
    assert math.radians(30) < speed < math.radians(400), f"the crank moved, at no speed it could not: {math.degrees(speed):.0f} deg/s"
    assert max(abs(float(b.status.q[0]) - float(a.status.q[0])) for a, b in pairwise(moving)) >= TURN / 2


def test_motion_across_lost_status_is_no_turn_jump():
    core, _ = replay()
    assert core.jumps == 0, f"turn_jump on legs that only moved: {core.driven_jumps}"


def test_a_stop_is_not_called_unheard_while_the_reads_are_behind():
    core, _ = replay(until=UNANSWERED)
    note = core.ack_note(STOP_SEQ)
    assert "never processed" not in note, note  # (the G474 had processed it: the first STATUS after the reconnect said ack 196)


def test_the_link_reports_how_far_behind_it_reads():
    core, _ = replay(until=UNANSWERED)
    assert core.lag > 10.0


def test_no_motion_is_run_on_the_incidents_reads():
    """SC5 (#1119): the driving gate and the watchdog's question, asked of the recorded link: nothing while it read on time, a refusal in the stretch."""

    def asked(until: float) -> str | None:
        core, _ = replay(until)
        return zerogate.stale(live_stub(spec=SimpleNamespace(kind="real"), session=session_stub(machine=resting_machine(link=core))))

    assert asked(records()[0][0] + 0.05) is None
    assert "nothing is moved on it" in (asked(UNANSWERED) or "")
