"""Three questions to the recalibration on one state for hold, park and cancel (batch 5), each on the job's own test world: tests/test_recalibrate.py World."""
import inspect, tempfile, time
from pathlib import Path
from types import SimpleNamespace
import numpy as np, pytest
from host.base.refused import Refused
from host.served import realmove, recalibrate
from host.session import holding, leasing
from tests import test_recalibrate as T

NEW = "work" in inspect.signature(recalibrate.Recalibrate.start).parameters  # (main's job is told the Stop count)
NEAR = T.HOME + np.array([0.9, 0.9, 0.9, 0.9, 0, 0])  # near home for the look, not there for the move


def world(mp, **kw):
    w = T.World(mp, **kw)
    if not NEW:
        w.start = lambda: w.job.start(T.PAGE, ("me", "page"), 3)
    return w


def ends(w, how):
    if how == "a Stop":
        if NEW: w.live.stops.epoch += 1
        else: w.stopped_since = True
    elif how == "a cancel":
        w.job.cancel("power release")
    elif how == "the bench hold's end":
        leasing._end_under(w.live, "h1", "the hold on the bench ran out")


def settle_refused(how):
    """Near home on trusted zeros, the last move is refused by what comes while it is certified."""
    with pytest.MonkeyPatch.context() as mp:
        w = world(mp, looks=(T.trusted,), pose=NEAR)
        def start(live, page, msg, *a, **k):
            ends(w, how)
            raise Refused("move: not run: it is over")
        mp.setattr(recalibrate.realmove, "start", start)
        w.start()
        return w.end()


def enable_refused(how):
    """The same, seen at the last Enable's own wait (require_on)."""
    with pytest.MonkeyPatch.context() as mp:
        w = world(mp, looks=(T.trusted,), pose=NEAR)
        def on(settle=False):
            ends(w, how)
            raise Refused("the drives are not on")
        w.session.require_on = on
        w.start()
        return w.end()


def takeover():
    """A person's `claim.take` while the job, asked for under the bench hold h1, moves home: is its work over, and what does it do after?"""
    with pytest.MonkeyPatch.context() as mp, tempfile.TemporaryDirectory() as d:
        real_holder = leasing.holder
        w = world(mp)
        mp.setattr(holding, "record_path", lambda: Path(d) / holding.FILE)
        mp.setattr(recalibrate.leasing, "holder", real_holder)
        holding.take(holding.record_path(), "h1", "a job", "a window")
        idle = w.live.idle
        idle.hold_id, idle.saw_hold, idle.lift, idle.pin = "h1", (lambda h: setattr(idle, "hold_id", h)), (lambda why: None), (lambda why: None)
        mp.setattr(leasing, "role", lambda live, page: "gui" if page == 9 else "agent")
        if NEW:
            real = w._start
            def start(live, page, msg):  # (as reallive.check_install: nobody else may have the machine)
                if (has := leasing.holder(live)) is not None and live.lease.holder != page: raise ValueError(f"not run: {has}")
                real(live, page, msg)
            mp.setattr(recalibrate.realmove, "start", start)
        w.move_ends = lambda go: None  # it goes on until told
        w.start(); T.until_step(w, "home")
        n = len(w.powers)
        leasing.admit_claim(w.live, {"type": "claim", "action": "take", "who": "a person"}, 9)
        for _ in range(3): leasing.watch_hold(w.live)
        over = w.work.over if NEW else None
        time.sleep(0.2)
        said = {"over": over, "running": w.job.running, "the person's `mode idle`": w.job.refusal({"type": "mode", "mode": "idle"}, w.live.policy, False)}
        w.arrive()
        return {**said, "end": w.end(), "powers after the takeover": w.powers[n:]}


def said_after(gap):
    """`park --after 30` by a page whose own lease lapsed: whose turn it is after its next claim."""
    from hwc.serve.lease import Lease
    t = [100.0]
    live = SimpleNamespace(lease=Lease(clock=lambda: t[0]), stops=SimpleNamespace(epoch=0), idle=SimpleNamespace(hold_id=None), _out=print, policy=None)
    leasing.admit_claim(live, {"type": "claim"}, 1); live.lease.hand(1)
    was = leasing.turn(live); t[0] += gap
    leasing.admit_claim(live, {"type": "claim"}, 1); live.lease.hand(1)
    return leasing.turn(live) == was


if __name__ == "__main__":
    for how in ("a Stop", "a cancel") + (("the bench hold's end",) if NEW else ()):
        for f in (settle_refused, enable_refused):
            r = f(how); print(f"{f.__name__:15} {how:21} -> {r['code']:8} {r['why']}", flush=True)
    if NEW:
        print("takeover", takeover())
        print("the same page's turn goes on: after 2 s", said_after(2.0), " after 6 s", said_after(6.0))
