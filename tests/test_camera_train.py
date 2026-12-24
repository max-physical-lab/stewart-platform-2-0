"""Where the camera's end (#1970) meets the end of a run that something takes the place of (#1955): the watchdog's gap between deciding and holding
(#1988) with a trial or a stream installed in it, a stream over a trial, a start that fails half way, a session that goes, and all of it at random."""

from __future__ import annotations

import os
import random
import threading
import time
from collections import Counter
from types import SimpleNamespace

import pytest

from host.cal import zerogate
from host.served import realhold, realmodes, realrecord, realsensor
from host.served.realmodes import Plan, Request
from host.session import automodes
from host.session.host import Hold
from tests.test_camera_hold import until
from tests.test_camera_lost import Balancing
from tests.test_camera_replaced import WHY, Hub, hub  # noqa: F401 (the fixture)

LOST, TOOK = f"the camera stopped: {WHY}", "a balance trial took its place"


def _stream():
    return SimpleNamespace(label="stream", outcome=None, frame=None)


def _ends(hub) -> list[tuple[str, str]]:
    return [(run, why) for run, what, why in hub.ends if what == "verdict"]


def _free(hub) -> None:
    assert until(lambda: hub.rs.sensor.wants == 0 and hub.rs.state == "idle"), hub.rs.report()
    assert hub.rs.runs == 0 and hub.live.trials.trial is None and hub.live.trials.camera is None and hub.live.recs.recording is None


def _in_the_gap(hub, install) -> list:
    """`install` runs after the watchdog has decided for the camera and let the lock go, before it holds."""
    real, seen = hub.live.hold, []

    def hold(why=None, **k):
        if why and why.startswith("the camera stopped") and not seen:
            seen.append(why)
            install()
        return real(why, **k)

    hub.live.hold = hold
    return seen


def test_a_trial_installed_between_the_watchdogs_word_and_its_hold_is_on_the_same_broken_camera(hub):  # noqa: F811
    assert hub.sees(hub.balance("one"))
    ready, go, asked = hub.rs.wait_ready, threading.Event(), threading.Event()

    def wait_ready(*a):
        why = ready(*a)
        asked.set()  # (it has its camera and stands before the install's lock)
        assert go.wait(5.0)
        return why

    hub.rs.wait_ready = wait_ready
    said: list = []

    def second():
        try:
            hub.balance("two")
        except (AssertionError, ValueError) as e:
            said.append(e)

    t = threading.Thread(target=second)
    t.start()
    assert asked.wait(5.0)
    seen = _in_the_gap(hub, lambda: (go.set(), t.join(5.0)))
    hub.camd.drop()
    assert until(lambda: len(_ends(hub)) == 2)
    print("the gap, a trial:", _ends(hub), said)
    assert seen == [LOST] and _ends(hub) == [("one", TOOK), ("two", LOST)]
    assert isinstance(hub.live.session.host.mode, Hold)
    hub.rs.wait_ready = ready
    _free(hub)
    assert hub.sees(hub.balance("three")) and hub.camd.opened == 2
    hub.live.hold()
    assert len(_ends(hub)) == 3
    _free(hub)


def test_a_stream_installed_in_that_gap_is_held_and_no_camera_is_left(hub):  # noqa: F811
    assert hub.sees(hub.balance("one"))
    mode = _stream()
    seen = _in_the_gap(hub, lambda: hub.live.drive(1, mode))
    hub.camd.drop()
    assert until(lambda: bool(seen) and isinstance(hub.live.session.host.mode, Hold) and len(_ends(hub)) == 1)
    print("the gap, a stream:", _ends(hub), [m.get("message") for m in hub.said if m.get("type") == "error"])
    assert _ends(hub) == [("one", "a stream took its place")]
    _free(hub)


@pytest.mark.parametrize("broken", [False, True])
def test_a_stream_over_a_trial_lets_its_camera_go(hub, broken):  # noqa: F811
    one = hub.balance("one")
    assert hub.sees(one)
    mode = _stream()
    with hub.live.session.runner.lock:  # (no pass of the tick or the watchdog between)
        if broken:
            hub.camd.drop()
            assert until(lambda: hub.rs.fault is not None)
        hub.live.drive(1, mode)
    assert _ends(hub) == [("one", "a stream took its place")] and hub.live.session.host.mode is mode
    _free(hub)
    time.sleep(0.05)
    assert hub.live.session.host.mode is mode, "the stream is not stopped for a camera it does not use"


@pytest.mark.parametrize("fails", ["attach", "motion_hold"])
def test_a_start_that_fails_half_way_leaves_no_camera_held(hub, monkeypatch, fails):  # noqa: F811
    assert hub.sees(hub.balance("one"))

    real = hub.live.session.machine.motion_hold

    def broke(*a, **k):
        if threading.current_thread() is not threading.main_thread():
            return real()  # (the watchdog reads it too: its own failure is not what is asked here)
        raise RuntimeError("probe: half way")

    with monkeypatch.context() as m:
        m.setattr(*((realrecord.ServedRecording, "attach") if fails == "attach" else (hub.live.session.machine, "motion_hold")), broke)
        with pytest.raises(RuntimeError, match="half way"):
            hub.balance("two")
    own = [] if fails == "attach" else [("two", "its start failed: probe: half way")]
    assert _ends(hub) == [("one", TOOK), *own] and isinstance(hub.live.session.host.mode, Hold)
    _free(hub)
    assert hub.sees(hub.balance("three"))
    hub.live.hold()
    _free(hub)


@pytest.mark.parametrize("broken", [False, True])
def test_a_session_that_goes_lets_its_trials_camera_go(hub, broken):  # noqa: F811
    assert hub.sees(hub.balance("one"))
    with hub.live.session.runner.lock:
        if broken:
            hub.camd.drop()
            assert until(lambda: hub.rs.fault is not None)
        realhold.close(hub.live)
    assert _ends(hub) == [("one", "closed")]
    _free(hub)


def _late_end(hub, before) -> None:
    """`before` runs on the hub's own watchdog thread, after it has taken a run under the lock, before that run's verdict or tape is written."""
    end = hub.end

    def late(*a):
        if threading.current_thread() is hub.thread:
            before()
        end(*a)

    hub.end = late


def test_a_stop_that_finds_the_trial_taken_returns_before_its_verdict_which_still_comes_once(hub):  # noqa: F811
    """What the storm read too early (crl-v-r1): the watchdog has the trial, the hold after it finds none, the verdict is on its way."""
    assert hub.sees(hub.balance("one"))
    taken, go = threading.Event(), threading.Event()
    _late_end(hub, lambda: (taken.set(), go.wait(10.0)))
    hub.camd.drop()
    assert taken.wait(5.0)
    hub.live.hold(stopped=True)
    assert hub.live.trials.trial is None and hub.ends == [], "the red: a run started, none told"
    go.set()
    assert until(lambda: len(hub.ends) == 2)
    time.sleep(0.3)
    assert hub.ends == [("one", "verdict", LOST), ("one", "tape", LOST)]
    _free(hub)


@pytest.mark.parametrize("seed", range(int(os.environ.get("CRL_SEEDS", "4"))))
def test_any_order_of_starts_over_starts_streams_stops_and_breaks_ends_each_trial_once(hub, seed):  # noqa: F811
    r, live, watching = random.Random(seed), hub.live, threading.Event()

    def watch():  # (a second watchdog's worth of passes, on a thread of its own as the hub's is)
        while not watching.is_set():
            realhold.watch(live)

    def breaks():
        rng = random.Random(100 + seed)
        while not watching.is_set():
            time.sleep(rng.uniform(0, 0.15))
            hub.camd.drop()

    if late := float(os.environ.get("CRL_LATE_MS", "0")):
        _late_end(hub, lambda: time.sleep(late / 1e3))
    others = [threading.Thread(target=f, daemon=True) for f in (watch, breaks)]
    for t in others:
        t.start()
    hub.patch.setattr(automodes, "build", lambda ctx, kind, way: Balancing())
    started, refused, k, end = [], Counter(), 0, time.monotonic() + 20.0
    while time.monotonic() < end:
        k += 1
        what = r.random()
        if what < 0.7:
            name = f"t{k}"
            hub.patch.setattr(realmodes, "plan", lambda snap, msg, name=name: Plan(Request("balance", 60.0, 0.25, name, "home"), "S1", 0.25))
            try:
                realmodes.start(live, 1, {"type": "mode", "mode": "balance"})
                started.append(name)
            except ValueError as e:
                refused[str(e).split(": ", 1)[-1]] += 1
        elif what < 0.85:
            zerogate.drive_gate(live)  # (a stream's command asks it first; the install's own look leans on that answer)
            live.drive(1, _stream())
        else:
            live.hold(stopped=True)
        time.sleep(r.uniform(0, 0.02))
    watching.set()
    for t in others:
        t.join(5.0)
    live.hold(stopped=True)
    if os.environ.get("CRL_READ") != "once":  # (the hub's own watchdog may have the last one: its verdict comes after the lock)
        until(lambda: len(hub.ends) >= 2 * len(started))
        time.sleep(0.3)  # (and none comes twice)
    ends = _ends(hub)
    print(f"train seed {seed}: untold {sorted(set(started) - {n for n, _ in ends})}, the last started {started[-1]}")
    print(f"train seed {seed}: {len(started)} started, ended {dict(Counter(w.split(':')[0] for _, w in ends))}, refused {dict(refused)}, opened {hub.camd.opened}")
    assert Counter(n for n, _ in ends) == Counter(started)
    assert Counter(n for n, what, _ in hub.ends if what == "tape") == Counter(started)
    _free(hub)
    hub.rs.unlinger()
    assert until(lambda: hub.camd.opened == hub.camd.left)
    assert hub.sees(hub.balance("last")), "a working camera after it all"
    live.hold()
    assert realsensor.LINGER_S > 0
