"""Probe (review of served-host): at every line of what installs, ends and hands over a run, (a) an exception is planted, (b) a Stop arrives on its own
thread. After each: who is on the tap, who drives, and that each run that began ended exactly once or is still on. Prints one row per broken rule."""

from __future__ import annotations

import json
import os
import sys
import threading
import traceback
from types import SimpleNamespace

import pytest

from host.served import realhold, reallive, realmodes, realrecord, realsessionrec, runfiles
from host.session.host import Hold
from tests.test_real_stop_epoch import STOP
from tests.test_run_replaced import Served, _mode

FUNCS = [
    realhold.make_way,
    realhold.locked,
    realhold._finish,
    realhold._close_run,
    realhold.close,
    realhold._keep_ball,
    realmodes._start,
    realmodes.install_trial,
    realmodes.refuse_second_tap,
    reallive.RealLive.drive,
    reallive.RealLive.make_way,
    realsessionrec.handover.__wrapped__,
    realsessionrec.yield_auto,
    realsessionrec._take,
    realsessionrec._save,
    realrecord.ServedRecording.attach,
    realrecord.ServedRecording.detach,
    realrecord.ServedRecording._unwind,
]
CODES = {f.__code__: f.__qualname__ for f in FUNCS}
OUT = os.environ.get("OUT", "/tmp")


class At:
    """`do()` at the n-th line event of FUNCS on this thread."""

    def __init__(self, n, do):
        self.n, self.do, self.i, self.where = n, do, 0, None

    def glob(self, frame, event, arg):
        return self.line if frame.f_code in CODES else None

    def line(self, frame, event, arg):
        if event == "line":
            self.i += 1
            if self.i == self.n:
                self.where = f"{CODES[frame.f_code]}:{frame.f_lineno}"
                self.do()
        return self.line

    def run(self, fn):
        sys.settrace(self.glob)
        try:
            return fn()
        finally:
            sys.settrace(None)


class Seen(Served):
    """`under_lock` only when the thread that makes the end holds the tick's lock itself."""

    def end(self, run, what, why):
        self.ends.append((run, what, why))
        if self.live.session.runner.lock._is_owned():
            self.under_lock.append(run)


class Planted(RuntimeError):
    pass


def plant():
    raise Planted("planted")


def first(served, how):
    if how == "auto":  # a trial with no recording of its own, and the automatic one on the tap
        served.trial(None)
        rec = realrecord.ServedRecording("auto", "auto", {"kind": "session", "machine": "real:x", "auto": True})
        rec.motion = SimpleNamespace(span=lambda: (0.0, 1.0), over=lambda t: False, see=lambda *a: None)
        s = served.live.session
        rec.attach(s.host, s.machine, s.runner, ball=None)
        served.live.recs.session_rec = rec
    else:
        served.trial("one")
    served.began = served.live.stops.epoch  # (the Stop count a page's start is admitted under)


SECOND = {
    "trial": lambda v: v.trial("two"),
    "stream": lambda v: v.live.drive(1, _mode(), epoch=v.began),
    "script": lambda v: v.live.drive(
        1,
        SimpleNamespace(label="script", outcome=None),
        recording=realrecord.ServedRecording("two", "a routine", {}),
        epoch=v.began,
    ),
    "close": lambda v: realhold.close(v.live),
}


def rules(v, how, second, raised):
    """The broken rules, as words."""
    bad, live, s = [], v.live, v.live.session
    free = []
    t = threading.Thread(target=lambda: free.append(s.runner.lock.acquire(timeout=1.0) and s.runner.lock.release() is None))
    t.start()
    t.join()
    if free != [True]:
        bad.append("the lock is held")
        return bad
    on = [r for r in (live.recs.recording, live.recs.session_rec) if r is not None]
    log = s.runner.sent_log
    if (log is None) != (not on) or (on and log is not on[0].sent):
        bad.append(f"the tap: sent_log {'on' if log is not None else 'off'}, owners {[r.name for r in on]}")
    if len(on) > 1:
        bad.append("two recordings on")
    if not on and "tick" in s.host.__dict__:
        bad.append("the host's tick is still wrapped")
    m = s.host.mode
    drives = not isinstance(m, Hold)
    if drives and m.label == "balance" and live.trials.trial is None:
        bad.append("a Balance drives without its trial")
    if live.trials.trial is not None and not (drives and m.label == "balance"):
        bad.append(f"a trial is on under {type(m).__name__} {getattr(m, 'label', None)}")
    if raised is not None and drives and m.label != "balance":
        bad.append(f"the start was refused ({raised}) and its {m.label} drives")
    if raised is not None and drives and m.label == "balance" and live.trials.trial is not None:
        rec = live.trials.trial.record
        if second == "trial" and rec == "two":
            bad.append(f"the start was refused ({raised}) and its trial drives")
    began = [("one", "verdict"), ("one", "tape")] if how == "rec" else [(None, "verdict"), ("auto", "tape")]
    for run, what in began:
        n = sum(1 for e in v.ends if e[:2] == (run, what))
        still = (what == "verdict" and live.trials.trial is not None and live.trials.trial.record == run) or (
            what == "tape" and run in [r.name for r in on]
        )
        if n + still != 1:
            bad.append(f"{run}'s {what}: made {n} times, still on: {still}")
    if v.under_lock:
        bad.append(f"made under the lock: {v.under_lock}")
    return bad


@pytest.mark.parametrize("how", ["rec", "auto"])
@pytest.mark.parametrize("second", list(SECOND))
def test_an_exception_at_every_line(monkeypatch, tmp_path, how, second):
    rows, n = [], 0
    while True:
        n += 1
        with monkeypatch.context() as m:
            v = Seen(m, tmp_path / f"{how}{second}{n}")
            first(v, how)
            at = At(n, plant)
            raised = None
            try:
                at.run(lambda: SECOND[second](v))
            except Exception as e:  # noqa: BLE001
                raised = f"{type(e).__name__}: {e}"
            if at.where is None:
                break
            bad = rules(v, how, second, raised)
            after = None
            try:
                if v.live.recs.session_rec is not None and v.live.recs.session_rec.name == "auto":
                    pass
                v.trial("three")
                if v.tapped() != "three":
                    after = f"tapped {v.tapped()}"
            except Exception as e:  # noqa: BLE001
                after = f"{type(e).__name__}: {e}"
            if after:
                bad.append(f"the next recorded trial: {after}")
            rows.append({"n": n, "at": at.where, "raised": raised, "bad": bad})
    with open(f"{OUT}/raise-{how}-{second}.json", "w") as f:
        json.dump(rows, f, indent=0)
    print(f"\n== raise {how} {second}: {len(rows)} lines, {sum(bool(r['bad']) for r in rows)} with a broken rule")
    for r in rows:
        if r["bad"]:
            print(r["at"], "|", r["raised"], "|", "; ".join(r["bad"]))


@pytest.mark.parametrize("how", ["rec", "auto"])
@pytest.mark.parametrize("second", ["trial", "stream", "script"])
def test_a_stop_at_every_line(monkeypatch, tmp_path, how, second):
    rows, n = [], 0
    while True:
        n += 1
        with monkeypatch.context() as m:
            v = Seen(m, tmp_path / f"s{how}{second}{n}")
            first(v, how)
            ts, said = [], []

            def stop():
                t = threading.Thread(target=lambda: said.append(v.live.command(STOP, 2)))
                t.start()
                ts.append(t)
                t.join(0.05)

            at = At(n, stop)
            raised = None
            try:
                at.run(lambda: SECOND[second](v))
            except Exception as e:  # noqa: BLE001
                raised = f"{type(e).__name__}: {e}"
            if at.where is None:
                break
            for t in ts:
                t.join(5)
            import time

            end = time.monotonic() + 3
            while time.monotonic() < end and not (
                isinstance(v.live.session.host.mode, Hold) and v.live.trials.trial is None and not v.live.stops.pending()
            ):
                time.sleep(0.005)
            bad = rules(v, how, second, None)
            if not isinstance(v.live.session.host.mode, Hold):
                bad.append(f"after the Stop {v.live.session.host.mode.label} drives")
            if v.live.trials.trial is not None:
                bad.append("after the Stop a trial is on")
            twos = [e for e in v.ends if e[0] == "two"]
            if len(twos) not in (0, 1, 2) or len(set(e[1] for e in twos)) != len(twos):
                bad.append(f"two ended {twos}")
            rows.append({"n": n, "at": at.where, "raised": raised, "said": repr(said), "bad": bad, "ends": v.ends})
    with open(f"{OUT}/stop-{how}-{second}.json", "w") as f:
        json.dump(rows, f, indent=0)
    print(f"\n== stop {how} {second}: {len(rows)} lines, {sum(bool(r['bad']) for r in rows)} with a broken rule")
    for r in rows:
        if r["bad"]:
            print(r["at"], "|", r["raised"], "|", "; ".join(r["bad"]))


def test_a_save_that_raises_in_the_handover(monkeypatch, tmp_path):
    """What a verdict that cannot be read (Meter.tested, the finisher's thread start) costs: the tape of its run, the other recording's, the answer."""
    from host.safety import trialmeter

    for how in ("rec", "auto"):
        with monkeypatch.context() as m:
            v = Seen(m, tmp_path / how)
            first(v, how)
            with monkeypatch.context() as mm:
                mm.setattr(trialmeter.Meter, "tested", lambda self, ended: plant())
                raised = None
                try:
                    v.trial("two")
                except Exception as e:  # noqa: BLE001
                    raised = f"{type(e).__name__}: {e}"
            t = v.live.trials.trial
            print(f"\n== verdict raises, {how}: refused: {raised}; ends {v.ends}; now on: {t and t.record}, mode {v.live.session.host.mode}")
