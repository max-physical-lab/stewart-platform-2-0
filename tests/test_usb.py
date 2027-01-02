"""The PC ↔ G474 USB link and the PC's tick (hwc/motor/usb.py), alone and in the
live session's runner (host/session/runner.py): seeded, in order, late and lost now
and then, nothing changed for runs without it."""

import numpy as np
import pytest

from plant.plant import Plant
from host.session.host import Host
from host.emu.cmachine import CMachine
from hwc.motor.emu.clocks import machine_clocks
from host.session.runner import Runner
from hwc.motor.usb import DROP, LATE, LATENCY, TICK_JITTER, TICK_LATE, Draws, Link, Pipe


def _pipe(seed=1, n=200_000, dt=1 / 800):
    pipe, sent, got = Pipe(Draws(np.random.default_rng(seed))), [], []
    for k in range(n):
        pipe.put(k * dt, k)
        sent.append(k * dt)
        got += [(k * dt, x) for x in pipe.take(k * dt)]
    got += [(np.inf, x) for x in pipe.take(np.inf)]
    return pipe, np.array(sent), got


def test_a_pipe_keeps_order_and_is_late_or_loses_a_frame_now_and_then():
    pipe, sent, got = _pipe()
    ids = [x for _, x in got]
    assert ids == sorted(ids) and pipe.sent == len(sent)  # in order
    assert pipe.lost == len(sent) - len(ids) and pipe.lost / pipe.sent == pytest.approx(DROP, rel=0.5)
    assert pipe.late / pipe.sent == pytest.approx(LATE[0], rel=0.25)
    seen = np.array([t for t, _ in got if np.isfinite(t)]) - sent[[x for t, x in got if np.isfinite(t)]]
    assert seen.min() >= LATENCY[0] - 1 / 800 and np.median(seen) < LATENCY[0] + LATENCY[1] + 1 / 800
    again = _pipe()[2]
    assert again == got  # seeded


def test_the_pcs_tick_jitters_about_its_schedule_and_now_and_then_runs_late():
    link = Link(np.random.default_rng(2), (1 / 800, 0.0), None)
    sched = np.arange(1, 100_001) / 800
    t, last = np.empty(len(sched)), 0.0
    for k, s in enumerate(sched):
        t[k] = last = link.tick(s, last)
    off = t - sched
    late = off > 5 * TICK_JITTER
    assert late.mean() == pytest.approx(TICK_LATE[0], rel=0.3)
    assert off[~late].std() == pytest.approx(TICK_JITTER, rel=0.05) and np.all(np.diff(t) > 0)


def test_the_runner_over_the_link_delays_both_ways_and_without_it_is_as_before():
    out = {}
    for linked in (False, True):
        clocks, tim = machine_clocks(np.random.default_rng(5), 6)
        p = Plant(None, clocks=clocks)
        m = CMachine(plant=p, tim=tim, seed=5).boot()
        link = Link(np.random.default_rng(6), (tim[0], p.t + tim[1]), m.status()) if linked else None
        run, got, made, ages = Runner(Host(p.rig, 800.0), m, link=link), [], {}, []
        m.calibrate_host(run.host)
        tick, send = run.host.tick, m.send

        def ticked(
            t, status, tick=tick, made=made, ages=ages, run=run
        ):  # each frame the host makes, by when it made it; how old its reads were
            q = tick(t, status).copy()
            made[id(q)] = (t, q)
            assert run.host.enc is not None
            ages.append(t - run.host.enc.t)
            return q

        run.host.tick = ticked

        def sent(q, t=None, got=got, p=p, made=made, send=send):
            got.append(p.t - made[id(q)][0])
            send(q, t)

        m.send = sent
        run.advance(p.t + 1.0)
        lag = np.array(got)
        assert run.host.enc is not None
        out[linked] = lag, run.host.enc.t, np.array(ages)
    assert np.all(out[False][0] == 0)  # without a link: the host's frame on its own step
    lag = out[True][0]
    assert lag.min() >= LATENCY[0] - 1e-9 and np.percentile(lag, 50) < LATENCY[0] + LATENCY[1]
    assert len(lag) == pytest.approx(800, abs=5)  # every tick, whatever its jitter
    assert link is not None and link.up.sent == pytest.approx(800, abs=2)  # the G474 reports every timer tick
    # how old the host's reads are, every tick past the first 40 (the boot's: a leg still arming has read nothing since its enable,
    # up to 147 ms, measured 12-01): a 0x31 gap (10 ms slots, 4 of 6 a 0x31, a queue-jumping read one more: ≤ 30 ms), then the G474's
    # report (≤ 1 tick) and the pipe
    age, base = (a[40:][np.all(np.isfinite(a[40:]), axis=1)] for a in (out[True][2], out[False][2]))
    assert len(age) > 400 and age.max() < 0.030 + 1 / 800 + LATENCY[0] + LATENCY[1] + LATE[2]
    assert (
        np.median(age) > np.median(base) + LATENCY[0] + 1 / 1600
    )  # the pipe's least + half a tick's wait for the report
