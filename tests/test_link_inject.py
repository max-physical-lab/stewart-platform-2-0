"""#1118 (SC10 B): `link inject` puts a fault into the hub's TARGET stream alone, so the G474's side of a bad link is exercised with the hub running:
a silence (drop), old targets arriving together (delay), a tag it has already passed (repeat). The window itself, then each on the emulated G474."""

import json

import numpy as np
import pytest

from host.base import fwcfg

from host.link import wire
from host.link.targetgap import FLUSH_LATE_S, TargetFault
from host.served import realscripts
from host.session.brake import Brake
from tests.realws import emu_server, enable_on, next_msg, run, until

FW_QUIET_S = fwcfg.const("USB_QUIET")  # host silence past this: the G474 holds
FW_AGE_S = fwcfg.const(
    "PLAY_AGE"
)  # a TARGET that arrives this much later than the host made it: the G474 drops it (#1116)
SLACK = 16  # TARGETs: what is in flight at either reading, and the frame or two at the age bound (20 ms of the stream)


def test_outside_its_window_every_frame_passes_as_it_is():
    f = TargetFault()
    assert f.frames("a", 0.0, True) == ["a"]
    f.arm("drop", now=10.0, after=1.0, secs=0.5)
    assert f.frames("b", 10.9, True) == ["b"]
    assert f.frames("c", 11.0, True) == [] and f.frames("d", 11.49, True) == []
    assert f.frames("e", 11.5, True) == ["e"] and f.mode is None


def test_delayed_frames_are_written_together_in_their_order():
    f = TargetFault()
    f.arm("delay", now=0.0, after=0.0, secs=0.5)
    assert f.frames("a", 0.1, True) == [] and f.frames("b", 0.2, True) == []
    assert f.frames("c", 0.5, True) == ["a", "b", "c"]


def test_repeat_follows_each_frame_with_the_windows_first_again():
    f = TargetFault()
    f.arm("repeat", now=0.0, after=0.0, secs=0.5)
    assert [f.frames(x, t, True) for x, t in (("a", 0.0), ("b", 0.1), ("c", 0.2), ("d", 0.6))] == [
        ["a"],
        ["b", "a"],
        ["c", "a"],
        ["d"],
    ]


@pytest.mark.parametrize("ended_by", ["a stop", "a stream that did not come back"])
def test_frames_held_from_before_the_machine_stopped_are_never_written(ended_by):
    f = TargetFault()
    f.arm("delay", now=0.0, after=0.0, secs=0.5)
    assert f.frames("old", 0.1, True) == []
    if ended_by == "a stop":
        assert f.frames("held still", 0.2, False) == ["held still"]
        assert f.frames("enabled again", 0.3, True) == ["enabled again"]
    else:
        assert f.frames("much later", 0.5 + FLUSH_LATE_S, True) == ["much later"]


def test_a_mode_that_does_not_exist_is_refused():
    with pytest.raises(ValueError, match="drop, delay, repeat"):
        TargetFault().arm("reorder", now=0.0, after=0.0, secs=0.5)


def braked(host) -> bool:
    """The host's stop has come to rest: no Brake, or its time T is over (host/session/brake.py)."""
    m = host.mode
    return not isinstance(m, Brake) or host.t >= m.t0 + m.T


@pytest.mark.parametrize("mode", ["drop", "delay", "repeat"])
def test_the_board_takes_an_injected_fault_in_the_middle_of_a_move(mode):
    """A repeat is no silence: the Move lands. A drop or a delay is a silence past the G474's limit: it holds, and (SC3, #1199) the Move is
    abandoned, the stream coming back does not end the hold, and a new Move's MOTION does; that one lands."""

    async def go():
        async with emu_server(booted=True) as (c, hub, live):
            a = await c.ws_connect("/ws")
            me = (await next_msg(a, "hello"))["you"]
            await a.send_str(json.dumps({"type": "claim"}))
            await until(lambda: hub.lease.holder == me)
            await enable_on(a, live, 60)
            link = live.session.machine.link
            target = np.asarray(live.session.ready()[0].home, float) + np.array([0, 0, 6.0, 0, 0, 0])
            move = json.dumps({"type": "move", "target": target.tolist(), "speed": 0.2})
            await a.send_str(move)
            await until(
                lambda: (realscripts.home_offset(live.session) or 0.0) > 0.3 and live.started_by is not None, 120
            )  # moving
            written, write = [], link.write  # written: how late each TARGET went down the wire (link now - its tag)

            def spy(msg, *args, **kw):
                if isinstance(msg, wire.Target):
                    written.append(link.clock.now() - msg.tag)
                return write(msg, *args, **kw)

            link.write, applied = spy, link.msg.tgt
            await a.send_str(json.dumps({"type": "link", "action": "inject", "mode": mode, "secs": 0.6}))
            await next_msg(a, "link")
            if (
                mode != "repeat"
            ):  # the board held: the Move is abandoned, the hold stands with the link up, a new Move ends it
                await until(lambda: live.started_by is None and link.health()[-1][1].quiet[1] == 1, 60)
                assert live.session.machine.lost is None and not link.deaf
                await until(
                    lambda: link.clock.now() >= link.inject.end and braked(live.session.host), 60
                )  # a Move sent sooner meets the window's own silence (a second hold: it is abandoned) or the brake's moving setpoint
                # (refused: the machine moved while it was certified, tests/test_real_modes_emu.py pins that refusal); 32833, 32834
                await a.send_str(move)
                await until(lambda: live.started_by is not None, 60)
            await until(lambda: link.inject.mode is None, 60)  # the window is over: the stream flows again
            after = link.health()[-1][1].seq
            await until(
                lambda: (link.health()[-1][1].seq - after) % 65536 >= 2 and link.health()[-1][1].quiet[1] == 0, 60
            )  # and the board says so
            await until(lambda: live.started_by is None, 240)  # the Move ran to its end
            sent, applied = len(written), (link.msg.tgt - applied) % 65536
            stale = sum(
                late - min(written) > FW_AGE_S for late in written
            )  # the gate's own rule, on the frames as written
            quiet = link.health()[-1][1].quiet
            if mode == "repeat":  # each old tag is left out of the board's count, and is no silence
                assert quiet[0] == 0 and applied < 0.8 * sent, (quiet, sent, applied)
            else:  # the board saw no TARGET for longer than its limit, held, and took the host back at its MOTION
                assert quiet[0] == 1 and quiet[2] >= 1000 * FW_QUIET_S, quiet
                # drop writes nothing late, so all of it is taken; delay writes the window's frames at once: only those younger than
                # the gate's age are taken (about FW_AGE_S of the 0.6 s), the older ones are dropped uncounted
                assert (stale > 0) == (mode == "delay") and abs(sent - applied - stale) <= SLACK, (sent, applied, stale)
            st = live.session.machine.status()
            assert st.state == "on" and not st.fault, st
            await a.close()

    run(go(), 400)
