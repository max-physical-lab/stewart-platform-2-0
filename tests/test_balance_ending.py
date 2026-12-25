"""The watchdog's end of a Balance (host/served/realhold.py `watch`) when the platform's pose is lost: no tick asks a mode for a pose then, so no ball
can be put down (#1923). Through the real hub: tests/test_balance_ending_emu.py."""

from __future__ import annotations

from types import SimpleNamespace

import pytest

from host.safety.ladder import STAGES
from host.safety.trialmeter import Trial
from host.served import realhold
from host.session.modes import Balance

from tests.livestub import host_stub, live_stub, session_stub
from tests.test_ballplay import Bench


def _to_end(bal: Balance, ends: str, lost: str | None):
    """A hub whose Balance is to end, because its page has left, its time is up or both -> (it, its log's events, the holds it was asked for)."""
    told: list[str] = []
    held: list[str | None] = []
    log = SimpleNamespace(add=lambda what, **_: told.append(what))
    session = session_stub(host=host_stub(mode=bal, power="on", lost=lost, t=20.0), log=log)

    def hold(why=None, ends=None):
        assert ends is bal, "the hold does not say what it ends: it would end what took the Balance's place"
        held.append(why)

    live = live_stub(session=session, hold=hold)
    if ends != "its time is up":
        live.started_by = 1
    if ends != "its page has left":
        live.trials.trial = Trial("balance", next(iter(STAGES)), 1.0, 0.0, 10.0)
    return live, told, held


@pytest.mark.parametrize("ends", ["its page has left", "its time is up"])
def test_with_the_pose_lost_no_ball_is_put_down(rig_json, ends):
    """No tick asks a mode for a pose then: the hold comes at once, and the tape does not say that the ball was brought to the centre from here on."""
    b = Bench(rig_json)
    live, told, held = _to_end(b.bal, ends, "no platform pose")
    realhold.watch(live)
    assert len(held) == 1 and not b.bal.ending and told == []


@pytest.mark.parametrize("ends", ["its page has left", "its time is up", "both at once"])
def test_a_pose_lost_while_the_ball_is_put_down_ends_the_wait_and_a_trial_whose_time_was_up_is_done(rig_json, ends):
    """No tick would ever level the plate. A hold with a reason ends the trial for it: a page that left as the time ran out is none."""
    b = Bench(rig_json)
    live, told, held = _to_end(b.bal, ends, None)
    realhold.watch(live)
    assert held == [] and b.bal.ending and told == ["put_down"]
    live.session.host.lost = "no platform pose"
    realhold.watch(live)
    (why,) = held
    assert (why is not None and "no longer leads" in why) if ends == "its page has left" else why is None
