"""Script runner: one script clock (host/session/scriptrun.py Progress) under both rigs' runs. A pause eases the progress to rest and holds it; a
resume eases it back and carries on from where it stopped. Pure: no simulator, no link."""

import numpy as np

from host.base.rigdata import EASE
from host.session.scenarios import SCENARIOS
from host.session.scriptrun import Progress
from host.session.scriptrun import ScriptRun


def test_the_clock_holds_on_a_pause_and_carries_on_on_a_resume():
    p = Progress(10.0, ease=0.5)
    t = 0.0
    for _ in range(100):  # 0.1 s running
        t += 0.001
        p.advance(t)
    before = p.prog
    p.want = False
    for _ in range(2000):  # 2 s paused: the rate eases to 0 in 0.5 s, then the progress holds
        t += 0.001
        p.advance(t)
    held = p.prog
    assert p.rate == 0.0 and held - before < 0.5 * 0.5 + 1e-9  # no more than the ease's own travel
    for _ in range(1000):
        t += 0.001
        p.advance(t)
    assert p.prog == held  # still held
    p.want = True
    for _ in range(2000):
        t += 0.001
        p.advance(t)
    assert p.prog > held + 1.0  # carried on


def test_a_platform_script_pauses_on_its_clock_and_is_still_on_its_home_first():
    class Home:  # the way home: a time-based move (host/rules/plan.py's planned move has T, end and a call)
        T, end = 0.2, np.zeros(6)

        def __call__(self, tau):
            return np.full(6, tau)

    home = Home()
    run = ScriptRun("sway", home, t0=0.0)  # a 3 s script: room to pause and resume
    assert np.allclose(run.pose(0.1, None), np.full(6, 0.1))  # going home
    t = 0.2
    for _ in range(300):  # the script's first 0.3 s
        t += 0.001
        run.pose(t, None)
    before = run.elapsed(t)
    assert before > 0.25
    run.progress.want = False  # a pause (script.pause)
    for _ in range(3000):
        t += 0.001
        run.pose(t, None)
    held = run.elapsed(t)
    assert (
        held - before <= EASE / 2 + 0.01 and held < SCENARIOS["heave"].duration
    )  # the ease's own travel (EASE/2 from full speed to rest)
    run.progress.want = True
    for _ in range(1000):  # a second: the ease back to full speed (EASE) and then full speed
        t += 0.001
        run.pose(t, None)
    assert run.elapsed(t) > held + 0.5  # the script goes on
