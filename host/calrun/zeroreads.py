"""The reads a re-zero stands on (host/calrun/rezero.py, zerocheck.py): the legs at rest, a machine that is on stopped first, and the first settled
reading the G474 made after an ORIGIN. Waiting only, in link time: nothing is written."""

from __future__ import annotations


import numpy as np

from host.base.linkvocab import LinkError
from host.cal.camnoise import (
    STILL,
)  # a leg that moved more than this while it was watched is not at rest: no zero is taken from it

FRESH_WAIT = 0.5  # link s for the first reading after an ORIGIN: a STATUS comes every tick (~1.25 ms), and a silence past LINK_TIMEOUT (50 ms) reads as a fault
STILL_WAIT_S = 3.0  # link s a leg may take to settle after an ORIGIN before still() refuses it (#1669) or read_after gives up (#1687)
SETTLED = (
    "off",
    "stopped",
)  # the states an ORIGIN is taken in (firmware/g474/core/fw_config.c fw_origin: off or stopped only)


def still(session, seconds: float = 0.3) -> np.ndarray:
    """The crank angles once every leg holds still across one `seconds` window: consecutive samples are compared, and a leg still
    settling (its sag after an ORIGIN) is waited for — judged on the samples, bounded by STILL_WAIT_S of session time, never on
    wall-clock (#1669). ValueError, naming the legs still moving or unknown (a NaN leg is never still), after the bound."""
    a = session.machine.status().q.copy()
    end = session.clock.now() + STILL_WAIT_S
    while True:
        session.clock.sleep(seconds)
        b = session.machine.status().q.copy()
        moved = np.abs(b - a)
        if np.all(moved < STILL):  # (NaN: a leg with no angle: never still)
            return b
        a = b
        if session.clock.now() >= end:
            raise ValueError(
                f"legs {np.flatnonzero(~(moved < STILL)).tolist()} are moving or unknown: a zero is taken at rest"
            )


def applied_stamp(session, m) -> float:
    """The board's clock in a STATUS it made after the ORIGIN just applied: the first whose cfg is the new config's CRC (fw_origin relabels the angles and
    computes the CRC in one step). The newest STATUS here when the reply comes does not do: on a busy host one made before the ORIGIN can still be on its
    way, with a later stamp and the old turns. A machine that has no config to expect answers in step, with nothing on its way. ValueError when the new
    cfg does not come within FRESH_WAIT link s: nothing is judged from its reads."""
    if not (expect := getattr(m, "expect", 0)):
        return m.status().now
    clock = session.clock
    end = clock.now() + FRESH_WAIT
    while (cur := m.msg) is None or cur.cfg != expect:
        if clock.now() >= end:
            got = "nothing" if cur is None else f"cfg {cur.cfg:#x}"
            raise ValueError(
                f"rezero: the G474 reports {got}, not the ORIGIN's cfg {expect:#x}, within {FRESH_WAIT:g} s: "
                "nothing is judged from its reads"
            )
        clock.sleep(0.01)
    return cur.status.now


def read_after(session, sent_after: float, wait: float = FRESH_WAIT) -> np.ndarray:
    """The crank angles of the first settled STATUS the G474 sent after its clock read `sent_after` (`applied_stamp`: one it made after the
    ORIGIN): fresh samples are taken until two in a row agree within STILL, as `still` waits for its samples, so a plant still sagging after the
    relabel is not judged mid-flight (#1687). A fault, or a state an ORIGIN is not taken in, is never returned. ValueError when no fresh sample
    arrives within `wait` link s, or none settles within STILL_WAIT_S of the first fresh one: nothing is judged from a stale or a still-moving read."""
    m, clock = session.machine, session.clock
    end, settled_by, prev = clock.now() + wait, None, None
    while True:
        st = m.status()
        if st.state in SETTLED and st.now > sent_after:
            q = st.q.copy()
            if prev is not None and np.all(np.abs(q - prev) < STILL):
                return q
            if prev is None:
                settled_by = clock.now() + STILL_WAIT_S  # (the settling bound runs from the first fresh sample)
            prev = q
        now = clock.now()
        if settled_by is None and now >= end:
            raise ValueError(
                f"rezero: no fresh reading {wait:g} s after ORIGIN (the last status: {st.state}"
                + (f", {st.fault}" if st.fault else "")
                + ")"
            )
        if settled_by is not None and now >= settled_by:
            raise ValueError(
                f"rezero: no settled fresh reading {STILL_WAIT_S:g} s after ORIGIN (the last status: {st.state}"
                + (f", {st.fault}" if st.fault else "")
                + ")"
            )
        clock.sleep(0.01)


def settle_for_zero(session) -> None:
    """A machine that is on is stopped first (braked and holding, the same hold as a stop); a zero is taken only off or stopped."""
    m = session.machine
    if m.status().state == "on":
        try:
            m.power("stop")
        except (ValueError, LinkError):  # (somebody stopped it a moment ago: the status read here was older)
            pass
        for _ in range(100):
            session.clock.sleep(0.02)
            if m.status().state == "stopped":
                break
    state = m.status().state
    if state not in ("off", "stopped"):
        raise ValueError(f"rezero: not while {state} (off or stopped)")
