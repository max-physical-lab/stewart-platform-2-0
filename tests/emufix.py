"""The emulator sessions the tests open: a crude-plant cold machine (the calibration tests) and a booted one (the stall and link tests).

One owner for the `Session.open` arguments, so a test module keeps only the fixture scope it needs (`SCALE` is the emulator's time scale)."""

import contextlib
import os
from collections.abc import Iterator

import numpy as np
import pytest

from host.link.calmodel import TURN
from host.safety.accel import guard_readings
from host.safety.lastpose import Keeper
from host.served.realsession import Session
from host.session import machsel

SCALE = float(
    os.environ.get("SP2_EMU_SCALE", "0.25")
)  # 1.0: the wall clock itself (a timing run; the emulator must keep up)


def powered(emu: dict) -> dict:
    """The emulator's launch arguments for a machine whose motor supply is on from the start (`unpowered: False`, the emulator's `--powered`).
    The bench starts dark (launch's default, #511): only a test that is not about power-up asks for a fed machine, through this one owner."""
    return {**emu, "unpowered": False}


def crude_session() -> Session:
    """A cold emulator with the crude plant at scale 0.25, powered, not prepared: the caller closes it."""
    return Session.open(machsel.parse("emu"), scale=0.25, emu=powered({"plant": "crude", "seed": 3}), prepare=False)


def cold_fixture(name: str):
    """`cold = cold_fixture("cold")`: a module-scoped fixture, a cold emulator (off, unbooted, powered, not prepared, at SCALE) closed after the module."""

    def body():
        s = Session.open(machsel.parse("emu"), scale=SCALE, prepare=False, emu=powered({}))
        yield s
        s.close()

    return pytest.fixture(scope="module", name=name)(body)


def wait_booted(session: Session, timeout: float = 15.0) -> None:
    """Wait until a cold emulator finishes booting (`state == 'off'`, all 6 encoders finite, host ticked) instead of sleeping blindly."""
    end = session.clock.now() + timeout
    while session.clock.now() < end:
        st = session.machine.status()
        with session.runner.lock:
            ticked = session.host.enc is not None
        if st.state == "off" and np.isfinite(st.q).all() and ticked:
            session.clock.sleep(0.05)  # settle one batch of host ticks (e.g. continuity keeper)
            return
        session.clock.sleep(0.02)
    raise AssertionError(
        f"emulator did not reach booted 'off' within {timeout:g} s (state={session.machine.status().state!r})"
    )


def booted_session(scale: float = SCALE) -> Session:
    """An emulator already booted and powered (seed 3): the caller closes it."""
    return Session.open(machsel.parse("emu"), scale=scale, emu=powered({"booted": True, "seed": 3}))


class _SentWithStatus(list):
    """The runner's sent log (`set_recording`'s sink: `append((t, q))` per tick), each row kept with the machine's status as it is
    appended: (q sent, the reads, the board state)."""

    def __init__(self, machine) -> None:
        super().__init__()
        self.machine = machine
        self.times: list[float] = []  # each row's tick time (link s), as the runner logs it

    def append(self, row) -> None:
        st = self.machine.status()
        self.times.append(float(row[0]))
        super().append((np.array(row[1], float), st.q.copy(), st.state))


def commanded_accel(rows) -> list[float]:
    """The runtime guard's reading of each tick of a `sent_with_status` log (deg/s², the largest leg's), by host/safety/accel.py
    `guard_readings`; a tick whose time does not advance is left out, as AccelGuard.push leaves it."""
    keep, last = [], -np.inf
    for i, t in enumerate(rows.times):
        if t > last:
            keep.append(i)
            last = t
    if len(keep) < 3:
        return []
    _, a = guard_readings([rows.times[i] for i in keep], [rows[i][0] for i in keep])
    return [float(x) for x in a.max(axis=1)]


@contextlib.contextmanager
def sent_with_status(s: Session) -> Iterator[list]:
    """The crank angles the session's runner sends while the block runs, each as (q, reads, state), through the runners' own recording
    seam (`set_recording`, the one host/served/realrecord.py uses): the Python runner logs each tick it sends, RtRunner each tick of the
    daemon's tape, so a test records either runner alike and never wraps `machine.send`, which the daemon's machine does not play (#1284,
    #1490). The state and reads are the machine's latest as the row is logged: on RtRunner the tape's rows arrive in batches, so that
    status can lag the tick it is kept with by up to a batch."""
    rows = _SentWithStatus(s.machine)
    s.runner.set_recording(rows)
    try:
        yield rows
    finally:
        s.runner.set_recording(None)


def jump_one_status(turns) -> None:
    """The next STATUS the link's detector sees has leg 0 a whole turn on; the ones after agree with the reference again."""
    judge, step = turns.judge, [TURN]

    def jumped(qok, q, t, driven, *rest):
        q = np.array(q, float)
        q[0] += step.pop() if step else 0.0
        return judge(qok, q, t, driven, *rest)

    turns.judge = jumped


def restart_keeper(s) -> None:
    """A hub restart as the keeper sees it: a new one judges the file. boot_truth False, as on the bench (an emulator's own boot reads would be taken
    as truth, #346)."""
    path = s.keeper.path
    s.keeper.stop()
    s.keeper = Keeper(s.machine, path, s.log)
    s.runner.doubt = s.keeper.trip_driven
    s.start_keeper(s.calib, s.calib.rev, boot_truth=False)
