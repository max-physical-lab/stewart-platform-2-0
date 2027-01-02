"""host/session/switch.py and host/session/host.py: while the drives are on, the angles the host sends are continuous across its own
source switches (the mode's pose, the cranks held while lost, the reads of a found pose). 2026-12-05 (#384): a found pose whose reads sat
0.0625° under the last command was one tick's step, 40,000 deg/s² on the guard; 2026-12-04 (#361): an Enable with the pose still lost sent
the cranks held before the stop, 4° from where the drives read, and the jump guard stopped the host. A switch that is not a residual (more
than SWITCH_MAX) still reaches the guards."""

import json
from pathlib import Path

import numpy as np
import pytest

from hwc.motor.rate import HOST_HZ
from hwc.motor.linkvocab import Status
from host.rules.level import RAMP_ACC
from host.served.realsession import ON_SETTLE_S
from host.session.host import Host
from host.session.switch import SWITCH_MAX, SourceSwitch
from host.safety.accel import A_LIM

RESIDUAL = np.radians(0.0625)  # the drives read this far under the command on leg 4 (#384's measured residual)


def test_the_switch_takes_its_offset_out_at_the_trim_ramp_rate():
    """SourceSwitch: a residual switch becomes an offset the ramp takes out at RAMP_ACC, so the sent angles never step more than that, nor when the
    source changes again at any tick of that ramp (#2010)."""
    a, b, c = np.zeros((3, 6))
    b[4], c[4] = RESIDUAL, RESIDUAL / 3
    for again in (*range(2, 60), 300):
        sw = SourceSwitch(HOST_HZ)
        sw(a, ("mode", True), True, 0.0)
        out = [
            sw(*((b, ("truth", True)) if k < again else (c, ("mode", False))), True, k / HOST_HZ) for k in range(1, 200)
        ]
        assert np.abs(out[0] - a).max() < np.abs(b - a).max()  # not a step to the reads
        assert np.allclose(out[-1], c if again < 200 else b)  # and it arrives
        seq = np.vstack([a, a, *out])
        acc = np.abs(np.diff(seq, n=2, axis=0)) * HOST_HZ**2
        assert np.degrees(acc).max() <= np.degrees(RAMP_ACC) * (1 + 1e-6), f"the source changed again at tick {again}"
    assert SWITCH_MAX > RESIDUAL


def test_a_tick_takes_the_offset_out_by_the_time_that_passed():
    """SourceSwitch: a tick 20 ms after the last one takes out what the ramp does in 20 ms."""
    sw = SourceSwitch(HOST_HZ)
    sw(np.zeros(6), ("mode", True), True, 0.0)
    sent = sw(np.full(6, RESIDUAL), ("truth", True), True, 0.02)
    assert np.allclose(sent, RAMP_ACC * 0.02**2)


def test_the_switch_takes_out_a_held_residual_passes_a_larger_one_on_and_keeps_each():
    """SourceSwitch alone: a difference within SWITCH_MAX is an offset the ramp takes to 0 (each tick's step under the trim's cap); one
    above it is sent as it is (the guards decide); both are counted and kept (`seen`: the runner's `source_switch` row); power off clears."""
    sw = SourceSwitch(HOST_HZ)
    dt = 1 / HOST_HZ
    q0 = np.zeros(6)
    sw(q0, ("mode", True), True, 0.0)
    small = q0 - 0.9 * SWITCH_MAX
    sent = [sw(small, ("truth", True), True, dt)]
    assert np.allclose(sent[0], q0, atol=1e-5) and sw.switches == 1 and sw.seen is not None and sw.seen["taken"] is True
    for k in range(2, 4000):
        sent.append(sw(small, ("truth", True), True, k * dt))
    assert np.allclose(sent[-1], small, atol=1e-9)  # (taken out)
    acc = np.abs(np.diff(np.asarray(sent), 2, axis=0)).max() / dt**2
    assert acc <= RAMP_ACC * 1.01
    big = small - 2 * SWITCH_MAX
    assert np.allclose(sw(big, ("mode", True), True, 4000 * dt), big)  # (passed on: the guards decide)
    assert sw.switches == 2 and sw.seen["taken"] is False
    assert np.allclose(sw(small, ("truth", True), False, 4001 * dt), small)  # (power off: nothing is continued)
    # but what was sent is kept: the board has taken it (#1377)
    assert sw.off is None and sw.last is not None and np.allclose(sw.last, small)


STEP = np.radians(
    0.0075
)  # #1377 (max-physical-lab/stewart-platform-2-0#1489 diagnosis): the held pose's IK sat this far under the reads on leg 0
CREEP = np.radians(0.0007)  # and the reads crept this much per tick before ON (measured, job 33539 i=11)


def test_the_targets_are_continuous_from_the_enable_into_the_hold(rig_json):
    """#1377: the board turns on before the host hears it, so it admits the targets the host sends while it still follows the reads.
    When the host hears ON, it goes from following the reads to holding the measured pose, whose IK need not equal the reads (measured:
    0.0075° on leg 0, read on the board as 5856 deg/s², a fault). The switch from the reads to the hold is a source switch like any
    other: the board must see no step from the last targets it took. Every second divided difference of the sent cranks, from two ticks
    before the host's ON (already admitted by the board) on, stays under the cap."""
    host = Host(rig_json)
    q0 = host.ik.solve(np.zeros(6), np.zeros(6))
    orig = host.finder.solve

    def solve(
        q, t
    ):  # the held pose's IK is STEP under the reads on leg 0 (what the measured step was, whatever its source)
        return orig(np.asarray(q, float) - STEP * np.eye(6)[0], t)

    host.finder.solve = solve
    on_at, n = 100, 200
    sent = []
    read = q0.copy()
    for k in range(n):
        t = k / HOST_HZ
        state = "on" if k >= on_at else "enabling"
        if (
            k <= on_at
        ):  # the plate creeps while the host follows it (the STATUS that says ON carries a read from before the drives held)
            read = read + CREEP * np.eye(6)[0]
        elif sent:
            read = sent[-1].copy()  # driven: the drives track the command
        sent.append(np.array(host.tick(t, Status(t=np.full(6, t), q=read.copy(), state=state)), float))
    S = np.array(sent)
    d2 = np.degrees(np.abs(S[on_at - 2 :][2:] - 2 * S[on_at - 2 :][1:-1] + S[on_at - 2 :][:-2])) * HOST_HZ**2
    assert d2.max() <= A_LIM, f"a step at ON: {d2.max():.0f} deg/s² (tick {int(d2.max(axis=1).argmax()) + on_at})"
    assert np.abs(S[-1] - S[-2]).max() < np.radians(1e-6)  # and it comes to rest at the hold


# #1377 measured (job 33590 i=7, 20 busy processes: the board faulted at 5278 deg/s² on leg 0). Leg 0's sent angles, deg, at the
# send tags (µs from the board's ON row): the host carries the last read at its rate (Reading.at); the read before ON says the leg
# moves +0.563 deg/s, the next read, the first STATUS that says ON, finds it still. The transition tick sends that read as it is.
TRACE_US = (
    -11906,
    -10946,
    -9434,
    -8267,
    -7094,
    -5443,
    -4605,
    -3441,
    -1922,
    -541,
    591,
    1946,
    2769,
    4368,
    5473,
    6908,
    8040,
)
READ_A = (-9434, -5.78900)  # (µs, deg): the read the sends from -9434 carry: they creep +0.563 deg/s to -541's -5.78399
QD_A = 0.5634  # deg/s: that creep, (-5.78399 - -5.78900) / 8.893 ms
READ_B = (
    591,
    -5.79142,
)  # the first read that says ON: the leg did not move on (the sends after it are flat at -5.79142)
BOARD_FROM_US = -541  # the board's first admitted target: its 3rd (1946) is the one it read 5278 deg/s² at


def test_the_targets_are_continuous_when_the_first_read_on_finds_the_carried_read_overshot(rig_json):
    """#1377 as measured: the host carries the last read at its rate, the board turns on, and the first STATUS that says ON brings a read
    that is 0.0074° short of where the host had carried it (the leg did not keep moving). Sent as it is, that is a step the board, which
    already admits the host's targets, reads at 5278 deg/s² (a fault). The targets the board admits stay under its cap."""
    host = Host(rig_json)
    q0 = host.ik.solve(np.zeros(6), np.zeros(6))

    def read_at(deg: float) -> np.ndarray:
        q = q0.copy()
        q[0] += np.radians(deg - READ_A[1])
        return q

    prev = (READ_A[0] - 20000, read_at(READ_A[1] - QD_A * 0.020))  # the read before A: what gives A its rate
    sent, tags = [], []
    for us in TRACE_US:
        t = 10.0 + us * 1e-6
        r_us, r_q = (
            (READ_B[0], read_at(READ_B[1]))
            if us >= READ_B[0]
            else ((READ_A[0], read_at(READ_A[1])) if us >= READ_A[0] else prev)
        )
        state = "on" if us >= READ_B[0] else "enabling"
        st = Status(t=np.full(6, 10.0 + r_us * 1e-6), q=r_q, state=state)
        sent.append(np.array(host.tick(t, st), float))
        tags.append(t)
    S, T = np.array(sent), np.array(tags)
    # The sends while enabling are one constant since #1500 (the host no longer carries the reads while the drives energize): the
    # creep the board read is gone, and the first read on (READ_B, 0.0024° from READ_A) is the step the switch must carry into ON.
    enabling = S[T < 10.0 + READ_B[0] * 1e-6]
    assert len(enabling) > 3 and np.abs(enabling - enabling[0]).max() == 0.0
    k = int(np.searchsorted(T, 10.0 + BOARD_FROM_US * 1e-6))
    v = np.diff(S[k:], axis=0) / np.diff(T[k:])[:, None]
    read = np.degrees(np.abs(np.diff(v, axis=0)) / ((np.diff(T[k:])[1:] + np.diff(T[k:])[:-1]) / 2)[:, None])
    assert read.max() <= A_LIM, (
        f"the board reads {read.max():.0f} deg/s² at tag {TRACE_US[k + 2 + int(read.max(axis=1).argmax())]} µs"
    )


# #1500 measured (job 33765, run 19: main 38fdd4517, 20 busy processes): every host tick from 280 ms before Enable to the board's fault,
# its STATUS as the host heard it. The drives' reads zig-zag as they energize, and the host carried each one at its rate.
ENABLE_TRACE = Path(__file__).parent / "fixtures" / "enable_zigzag_33765.json"


def _replay_enable(host: Host, ticks: list[dict], k: int, asked_after: int | None = None) -> tuple[float, int, float]:
    """The trace's ticks into `host` (the host's own Enable request made after tick `asked_after`, as Session.send_power makes it), and
    the most the board reads on their tags from two ticks before tick k, the first the measured board was not off: -> (deg/s², the leg,
    ms after tick k)."""
    sent, tags = [], []
    for i, x in enumerate(ticks):
        st = Status(t=np.array(x["st"]), q=np.array(x["q"]), state=x["state"])
        sent.append(np.array(host.tick(x["t"], st), float))
        tags.append(x["t"])
        if i == asked_after:
            host.enable_until = x["t"] + ON_SETTLE_S
    S, T = np.array(sent), np.array(tags)
    assert ticks[-1]["state"] == "on" and k > 2  # (the trace spans the Enable and the ON)
    v = np.diff(S[k - 2 :], axis=0) / np.diff(T[k - 2 :])[:, None]
    gaps = np.diff(T[k - 2 :])
    read = np.degrees(np.abs(np.diff(v, axis=0)) / ((gaps[1:] + gaps[:-1]) / 2)[:, None])
    i, leg = np.unravel_index(int(read.argmax()), read.shape)
    return float(read.max()), int(leg), (T[k + i] - T[k]) * 1e3


def test_the_targets_hold_still_while_the_drives_energize(rig_json):
    """#1500 as measured: while the machine is enabling, its drives' reads turn every ~10 ms as they settle (+0.041 deg, then -0.012,
    +0.005, ...), and the host carried each at its rate, so its targets zig-zagged (32000 deg/s² on the tags). The board reads the targets
    it admits from its own ON, before the host hears it: it faulted at 25402 deg/s² on leg 4 at the host's ON tick. Replayed, every
    target from the Enable on stays under the board's cap, on the tags as they were sent."""
    trace = json.loads(ENABLE_TRACE.read_text())
    k = next(i for i, x in enumerate(trace["ticks"]) if x["state"] != "off")
    read, leg, ms = _replay_enable(Host(rig_json), trace["ticks"], k)
    assert read <= A_LIM, (
        f"the board reads {read:.0f} deg/s² on leg {leg} at {ms:.1f} ms after the Enable (it faulted at {trace['fault']['deg_s2']})"
    )


def test_the_targets_hold_still_from_the_hosts_own_enable_when_it_never_hears_enabling(rig_json):
    """#1500, the path the machine's word misses: the host's newest STATUS still says off while the board is enabling and on (its reader
    behind under load: RtMachine.status is the newest frame parsed), and the next one it reads says on. The same measured ticks, each
    one through the enabling window holding the last frame that said off: the jump from it to the first read on, sent as it is, reads
    42000 deg/s² on the board already admitting. Held from the host's own Enable request (the tick after its write, Session.send_power:
    here after the last tick before the board said enabling, the latest the write can have been) and carried into on by the switch, the
    targets stay under the cap."""
    ticks = json.loads(ENABLE_TRACE.read_text())["ticks"]
    k = next(i for i, x in enumerate(ticks) if x["state"] != "off")
    off = ticks[k - 1]
    behind = [{**x, "st": off["st"], "q": off["q"], "state": "off"} if x["state"] == "enabling" else x for x in ticks]
    assert not any(x["state"] == "enabling" for x in behind)  # (the host never hears enabling: off, then on)
    read, leg, ms = _replay_enable(Host(rig_json), behind, k, asked_after=k - 1)
    assert read <= A_LIM, f"the board reads {read:.0f} deg/s² on leg {leg} at {ms:.1f} ms after the Enable"


def _enable_reads(host: Host):
    """Status at t whose leg 0 reads `deg` from home, in `state` (read stamped at t: the host's clock fit is the identity here)."""
    q0 = host.ik.solve(np.zeros(6), np.zeros(6))

    def st(t: float, deg: float, state: str) -> Status:
        q = q0.copy()
        q[0] += np.radians(deg)
        return Status(t=np.full(6, t), q=q, state=state)

    return q0, st


def test_the_hosts_own_enable_request_ends_when_the_machine_is_heard_on(rig_json):
    """#1500: the request stands only until the machine's word takes over. Heard on, then a fault before its deadline: the host's truth
    is the fault's read (fault-holds-power is the measured pose, #1124), not the constant held while the drives energized."""
    host = Host(rig_json)
    q0, st = _enable_reads(host)
    host.tick(10.0, st(10.0, 0.0, "off"))
    host.enable_until = 10.0 + ON_SETTLE_S
    for t in (10.01, 10.02, 10.03):
        host.tick(t, st(t, 0.0, "off"))
    assert host.energizing
    host.tick(10.04, st(10.04, 0.0, "on"))
    assert not host.energizing and host.enable_until is None
    for t in (10.05, 10.06, 10.07, 10.08):
        host.tick(t, st(t, 0.0, "on"))
    sent = host.tick(10.09, st(10.09, 0.3, "fault"))  # (well before the deadline; the leg moved 0.3 deg)
    assert not host.energizing and not host.admitting
    assert np.degrees(host.q[0] - q0[0]) == pytest.approx(0.3, abs=1e-9)
    assert np.degrees(sent[0] - q0[0]) == pytest.approx(0.3, abs=1e-9)


def test_the_hosts_own_enable_request_lapses_at_its_deadline_and_a_new_one_holds_the_fresh_read(rig_json):
    """#1500: an Enable the machine never takes (still off past ON_SETTLE_S) is no request: the host's truth follows the reads again.
    A later request holds the read at its own first tick, not the first request's constant."""
    host = Host(rig_json)
    q0, st = _enable_reads(host)
    host.tick(10.0, st(10.0, 0.0, "off"))
    host.enable_until = 10.0 + ON_SETTLE_S
    t, deg = 10.0, 0.0
    while t < 10.0 + ON_SETTLE_S + 0.2:  # the plate moved by hand while off: 0.2 deg/s
        t, deg = t + 0.05, deg + 0.01
        host.tick(t, st(t, deg, "off"))
        assert host.energizing == (t <= 10.0 + ON_SETTLE_S)
        held = 0.01 if host.energizing else deg  # (held: the read at the request's first tick)
        assert np.degrees(host.q[0] - q0[0]) == pytest.approx(held, abs=1e-6), f"t={t:.2f}"
    host.enable_until = t + ON_SETTLE_S
    first = deg
    for _ in range(3):
        t, deg = t + 0.05, deg + 0.01
        host.tick(t, st(t, deg, "off"))
        assert host.energizing
        assert np.degrees(host.q[0] - q0[0]) == pytest.approx(
            first + 0.01, abs=1e-6
        )  # the read at the request's first tick
