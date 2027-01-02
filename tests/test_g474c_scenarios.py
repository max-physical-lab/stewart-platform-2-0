"""The C firmware core, whole (hwc/motor/emu/world.py World: the core over six SERVO42D models on the buses, a crude shaft under each
drive), through its scenarios: the cold boot, enable, the locked F5 stream, release, E-stop and resume, a blocked drive's
follow fault and its Enable recovery, a silent host, a mute drive, a drive that restarts or loses its enable, commands out of turn. Each says what the firmware does (the
states it passes, its faults and refusals in its own words) and is pinned bit for bit: every frame put on a bus, every command a
drive was sent and the firmware's state every `every` steps, hashed, against this platform's golden (tests/goldens.py).
The stopped-disable scenario is pinned like the ON one: while held, the timer reads rotate through the flags
(fw_reads.c), so a held drive that loses its enable faults within the read schedule.

The goldens pin the C core over the drives' settings page (hwc/motor/emu/world.py: the full provisioning boot
runs, as on the bench). A change of what the firmware sends re-records them (--force-regen, reviewed)."""

from __future__ import annotations

import hashlib
import json
from typing import Any

import numpy as np
import pytest

from host.emu.corebuild import BUILD, build_of
from hwc.motor.emu import lib as c
from hwc.motor.emu.plants import CrudePlant
from hwc.motor.emu.world import FACTORY, World
from tests.conftest import cold_clocks
from tests.g474c.appworld import q32, us
from tests.g474c.world import cal_and_start

pytestmark = pytest.mark.usefixtures("single_rate")


def canon(x):
    """JSON-able, every float as its shortest exact repr (json writes them so), NaN as NaN."""
    if isinstance(x, np.ndarray):
        return canon(x.tolist())
    if isinstance(x, (list, tuple)):
        return [canon(v) for v in x]
    if isinstance(x, dict):
        return {k: canon(v) for k, v in sorted(x.items())}
    if isinstance(x, (np.floating, np.integer, np.bool_)):
        return x.item()
    if isinstance(x, bytes):
        return x.hex()
    return x


def _event(w, p, kind, arg, answers):
    """One event of `run` that acts on the machine or its drives."""
    if kind == "power":
        answers.append(w.power(arg[0]))
    elif kind == "supply":
        w.motor(bool(arg[0]))
    elif kind == "cycle":
        w.motor(True, legs=[arg[0]])
    elif kind == "reboot":
        answers.append("" if w.fw.reboot(p.t, arg[0]) else w.fw.err)
        w.emit()
    elif kind == "look":  # where the axes stand now
        answers.append(np.array(p.outputs()))
    elif kind == "trip":
        w.fault(arg[0], "trip")
    elif kind in ("disable", "held_disable"):
        p.drives[arg[0]].enabled = False
    elif kind == "restart":
        p.drives[arg[0]].zero_at = p.drives[arg[0]].theta
    elif kind in ("mute", "unmute"):
        p.drives[arg[0]].mute = kind == "mute"
    elif kind == "block":  # the shaft jammed where it is, or free again
        p.lo[arg[0]], p.hi[arg[0]] = (p.theta[arg[0]],) * 2 if arg[1] else (-np.inf, np.inf)


def run(events, seconds, seed=3, every=25, pattern=None, wire=False, c_world=None, machine="stewart"):
    """events: (t, kind, arg…): power, stream (1/0), amp, silent (1/0: the host stops sending), block (leg, 1/0), mute / unmute (leg),
    trip (leg: its stall guard fires), supply (1/0:
    the drives' supply switched), cycle (leg: that drive's supply off and on), reboot (leg), disable (leg: its enable lost behind the firmware's back), held_disable (the same while the core holds it), restart (leg: its
    supply cut, its 0x31 at 0 where its shaft stands), look (the crank angles, into the answers). `c_world`: another World over the same (tests/test_g474c_app.py: the whole app
    over bytes, `wire` quantizing the host's frames as the USB frame does). -> (world, answers to the power commands, states and faults
    seen, digest)."""
    rng = np.random.default_rng(seed)
    clocks = cold_clocks(seed)
    abs0, cal, theta0 = cal_and_start(clocks, rng, machine)
    w = (
        c_world(abs0, cal, theta0, clocks)
        if c_world
        else World(
            abs0,
            cal,
            theta0,
            clocks,
            fw=c.FwC(build_of(machine), 0.0)
            if pattern is None
            else c.FwC(BUILD, 0.0, pattern=pattern[0], f5n=pattern[1]),
        )
    )
    p: Any = w.p  # (a CrudePlant: its drives, and lo / hi, its stops)
    dt, amp = w.p.dt, 0.05
    events, stream, silent, k, frames = sorted(events, key=lambda e: e[0]), False, False, 0, []
    q0, answers, seen, snaps = None, [], set(), []
    for s in range(int(seconds / dt)):
        t = s * dt
        while events and events[0][0] <= t:
            _, kind, *arg = events.pop(0)
            arg: list[Any]
            if kind == "stream":
                stream, q0, k = bool(arg[0]), w.snap()["q"].copy(), 0
            elif kind == "amp":
                amp = arg[0]
            elif kind == "silent":
                silent = bool(arg[0])
            else:
                _event(w, p, kind, arg, answers)
        if stream and not silent:
            while q0 is not None and k * 1.25e-3 + 0.5e-3 <= t:  # a frame every 1.25 ms, 0.125-1.125 ms in flight
                tag = k * 1.25e-3
                frames.append((tag + 0.125e-3 + 1.0e-3 * ((k * 7919) % 100) / 100, tag))
                k += 1
            frames.sort()
            while frames and frames[0][0] <= t:
                _, tag = frames.pop(0)
                q = q0 + amp * (1 - np.cos(2 * np.pi * 2.0 * tag)) * np.array([1, -1, 1, -1, 0.5, -0.5])[: w.m.n]
                if wire:  # the USB frame carries float32 angles and a whole-microsecond tag
                    q, tag = q32(q), us(tag)
                w.asked = q
                w.usb(q, tag)
        w.step()
        if s % 5 == 0:
            st = w.snap()
            seen.add(st["state"])
            seen.add(st["fault"])
        if s % every == 0:
            snaps.append(w.snap())
    h = hashlib.sha256(json.dumps(canon([w.wlog, w.log, snaps, answers])).encode())
    return w, answers, seen, h.hexdigest()


def test_cold_boot_and_enable_and_the_locked_stream(golden):
    w, _, seen, digest = run(
        [(0.2, "power", "enable"), (0.45, "stream", 1), (2.0, "stream", 0), (2.05, "power", "release")], 2.5
    )
    assert {"booting", "off", "enabling", "on"} <= seen and w.snap()["state"] == "off"
    f5 = [e for e in w.log if e[2] == "f5"]
    assert len(f5) > 3000 and all(w.snap()["locked"]) and len(set(e[3] for e in f5)) > 100
    golden("boot_stream", digest)


@pytest.mark.parametrize("seed", [5, 9])
def test_estop_resume_and_release(seed, golden):
    _, answers, seen, digest = run(
        [
            (0.2, "power", "enable"),
            (0.45, "stream", 1),
            (1.0, "power", "stop"),
            (1.3, "power", "enable"),
            (1.6, "power", "stop"),
            (1.8, "power", "release"),
        ],
        2.4,
        seed=seed,
    )
    assert {"on", "stopped", "off"} <= seen and answers == [""] * 5
    golden(f"estop_{seed}", digest)


def test_a_blocked_drive_follow_faults_and_enable_recovers_it(golden):
    """A jammed shaft: the drive takes its F5s but its reads do not move, so the follow check faults it (#341) before
    the drive's own stall guard trips; freeing the shaft, Enable re-enables only that leg (the stall trip itself:
    firmware/g474/test/ut_held.c)."""
    _, answers, seen, digest = run(
        [
            (0.2, "power", "enable"),
            (0.44, "amp", 0.3),
            (0.45, "stream", 1),
            (0.9, "block", 0, 1),
            (1.8, "stream", 0),
            (1.9, "block", 0, 0),
            (2.0, "power", "enable"),
            (4.0, "power", "release"),
        ],
        4.4,
    )
    assert {"fault", "on"} <= seen and any("drive does not follow F5" in f for f in seen) and answers == ["", "", ""]
    golden("follow_recovery", digest)


def test_a_silent_host_is_a_hold_for_ever_never_a_release():
    """#945, #953: no golden (it is a claim about states, not a trajectory that must stay the same bits): the machine stays on and holds, nothing faults, and
    nothing lets the drives go however long the host is silent."""
    cw, _, seen, _ = run([(0.2, "power", "enable"), (0.45, "stream", 1), (1.0, "silent", 1)], 7.4)
    assert "fault" not in seen and not any("host silent" in f for f in seen)
    assert cw.snap()["state"] == "on"


MUTE_RELEASE = [(0.2, "power", "enable"), (0.45, "stream", 1), (0.8, "mute", 3), (1.6, "power", "release")]


def assert_mute_release(answers, seen) -> None:
    assert any("no reply" in f for f in seen)
    assert answers[-1] == "", answers


def test_a_mute_drive_faults_and_one_release_lets_its_leg_go(golden):
    """At a no-reply fault the core takes the silent leg's angle away (fw_q_forget: a drive that was silent may have restarted, its
    0x31 at 0 again). The first Release is taken all the same (#678, user 2026-12-12: any pose)."""
    _, answers, seen, digest = run(MUTE_RELEASE, 2.0)
    assert_mute_release(answers, seen)
    golden("mute_release", digest)


def test_a_short_blip_that_restarts_a_drive_while_off_is_a_fault(golden):
    """After the platform moved and was released, a drive's supply is cut for 0.25 s and it comes back with its 0x31 at 0: the core
    sees the jump of q on the first reply after the give-ups (fw_turn.c) and faults, forgetting that leg's angle (SD9)."""
    w, _, _, digest = run(
        [
            (0.2, "power", "enable"),
            (0.45, "stream", 1),
            (1.2, "stream", 0),
            (1.3, "power", "release"),
            (2.5, "mute", 2),
            (2.55, "restart", 2),
            (2.75, "unmute", 2),
        ],
        3.2,
    )
    assert w.snap()["state"] == "fault" and "leg 2: its drive restarted" in w.snap()["fault"]
    golden("restart_blip", digest)


def test_commands_out_of_turn_are_refused(golden):
    _, answers, seen, digest = run(
        [
            (0.05, "power", "enable"),
            (0.06, "power", "clear"),
            (0.2, "power", "clear"),
            (0.21, "power", "stop"),
            (0.22, "power", "enable"),
            (0.45, "power", "enable"),
            (0.46, "power", "release"),
            (0.5, "power", "release"),
            (0.8, "power", "enable"),
        ],
        1.2,
    )
    assert {"booting", "off", "enabling", "on"} <= seen and any(answers) and not all(answers)
    golden("out_of_turn", digest)


def test_a_boot_with_a_mute_drive_fails(golden):
    _, _, seen, digest = run([(0.0, "mute", 2), (1.0, "power", "release")], 1.2)
    assert any("no reply" in f for f in seen)
    golden("boot_mute", digest)


def test_a_drive_that_loses_its_enable_is_a_fault(golden):
    """ON: a fault, and the core forgets that leg's angle (fw_reads.c disabled: its 0x31 restarted). One Release lets go (#678)."""
    _, answers, seen, digest = run(
        [(0.2, "power", "enable"), (0.45, "stream", 1), (0.9, "disable", 4), (1.8, "power", "release")], 2.2
    )
    assert any("disabled (0x3A = 0)" in f for f in seen)
    assert answers[-1] == "", answers
    golden("disable_on", digest)


def test_a_drive_that_loses_its_enable_while_stopped_is_a_fault(golden):
    """STOPPED: a held drive (the core still drives it) reads 0x3A = 0 through the flags the timer reads rotate to it (fw_reads.c):
    the core faults and forgets that leg's angle (SD9)."""
    w, _, _, digest = run(
        [(0.2, "power", "enable"), (0.45, "stream", 1), (1.0, "power", "stop"), (1.3, "held_disable", 2)], 2.2
    )
    assert w.snap()["state"] == "fault" and "leg 2: disabled (0x3A = 0) while held (stopped)" in w.snap()["fault"]
    golden("held_disable", digest)


@pytest.mark.parametrize("seed", [11, 12, 13])
def test_other_clocks_other_calibrations_the_same_stream(seed, golden):
    w, _, _, digest = run(
        [(0.2, "power", "enable"), (0.45, "stream", 1), (1.6, "stream", 0), (1.7, "power", "release")], 2.0, seed=seed
    )
    assert w.snap()["state"] == "off"
    golden(f"clocks_{seed}", digest)


@pytest.mark.parametrize("pattern", [(3, 1), (4, 2), (8, 7), (2, 1)])
def test_the_other_patterns(pattern, golden):
    """The three drives of a bus under the patterns that share it differently (staggered starts, the reads of every gap staggered)."""
    w, _, _, digest = run(
        [(0.2, "power", "enable"), (0.45, "stream", 1), (1.8, "stream", 0), (1.9, "power", "release")],
        2.2,
        pattern=pattern,
    )
    assert len([e for e in w.log if e[2] == "f5"]) > 1500
    golden(f"pattern_{pattern[0]}_{pattern[1]}", digest)


# ---- the two-axis fixture machine (firmware/g474/machines/two_axis): the same core and scenarios, two drives, two gears ----
GEARS = np.array(
    [6.0, 4.0]
)  # pan 6:1, tilt 4:1: the machine's, stated apart from its header so the plant cannot follow a wrong one
BOOT = 3.5  # s: from the supply coming on, every boot waits out the drives' power-up
# what the boot must have written over a drive that holds none of it: SR_CLOSE, 1600 mA, 16 subdivisions, holding 50 %, no ack frames
WANT = {0x82: b"\x04", 0x83: b"\x06\x40", 0x84: b"\x10", 0x9B: b"\x04", 0x8C: b"\x00\x00"}


def two_axis_world(abs0, cal, theta0, clocks):
    fw = c.FwC(build_of("two_axis"), 0.0)
    theta = theta0 / np.array(fw.machine.ratio) * GEARS
    regs = [{**FACTORY, (0x84, None): b"\x08", (0x9B, None): b"\x02"} for _ in GEARS]
    w = World(
        abs0,
        cal,
        theta,
        clocks,
        fw=fw,
        regs=regs,
        plant=lambda log: CrudePlant(abs0, clocks, theta, log, GEARS, fw.machine.build.vdc),
    )
    fw.supply(0.0, True)  # the host's MPWR on, copied onto its relay: the board is told, the drives get their supply
    w.motor(True)
    return w


def two_axis_start(wired=True):
    clocks = cold_clocks(3)
    abs0, cal, theta0 = cal_and_start(clocks, np.random.default_rng(3), "two_axis")
    return two_axis_world(abs0, cal if wired else None, theta0, clocks), cal


def go(w, until):
    while w.p.t < until:
        w.step()


def two_axis(events, seconds):
    """`run` on the two-axis machine, its events counted from the end of the boot."""
    return run([(t + BOOT, *e) for t, *e in events], seconds + BOOT, machine="two_axis", c_world=two_axis_world)


def f3_offs(w):
    return [x for x in w.sent if x[2] == 0xF3]


def assert_provisioned(w):
    assert w.snap()["booted"] == 2, w.snap()["fault"]
    for regs in w.regs:
        assert {code: regs[(code, None)] for code in WANT} == WANT
        assert (regs[(0x96, 0)], regs[(0x96, 1)]) == (FACTORY[(0x96, 0)], FACTORY[(0x96, 1)])  # no PID write


@pytest.mark.parametrize("wired_at", [0.97, 1.1, 1.9, 2.7])  # the drives answer 0x3A = 0 to 2.75 s after their supply
def test_two_axis_waits_out_a_power_up_before_it_writes_a_setting(wired_at):
    """Wired while its drives are still starting: nothing written then would be kept."""
    w, cal = two_axis_start(wired=False)
    go(w, wired_at)
    w.fw.set_cal(cal.abs_zero, cal.land)
    go(w, 5.5)
    assert_provisioned(w)
    assert w.snap()["state"] == "off", w.snap()["fault"]


def test_two_axis_boots_and_provisions_from_the_supply_coming_on():
    w, _ = two_axis_start()
    go(w, 5.0)
    assert_provisioned(w)
    assert w.snap()["state"] == "off" and not w.snap()["fault"], w.snap()["fault"]


def test_two_axis_a_dead_drive_does_not_stop_the_boot_of_a_later_one():
    w, _ = two_axis_start()
    dead, late = w.p.drives
    dead.mute = late.mute = True
    go(w, 2.9)  # inside the time a drive is waited for after its supply
    late.mute = False
    go(w, 12.0)
    assert "legs [0]: no reply" in w.snap()["fault"] and w.snap()["booted"] == 2 - 1, w.snap()


def test_two_axis_both_axes_arrive_at_their_own_output_angles():
    # the stream ends 1.75 s after the boot (5.25 s), where the path 0.05 (1 - cos 4 pi t) is at its far end and at rest
    w, answers, seen, _ = two_axis([(0.2, "power", "enable"), (0.45, "stream", 1), (1.75, "stream", 0)], 2.6)
    assert answers == [""] and "fault" not in seen and all(w.snap()["locked"])
    assert w.asked is not None and np.allclose(w.p.outputs(), w.asked, atol=np.radians(0.2)), (w.p.outputs(), w.asked)


def test_two_axis_silent_host_holds():
    w, _, seen, _ = two_axis([(0.2, "power", "enable"), (0.45, "stream", 1), (1.0, "silent", 1)], 4.0)
    assert "fault" not in seen and w.snap()["state"] == "on"
    held = np.array(w.p.outputs())
    assert w.asked is not None and np.allclose(held, w.asked, atol=np.radians(0.5)), (held, w.asked)
    go(w, w.p.t + 1.0)
    assert np.allclose(w.p.outputs(), held, atol=np.radians(0.1)), (w.p.outputs(), held)


def test_two_axis_stop_then_release():
    _, answers, seen, _ = two_axis(
        [
            (0.2, "power", "enable"),
            (0.45, "stream", 1),
            (1.0, "power", "stop"),
            (1.1, "look"),
            (1.3, "look"),
            (1.3, "stream", 0),
            (1.5, "power", "release"),
        ],
        2.2,
    )
    enabled, stopped, early, late, released = answers
    assert {"on", "stopped", "off"} <= seen and [enabled, stopped, released] == ["", "", ""]
    assert np.allclose(late, early, atol=np.radians(0.1)), (early, late)  # the stream goes on, the axes do not


@pytest.mark.parametrize(
    "event, words",
    [
        (("trip", 1), "leg 1: stall trip"),
        (("block", 0, 1), "drive does not follow F5"),
        (("mute", 1), "no reply"),
        (("disable", 1), "disabled (0x3A = 0)"),
    ],
)
def test_two_axis_a_drive_that_fails_faults_the_machine(event, words):
    _, _, seen, _ = two_axis([(0.2, "power", "enable"), (0.44, "amp", 0.1), (0.45, "stream", 1), (0.9, *event)], 2.0)
    assert any(words in f for f in seen), seen


@pytest.mark.parametrize("machine, after", [("stewart", 0.0), ("two_axis", BOOT)])
def test_a_drive_that_loses_its_supply_while_on_does_not_turn_when_it_returns(machine, after):
    """It comes back enabled with its count at 0: an F5 of the target it held would turn it from there."""
    events = [(0.2, "power", "enable"), (0.45, "stream", 1), (1.75, "stream", 0), (2.5, "cycle", 1)]
    w, _, seen, _ = run(
        [(t + after, *e) for t, *e in events],
        6.0 + after,
        machine=machine,
        c_world=two_axis_world if machine == "two_axis" else None,
    )
    assert any("no reply" in f for f in seen), seen
    assert w.asked is not None
    stood, asked = w.p.outputs()[1], w.asked[1]
    assert np.isclose(stood, asked, atol=np.radians(0.2)), (stood, asked)
