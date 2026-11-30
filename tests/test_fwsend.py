"""The G474's F5 delivery (host/fwsend.py, host/fwplay.py; docs/hardware/g474-delivery.md):
the host's trajectory played out at each frame's time, each drive's tick from
its replies, and on the live machine every drive locked to its own tick, its
reference held the pattern's ticks (3: one F5, two gaps; never longer: no frame
late), within the drives' frame budget (C1), with the reply offset mistaken."""

import math

import numpy as np
import pytest

from balance.drive import REPLY_PROC, TICK as DRIVE_TICK
from balance.plant import Plant
from host import fwsend
from host.delivery import RATE, quiet_usb
from host.machine import RPM_MAX as F5_RPM  # (the Python firmware's speed field)
from balance.tickfit import LOST_N
from host.fwplay import HOLD, QUAD, Playout, Tick
from host.host import Follow, Host
from host.machine import READ_HZ, SimMachine, machine_clocks
from host.runner import Runner
from tests.conftest import make_link

pytestmark = pytest.mark.usefixtures("single_rate")  # the Python plant's bits (tests/conftest.py)


def test_the_playout_interpolates_the_hosts_frames_on_its_own_clock():
    play, f = Playout(), lambda h: np.array([0.3 * h * h - 2 * h + 1.0])
    off, lat = 0.123, [0.4e-3, 0.125e-3, 0.9e-3, 0.3e-3, 0.7e-3]  # its clock ahead of the host's; USB latency
    for k in range(5):
        h = k / RATE
        play.put(h + off + lat[k], h, f(h))
    assert play.off == pytest.approx(off + min(lat), abs=1e-6)  # the least latency
    for h in (2.2 / RATE, 3.6 / RATE, 4 / RATE + 2e-3):  # inside, and past the newest on the quadratic
        q, qd = play.at(h + play.off)
        assert q[0] == pytest.approx(f(h)[0], abs=1e-12) and qd[0] == pytest.approx(0.6 * h - 2, abs=1e-9)
    q, qd = play.at(4 / RATE + play.off + QUAD + 1e-3)  # on at its velocity
    q2, _ = play.at(4 / RATE + play.off + HOLD + 1.0)  # then held
    assert qd[0] == pytest.approx(0.6 * (4 / RATE + QUAD) - 2) and q2[0] == pytest.approx(
        f(4 / RATE + QUAD)[0] + (0.6 * (4 / RATE + QUAD) - 2) * (HOLD - QUAD))


def test_a_drives_tick_is_fitted_from_its_replies_and_a_slip_starts_it_again():
    P, phase, tk = DRIVE_TICK * 1.004, 0.37e-3, Tick(DRIVE_TICK)
    rng = np.random.default_rng(3)
    n = np.cumsum(rng.integers(8, 13, 60))  # a read every ~10 ticks
    for m in n:
        tk.sample(phase + m * P + rng.normal(0, 1e-6))
    assert tk.locked and tk.period == pytest.approx(P, rel=1e-6)
    assert abs(tk.time(tk.index(phase + n[-1] * P + 5.5 * P)) - (phase + (n[-1] + 6) * P)) < 3e-6
    for k in range(LOST_N):  # half a tick off, LOST_N in a row: not this clock (one alone is a late reply, left out: test_tickfit)
        tk.sample(phase + (n[-1] + 10.5 + 10 * k) * P)
    assert not tk.locked


def _live(seed: int, delivery: str = "locked", seconds: float = 1.5, then=None, **fw):
    """The booted live machine on a 1 Hz yaw sweep; `then` (t, fn(machine)): done at t. A hold is read
    off the reference's value changing, and a whole-count target (QUANT) stays one count for ticks on the
    sweep's slow stretches: the timing is tested on the trajectory unrounded (the rounding: test_f5quant.py)."""
    fw.setdefault("quant", None)
    rng = np.random.default_rng(seed)
    clocks, tim = machine_clocks(rng)
    p = Plant(None, clocks=clocks, fast=False)
    m = SimMachine(p, speed=F5_RPM, tim=tim, delivery=delivery, **fw)
    host = Host(p.rig, RATE)
    link = make_link(rng, tim, p.t, m.status())
    run = Runner(host, m, link=link)
    host.mode = Follow(lambda t: [0, 0, 0, 0, 0, 10 * (1 - np.cos(2 * np.pi * t))])
    arrived = [[] for _ in range(p.n)]  # each drive's F5 arrivals
    for i, dv in enumerate(p.drives):
        f5 = dv.f5

        def counted(t: float, target: float, speed_rpm: float, acc: int, i: int = i, f5=f5):
            arrived[i].append(t)
            return f5(t, target, speed_rpm, acc)
        dv.f5 = counted
    r, step = [], p.step

    def recorded():
        step()
        r.append([dv.servo.r for dv in p.drives])
    p.step = recorded
    with quiet_usb():
        if then:
            run.advance(then[0])
            then[1](m)
        run.advance(seconds)
    return p, m.fw, np.array(r), arrived


FW = fwsend.F5N / fwsend.PATTERN  # F5 frames a drive tick
LONG = fwsend.PATTERN - fwsend.F5N + 1  # ticks of the hold that spans the gaps (the pattern's others: one tick)
MAXHOLD = (LONG + 0.15) * DRIVE_TICK


@pytest.mark.parametrize("seed", [4, 5])
def test_every_drive_locks_and_its_reference_holds_the_pattern_ticks(seed):
    p, fw, r, arrived = _live(seed)
    assert fw.locked().all() and fw.skips.sum() == 0 and fw.slips.sum() == 0
    dt, k = p.servo_p["dt"], int(0.3 / p.servo_p["dt"])
    for i in range(p.n):
        steps = np.flatnonzero(np.diff(r[k:, i]) != 0)
        holds = np.diff(steps) * dt / DRIVE_TICK
        assert holds.min() > LONG - 0.15 and holds.max() < LONG + 0.15, (i, holds.min(), holds.max())  # ±1 plant step
    rate = np.array([len([t for t in s if t > 0.5]) for s in arrived]) / (p.t - 0.5)  # F5 frames a second
    assert (rate < FW / DRIVE_TICK * 1.01).all() and (rate > FW / DRIVE_TICK * 0.98).all()
    assert fw.read_gaps == round((fwsend.PATTERN - fwsend.F5N) / (READ_HZ * fwsend.PATTERN * DRIVE_TICK))  # 100 Hz reads


@pytest.mark.parametrize("c", [-0.1e-3, 0.1e-3])
def test_a_mistaken_reply_offset_only_delays_every_drive_alike(monkeypatch, c):
    # the G474 believes its drives reply c later than they do (the real offset is calibrated
    # at boot: g474-delivery.md §4): every tick it reckons is off by c, the frames still land
    # in their tick's window (AIM), no hold runs three ticks
    monkeypatch.setattr(fwsend, "REPLY_C", REPLY_PROC + c)  # (the drives' own: REPLY_PROC)
    p, fw, r, _ = _live(4, seconds=1.0)
    assert fw.locked().all() and fw.skips.sum() == 0
    k = int(0.3 / p.servo_p["dt"])
    for i in range(p.n):
        steps = np.flatnonzero(np.diff(r[k:, i]) != 0)
        assert np.diff(steps).max() * p.servo_p["dt"] < MAXHOLD


def test_the_timer_design_holds_three_ticks_now_and_then():
    # the design before (host/fwsend.py "timer"): a host frame overwritten, the next held two
    # timer ticks, beating with the drive's tick
    p, fw, r, _ = _live(4, delivery="timer", seconds=1.0)
    holds = [np.diff(np.flatnonzero(np.diff(r[3000:, i]) != 0)).max() * p.servo_p["dt"] for i in range(p.n)]
    assert max(holds) > 2.5 * DRIVE_TICK and not fw.locked().any() and math.isfinite(fw.tim_next)


def _lose_ticks(m):
    # the firmware forgets a tick only inside its own loop, whose F5 timer tick takes the drive off its slots at once
    for i in (1, 4):
        m.fw.ticks[i].reset()
    m.fw._lock(m.plant.t)


def test_a_drive_that_lost_its_tick_while_streaming_finds_it_again_in_its_mates_gaps():
    # its reads go in a bus mate's gaps (the mate's own ticks free); its own timer F5s wait for the
    # reply: locked again within ~0.1 s, and every mate's frame on time meanwhile
    p, fw, r, _ = _live(4, seconds=0.75, then=(0.5, _lose_ticks))
    assert fw.locked().all() and fw.skips.sum() == 0
    k = int(0.65 / p.servo_p["dt"])
    for i in range(p.n):
        steps = np.flatnonzero(np.diff(r[k:, i]) != 0)
        assert np.diff(steps).max() * p.servo_p["dt"] < MAXHOLD


def test_after_an_e_stop_no_slot_f5_follows_its_f7():
    p, fw, _, arrived = _live(4, seconds=0.6, then=(0.5, lambda m: m.power("stop")))
    assert fw.braked and not fw.locked().any()
    late = [max(s) - 0.5 for s in arrived]  # the frames on the wire at the stop (two a bus, FIFO before the F7) at most
    assert max(late) < 2 * fwsend.F5_TX + 2 * p.servo_p["dt"], late


def test_a_skipped_frame_before_its_gap_lets_the_partners_held_timer_f5s_go():
    p, fw, _, _ = _live(4, seconds=0.4)
    assert fw.bus is not None
    i, j = fw.bus[0].legs[:2]
    fw.slot_t[j], fw.acq_hold[j], fw.slot_k[i] = math.inf, True, fw.f5n - 1  # j waits for a read in i's gap
    fw._slot(i, skip=True)  # the bus too busy for i's last F5: no quiet gap after it
    assert not fw.acq_hold[j] and fw._acquiring(fw.bus[0]) < math.inf


@pytest.mark.parametrize("pattern, f5n", [(1, None), (3, 3), (3, 0)])
def test_the_pattern_needs_an_f5_and_a_gap(pattern, f5n):
    clocks, tim = machine_clocks(np.random.default_rng(1))
    with pytest.raises(ValueError, match="f5n"):
        SimMachine(Plant(None, clocks=clocks), tim=tim, pattern=pattern, f5n=f5n)


@pytest.mark.parametrize("seed", [4, 5])
def test_with_a_read_every_gap_the_drives_of_a_bus_keep_their_ticks(seed):
    # pattern 10, a read every gap: the first to its gap took every one and its partner's tick
    # went stale (_yields: the one waiting longer goes first)
    p, fw, r, _ = _live(seed, seconds=1.5, pattern=10)
    assert fw.read_gaps == 1 and fw.locked().all() and fw.skips.sum() == 0
    k = int(0.5 / p.servo_p["dt"])
    for i in range(p.n):
        steps = np.flatnonzero(np.diff(r[k:, i]) != 0)
        assert np.diff(steps).max() * p.servo_p["dt"] < MAXHOLD
