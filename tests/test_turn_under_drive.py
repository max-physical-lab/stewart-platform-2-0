"""#929: a leg's read that jumps a whole turn while its drive is on. The drive turns the shaft until the read matches the command again, so no
later look at the angles sees it: the jump itself holds Enable (host/safety/lastpose.py driven_relabel), across a hub restart too, until a seed.
The link decides which jumps were under drive (host/link/linkcore.py); the emulated run is tests/test_crankrig_turn_emu.py."""

from types import SimpleNamespace
from typing import Any, cast

import pytest

from host.link import wire
from host.link.calmodel import TURN
from host.link.linkcore import LinkCore
from host.link.turnjump import TurnJumps
from host.safety import continuity as c
from host.safety.lastpose import Keeper


def _status(q0, t, state) -> Any:
    return SimpleNamespace(qok=wire.QOK_ALL, status=SimpleNamespace(q=[q0] + [0.0] * 5, t=[t] * 6, state=state))


@pytest.mark.parametrize(
    ("before", "now", "driven"),
    [("on", "on", 1), ("on", "stopped", 1), ("enabling", "on", 1), ("off", "off", 0), ("stopped", "stopped", 0)],
)
def test_a_relabel_counts_as_under_drive_only_with_the_drives_on(before, now, driven):
    """Off or stopped, a whole-turn step is an ORIGIN or a CONFIG doing its job; on, nothing re-labels a leg."""
    core = SimpleNamespace(
        turns=TurnJumps(wire.N), jumps=0, driven_jumps=(0,) * wire.N, log=SimpleNamespace(add=lambda *a, **k: None)
    )
    LinkCore.track_turns(cast(Any, core), _status(0.0, 1.0, before), before)
    LinkCore.track_turns(cast(Any, core), _status(TURN, 1.001, now), before)
    assert core.jumps == 1
    assert core.driven_jumps == (driven,) + (0,) * 5


@pytest.mark.parametrize("gap", [0.025, 0.030, 0.5])
@pytest.mark.parametrize(("state", "driven"), [("on", 1), ("off", 0)])
def test_with_the_drives_on_a_half_turn_step_across_a_gap_is_never_motion(gap, state, driven):
    """#934: two STATUS a gap apart, a whole turn between them, no repeated stamp before them to unsettle the leg. Off drives keep the bound
    (#334: a crank moved by hand may make the step); driven ones have nothing that moves them half a turn between two reads."""
    core = SimpleNamespace(
        turns=TurnJumps(wire.N), jumps=0, driven_jumps=(0,) * wire.N, log=SimpleNamespace(add=lambda *a, **k: None)
    )
    for t in (1.0, 2.5, 2.5 + gap):  # (the first read's unsettled second is over at 2.5)
        LinkCore.track_turns(cast(Any, core), _status(TURN if t > 2.5 else 0.0, t, state), state)
    assert core.jumps == driven and core.driven_jumps == (driven,) + (0,) * 5


def _machine():
    """The machine a Keeper reads, standing exactly where its reference says."""
    calib = SimpleNamespace(sign=[1] * 6, turns=[0] * 6, rev=0)
    m = SimpleNamespace(
        clock=SimpleNamespace(now=lambda: 0.0),
        qok=wire.QOK_ALL,
        lost=None,
        rx=0.0,
        hold_enable=None,
        jumps=0,
        calib=calib,
    )
    m.driven_jumps = (0,) * 6
    m.status = lambda: SimpleNamespace(state="stopped", q=[0.0] * 6)
    return cast(Any, m)


def test_a_jump_under_drive_holds_though_the_angles_agree_and_the_next_session_holds_too(tmp_path):
    p = str(tmp_path / "last_pose.json")
    m = _machine()
    k = Keeper(m, p)
    c.seed_last_pose(p, [0.0] * 6, k.frame(), 1, 0.0, qok=wire.QOK_ALL)
    k.check()
    assert k.held is None and k.driven_relabel() is None

    m.driven_jumps = (0, 0, 1, 0, 0, 0)
    why = k.driven_relabel()
    assert why is not None and "continuity leg 2" in why and m.hold_enable == why and k.doubted == (2,)
    assert k.driven_relabel() is None  # once: the runner trips on it once

    k.housekeep()  # the mark is written by the housekeeping pass, not the tick
    last = c.read_last_pose(p, k.frame())
    assert last is not None and last.doubt == (2,) and last.q == (0.0,) * 6

    again = Keeper(_machine(), p)  # a hub restart: the angles agree with the file
    again.check()
    assert again.held is not None and "continuity leg 2" in again.held and again.doubted == (2,)
    again.housekeep()
    assert c.read_last_pose(p, again.frame()) == last  # and no periodic write wipes the mark

    again.seed(
        again.machine.calib, None, proved=[0, 1, 3, 4, 5]
    )  # a commit of the other legs proves nothing about this one (#935)
    kept = c.read_last_pose(p, again.frame())
    assert (
        again.held is not None
        and again.machine.hold_enable == again.held
        and again.doubted == (2,)
        and kept is not None
        and kept.doubt == (2,)
    )

    again.seed(again.machine.calib, None, proved=[2])  # the turn resolved
    cleared = c.read_last_pose(p, again.frame())
    assert again.held is None and again.machine.hold_enable is None and cleared is not None and cleared.doubt == ()


def test_a_commit_of_another_leg_keeps_a_leg_the_continuity_check_found_a_turn_off(tmp_path):
    m = _machine()
    k = Keeper(m, str(tmp_path / "last_pose.json"))
    c.seed_last_pose(k.path, [0.0] * 6, k.frame(), 1, 0.0, qok=wire.QOK_ALL)
    m.status = lambda: SimpleNamespace(state="stopped", q=[0.0, TURN, 0.0, 0.0, 0.0, 0.0])
    k.check()
    assert k.doubted == (1,)
    k.seed(m.calib, None, proved=[0])
    kept = c.read_last_pose(k.path, k.frame())
    assert k.doubted == (1,) and m.hold_enable == k.held and kept is not None and kept.doubt == (1,)


@pytest.mark.parametrize("first", ["check", "housekeep"])
def test_the_runner_is_told_of_a_jump_another_look_latched(tmp_path, first):
    m = _machine()
    k = Keeper(m, str(tmp_path / "last_pose.json"))
    c.seed_last_pose(k.path, [0.0] * 6, k.frame(), 1, 0.0, qok=wire.QOK_ALL)
    m.driven_jumps = (1, 0, 0, 0, 0, 0)
    getattr(k, first)()  # an Enable's check or a housekeeping pass gets there before the tick
    assert m.hold_enable is not None and "continuity leg 0" in m.hold_enable
    assert k.driven_relabel() == m.hold_enable and k.driven_relabel() is None
