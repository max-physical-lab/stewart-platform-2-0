"""The emulator sessions the tests open: a crude-plant cold machine (the calibration tests) and a booted one (the stall and link tests).

One owner for the `open_session` arguments, so a test module keeps only the fixture scope it needs (`SCALE` is the emulator's time scale)."""

import contextlib
import math
import os
from collections.abc import Iterator

import numpy as np
import pytest

from host.served import sessionopen
from host.rtclient.protocol import BOARD_STATES
from host.safety.accel import guard_readings
from host.safety.lastpose import Keeper
from host.served.realsession import Session
from host.session import machsel

# Link s per wall s asked of every emulated session the tests open, the SIM hub's own rate. A loaded computer needs no lower one: link time
# never passes the emulator's world (host/base/clock.py AHEAD), so a slow emulator holds the clock and no link-time budget runs out on it,
# while a lower rate makes every test sleep the difference on any computer.
SCALE = float(os.environ.get("SP2_EMU_SCALE", "1.0"))


def powered(emu: dict) -> dict:
    """The emulator's launch arguments for a machine whose motor supply is on from the start (`unpowered: False`, the emulator's `--powered`).
    The bench starts dark (launch's default, #511): only a test that is not about power-up asks for a fed machine, through this one owner."""
    return {**emu, "unpowered": False}


DARK_READY_S = 2.0  # link s


@contextlib.contextmanager
def dark_start() -> Iterator[None]:
    """For a machine opened with its motor supply off: no drive can read, so the open waits all of its READY_TIMEOUT (15 link s,
    host/served/sessionopen.py) before the session stands connected and `waiting`. Here it waits DARK_READY_S, enough for the link and its
    clock. Not for a fed machine: its drives' first reads take longer."""
    wait = sessionopen.await_ready
    with pytest.MonkeyPatch.context() as mp:
        mp.setattr(sessionopen, "await_ready", lambda s, timeout: wait(s, min(timeout, DARK_READY_S)))
        yield


def crude_session() -> Session:
    """A cold emulator with the crude plant at SCALE, powered, not prepared: the caller closes it."""
    return sessionopen.open_session(
        machsel.parse("emu"), scale=SCALE, emu=powered({"plant": "crude", "seed": 3}), prepare=False
    )


def cold_fixture(name: str):
    """`cold = cold_fixture("cold")`: a module-scoped fixture, a cold emulator (off, unbooted, powered, not prepared, at SCALE) closed after the module."""

    def body():
        s = sessionopen.open_session(machsel.parse("emu"), scale=SCALE, prepare=False, emu=powered({}))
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
    return sessionopen.open_session(machsel.parse("emu"), scale=scale, emu=powered({"booted": True, "seed": 3}))


class _SentTicks(list):
    """Ticks of the daemon's tape, each as (q, the reads, the board state) of that tick, and in `times` its time (host link s)."""

    def __init__(self, machine) -> None:
        super().__init__()
        self.machine = machine
        self.times: list[float] = []

    def take(self, samples) -> None:
        for x in samples:
            t = self.machine.host_time(x.link_s)
            if math.isfinite(t):  # (a tick with no host time is not kept, as the runner keeps none: #1327)
                self.append((np.array(x.q_cmd, float), np.array(x.q_read, float), BOARD_STATES.get(x.board_state)))
                self.times.append(t)


def commanded_accel(rows) -> list[float]:
    """The runtime guard's reading of each tick of a `sent_with_status` log (deg/s², the largest leg's), by host/safety/accel.py
    `guard_readings`; a tick whose time does not advance is left out, as the daemon's guard leaves it."""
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
def sent_with_status(s: Session) -> Iterator[_SentTicks]:
    """Every tick of the daemon while the block runs, each as (q, reads, state), all three from the tick's own tape row. The machine's newest
    status is no substitute: it comes on a stream of its own and can be a tick ahead of the rows it arrives with, so the last tick before the
    board is on would be kept as an on one. That tick sent nothing: with the board not on, q is the engine's angle before the trim
    (host/rtclient/protocol.py TapeSample.q_cmd), which is off the reads by the calibrated zero. Beside the runner's tap, which it leaves in
    place."""
    rows, runner = _SentTicks(s.machine), s.machine.on_tape_cb

    def tap(samples) -> None:
        if runner is not None:
            runner(samples)
        rows.take(samples)

    s.machine.on_tape_cb = tap
    try:
        yield rows
    finally:
        s.machine.on_tape_cb = runner


def restart_keeper(s) -> None:
    """A hub restart as the keeper sees it: a new one judges the file. boot_truth False, as on the bench (an emulator's own boot reads would be taken
    as truth, #346)."""
    path = s.keeper.path
    s.keeper.stop()
    s.keeper = Keeper(s.machine, path, s.log)
    s.runner.doubt = s.keeper.trip_driven
    s.start_keeper(s.calib, s.calib.rev, boot_truth=False)
