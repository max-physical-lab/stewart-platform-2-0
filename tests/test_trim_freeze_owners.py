"""The trim freeze has two owners (#1678): the Python FreezeCell (host/session/host.py, served by
host/served/stopadmission.py) and the daemon's TrimState (rtcore sp2-core engine tick.rs), whose
freeze the telemetry carries as flags bit4 (rtcore sp2-daemon protocol.rs; host/rtclient/protocol.py
names no constant for it, so the bit is read raw here). After every Stop and every motion that
follows it, the two must agree: the Python gate (cal writes, Follow admission) and the daemon's
trim ramp are judging the same freeze. Driven through the ws on the emulator (the real daemon stack):
a stream, a stopScript, a stream again; a power Stop, a stream asked of a stopped machine; an
Enable and a new move."""

import asyncio
import json
import time

import pytest

from host.cal.calibrate import HOME

from tests.allowance import allowed
from tests.realws import claimed_ws, emu_server, enable_on, run, until

TRIM_FROZEN = 1 << 4  # telemetry flags bit4: the daemon's trim freeze (sp2-daemon protocol.rs)
SETTLE_S = 30.0  # wall s for the daemon's bit to stand still across stale frames before a snapshot


def _daemon(live):
    client = live.session.machine.client
    assert client is not None, "the session's machine has no daemon client"
    return client.latest_telemetry()


async def _until_settled(live) -> bool:
    """The daemon's trim_frozen bit as it stands once it stops changing frame to frame (the same bit
    on 12 successive telemetry frames): what a snapshot may honestly assert on."""
    deadline = time.monotonic() + SETTLE_S
    seen_t, bit, stable = None, None, 0
    while time.monotonic() < deadline:
        tel = _daemon(live)
        if tel is not None and tel.t_s != seen_t:
            seen_t = tel.t_s
            now = bool(tel.flags & TRIM_FROZEN)
            stable = stable + 1 if now == bit else 0
            bit = now
            if stable >= 12:
                return now
        await asyncio.sleep(0.01)
    raise AssertionError(f"the daemon's trim_frozen bit never settled (last: {bit})")


async def _soft_until(pred, timeout: float) -> bool:
    """Whether `pred` held within `timeout` wall s; a refusal is a snapshot point, not a test
    failure: the phase's freeze agreement is what is asserted, whatever the verb did."""
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        if pred():
            return True
        await asyncio.sleep(0.05)
    return pred()


async def _snapshot(rows: list, live, label: str) -> None:
    """One phase's two owners, after the daemon's bit settles: (label, Python FreezeCell, daemon bit,
    daemon mode kind, board state)."""
    daemon = await _until_settled(live)
    tel = _daemon(live)
    rows.append(
        (
            label,
            bool(live.session.host.trim_frozen),
            daemon,
            None if tel is None else tel.mode_kind,
            live.session.status().state,
        )
    )


@allowed(
    gap=1678,
    why="after a stopScript the Python FreezeCell is frozen but the daemon's TrimState is not "
    "(no EngineCmd::Stop is sent for stopScript; its trailing hold forwards EngineCmd::Hold, which does not freeze)",
)
@pytest.mark.xfail(
    strict=True,
    reason="#1678: the two trim freeze owners disagree after a stopScript (see the allowed why)",
)
def test_the_two_trim_freeze_owners_agree_after_a_stop_and_the_motions_after_it():
    async def go():
        rows: list = []
        async with emu_server(booted=True) as (c, hub, live):
            a, _me = await claimed_ws(c, hub)
            home = [float(x) for x in HOME]
            await enable_on(a, live, 30)
            await _snapshot(rows, live, "enabled")

            up = [home[0], home[1], home[2] + 5.0, 0, 0, 0]
            await a.send_str(json.dumps({"type": "mode", "mode": "stream"}))
            await until(lambda: live.session.mode == "stream", 30)
            await a.send_str(json.dumps({"type": "stream", "target": up}))
            await _soft_until(lambda: abs(live.session.host.setpoint[2] - up[2]) < 0.05, 60)
            await _snapshot(rows, live, "stream running")

            await a.send_str(json.dumps({"type": "stopScript"}))
            await _soft_until(lambda: live.session.host.trim_frozen, 30)
            await _snapshot(rows, live, "after stopScript (its trailing hold)")

            up2 = [home[0], home[1], home[2] + 8.0, 0, 0, 0]
            await a.send_str(json.dumps({"type": "stream", "target": up2}))
            await _soft_until(lambda: abs(live.session.host.setpoint[2] - up2[2]) < 0.05, 60)
            await _snapshot(rows, live, "stream asked again after stopScript")

            await a.send_str(json.dumps({"type": "power", "action": "stop"}))
            await _soft_until(lambda: live.session.status().state == "stopped", 30)
            await _snapshot(rows, live, "after power Stop")

            await a.send_str(json.dumps({"type": "stream", "target": up}))
            await _snapshot(rows, live, "stream asked of the stopped machine")

            await enable_on(a, live, 30)
            await _snapshot(rows, live, "enabled again after the power Stop")

            target = [float(x) for x in live.session.host.setpoint]
            target[2] += 2.0
            await a.send_str(json.dumps({"type": "move", "target": target, "speed": 1.0}))
            await _soft_until(lambda: live.started_by is None, 120)
            await _snapshot(rows, live, "after a new move")
            await a.close()
        return rows

    rows = run(go(), 600)
    disagree = [r for r in rows if r[1] != r[2]]
    assert not disagree, "the two trim freeze owners disagree:\n" + "\n".join(
        f"  {label}: python={py} daemon={daemon} (daemon mode {kind}, board {state})"
        for label, py, daemon, kind, state in rows
    )
