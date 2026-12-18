"""The shadow's engine (host/shadow/engine.py), driven in process: the "real" machine is a second shadow machine (the C firmware; no Live, no
emulator) whose TARGETs and STATUSes are encoded as the raw log's records; the shadow replays them. Pull convergence, an identical
machine's residual, the reply barrier, the sign of the zero."""

import warnings
from dataclasses import replace
from typing import Any, cast

import numpy as np
import pytest

from host.link import wire
from host.base.rate import HOST_HZ
from host.session.runner import Runner
from host.shadow import engine
from host.shadow import machine as shm
from host.shadow.engine import Shadow
from host.base.eventlog import DOWN, UP

SEED = 7


class Script:
    """The real host: crank angles (encoder frame) of plant time."""

    def __init__(self, f):
        self.f, self.rate = f, HOST_HZ

    def tick(self, t, status):
        return self.f(t)


def real_run(seconds, f, cal=None, seed=SEED, extra=()):
    """Records (t, dir, bytes) of a real run: a TARGET each tick, a STATUS after it. The machine is up before the first record: its lazy boot
    is ~6 s of plant time, and a tap after it would stamp every extra at the boot's end. `extra`: (t, dir, msg) at t s after that, stamped at
    that time (#553)."""
    p, m = shm.build(np.random.default_rng(seed), cal=cal)
    m.status()  # (up: the boot runs here, not inside the first tick)
    t0 = p.t
    r = Runner(cast(Any, Script(f)), m, None, link=None)  # a scripted host: rate and tick
    recs, seq = [], 0
    extra = sorted(((t0 + te, d, msg) for te, d, msg in extra), key=lambda e: e[0])

    def tap(p):
        nonlocal seq
        t = p.t
        while extra and extra[0][0] <= t:
            te, d, msg = extra.pop(0)
            recs.append((te, d, wire.encode(msg)))
        recs.append((t, DOWN, wire.encode(wire.Target(t, f(t)))))
        seq = (seq + 1) % 65536
        recs.append((t, UP, wire.encode(wire.StatusMsg(seq, m.status()))))

    r.on_tick.append(tap)
    r.advance(p.t + seconds)
    return recs, m.status().now - p.t, (p, m)  # θ: the G474's clock less the link's


def replay(shadow, recs, theta, every=0.05):
    """Feeds the records in groups of `every` s of link time; -> the newest window after each call."""
    out, i = [], 0
    while i < len(recs):
        t0 = recs[i][0]
        j = i
        while j < len(recs) and recs[j][0] < t0 + every:
            j += 1
        shadow.feed(recs[i:j], theta)
        out.append(dict(shadow.win.last or {}))
        i = j
    return out


def shadow(seed=SEED, cal=None, **o):
    return Shadow(None, cal, {"seed": seed, "nice": 0, **o})


def hold(q):
    return lambda t: np.asarray(q, float)


@pytest.mark.parametrize("start_s", [0.0, 0.8], ids=["moving", "settled"])
def test_pull_converges(start_s):
    q1 = np.radians([5, -4, 3, -2, 6, -5])
    recs, theta, _ = real_run(1.2, hold(q1), seed=SEED)
    sh = shadow(seed=SEED + 1)  # another machine: its own clocks, starting at pose 0
    replay(sh, [r for r in recs if r[0] >= recs[0][0] + start_s], theta)
    assert sh.m.status().state == "on", sh.m.status().fault
    assert sh.anchors.last is not None
    err = shm.encoders(sh.p, sh.m) - q1
    assert np.abs(np.degrees(err)).max() <= 0.05


def test_identical_machine_residual_near_zero():
    """What is left on an identical machine is the readings' timing: no bias, and an rms under the motion's rms speed over half a
    host tick (12-01: 1.04e-4 rad, bias 2e-6, the bound 2.2e-4; the fixed 1e-4 it had failed by 4 %)."""
    amp, hz = np.radians(3), 1.5
    f = lambda t: amp * np.sin(2 * np.pi * hz * max(0.0, t - 0.5)) * np.ones(6)
    recs, theta, _ = real_run(3.0, f)
    wins = [w for w in replay(shadow(mode="free"), recs, theta) if w.get("rms") is not None]
    timing = amp * 2 * np.pi * hz / np.sqrt(2) * 0.5 / HOST_HZ
    assert wins and max(w["rms"] for w in wins[1:] or wins) < timing, (wins[-1], timing)
    assert max(abs(w["bias"]) for w in wins) < 0.1 * timing, wins[-1]


def test_reply_barrier():
    q1 = np.zeros(6)
    refused = [(0.3, DOWN, wire.PowerCmd(901, "release")), (0.31, UP, wire.Reply(901, False, "busy"))]
    recs, theta, _ = real_run(0.6, hold(q1), extra=refused)
    sh = shadow()
    replay(sh, recs, theta)
    assert (
        sh.m.status().state == "on" and sh.skipped == []
    )  # the refused release is not applied (nor a machine refusal)
    taken = [(0.3, DOWN, wire.PowerCmd(902, "release")), (0.31, UP, wire.Reply(902, True, ""))]
    recs, theta, _ = real_run(0.6, hold(q1), extra=taken)
    sh = shadow()
    replay(sh, recs, theta)
    assert sh.m.status().state != "on"  # the accepted one is


def test_a_supply_off_on_the_tape_unpowers_the_replayed_drives():
    """The motor supply's OFF (MPWR, answered by its MPWRST) unpowers the shadow's drives, as it unpowers the real ones: the shadow's
    engine applies it through its machine's motor_power (before, the engine ignored the supply and the drives stayed on)."""
    off = [
        (0.3, DOWN, wire.MpwrCmd(903, wire.MPWR_OFF)),
        (0.31, UP, wire.MpwrState(on=False, ms=0, dwell_ms=0, seq=903)),
    ]
    recs, theta, _ = real_run(0.6, hold(np.zeros(6)), extra=off)
    sh = shadow()
    replay(sh, recs, theta)
    assert sh.skipped == [] and not any(d.enabled for d in sh.p.drives), sh.skipped


def test_a_refused_supply_switch_is_not_applied():
    """A switch the G474 refuses (its REPLY ok=0) leaves the shadow's drives as they were."""
    off = [(0.3, DOWN, wire.MpwrCmd(905, wire.MPWR_OFF)), (0.31, UP, wire.Reply(905, False, "motor power: refused"))]
    recs, theta, _ = real_run(0.6, hold(np.zeros(6)), extra=off)
    sh = shadow()
    replay(sh, recs, theta)
    assert sh.skipped == [] and all(d.enabled for d in sh.p.drives)


def test_sign_of_zero():
    z = np.radians([1.0, -1.5, 2.0, -0.5, 1.2, -2.0])
    f = lambda t: np.radians(2) * np.sin(2 * np.pi * max(0.0, t - 0.5)) * np.ones(6)
    recs, theta, _ = real_run(2.6, f, cal=z)
    right = [w["rms"] for w in replay(shadow(cal=z, mode="free"), recs, theta) if w.get("rms")]
    wrong = [w["rms"] for w in replay(shadow(cal=-z, mode="free"), recs, theta) if w.get("rms")]
    assert right and wrong and min(wrong) > 10 * max(right), (right, wrong)


def test_a_feed_call_reaches_its_newest_record_however_long_it_takes():
    """What the shadow has simulated when the next records come is the log's alone, not the machine's speed (#1066: a 35 ms wall budget
    a call left it wherever that box had got)."""
    recs, theta, _ = real_run(1.2, hold(np.zeros(6)))  # (under CATCH_UP: one call, no skip)
    sh = shadow()
    sh.feed(recs, theta)
    assert sh.t >= sh.latest - engine.LEAD


def test_a_later_calibration_applies_at_its_link_time():
    z = np.radians([1.0, -1.5, 2.0, -0.5, 1.2, -2.0])
    recs, theta, _ = real_run(1.0, hold(np.zeros(6)), cal=z)
    sh = shadow()
    mid = (recs[0][0] + recs[-1][0]) / 2
    sh.switch_cal(mid, z)
    sh.feed([r for r in recs if r[0] < mid - 0.1], theta)
    assert not sh.cal.any()
    sh.feed([r for r in recs if r[0] >= mid - 0.1], theta)
    assert np.array_equal(sh.cal, z) and np.array_equal(sh.m.zero, z)


def test_a_status_with_no_leg_read_is_taken_quietly():
    """All six stamps NaN: no read to wait for, and no all-NaN warning (#1080)."""
    recs, theta, (_, m) = real_run(1.0, hold(np.zeros(6)))
    blind = wire.StatusMsg(1, replace(m.status(), t=np.full(6, np.nan)))
    i = len(recs) // 2
    recs.insert(i, (recs[i][0], UP, wire.encode(blind)))
    with warnings.catch_warnings():
        warnings.simplefilter("error", RuntimeWarning)
        shadow().feed(recs, theta)


def test_single_pass_replay_matches_precomputed_clock():
    from host.shadow import replay as offline

    recs, _, _ = real_run(3.0, hold(np.zeros(6)))
    expected = offline.replay(iter(recs), {}, mode="free", track=offline.theta_track(recs))
    actual = offline.replay(iter(recs), {}, mode="free")
    assert expected["windows"]
    for key in ("windows", "skipped", "masked"):
        assert actual[key] == expected[key]
