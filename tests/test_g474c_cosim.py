"""The C firmware core against the Python G474 (the spec), whole: both over the same drive models and
buses (tests/g474c/world.py), fed the same host frames and power commands, faults injected the same;
every command the drives are sent (time, leg, what, to the last bit) and the firmware's state are
compared as they happen. Covers the cold boot, enable, the locked F5 stream, release, E-stop and resume,
a stall trip and its clear, a silent host, a mute drive."""

from __future__ import annotations

import math
from typing import Any

import numpy as np
import pytest

from tests.conftest import cold_clocks
from tests.g474c.appworld import q32, us
from host.emu import lib as c
from host.emu.world import World as CWorld
from tests.g474c.world import PyWorld, cal_and_start


def same(a, b) -> bool:
    if isinstance(a, np.ndarray):
        return np.array_equal(a, b, equal_nan=True)
    if isinstance(a, list):
        return len(a) == len(b) and all(same(x, y) for x, y in zip(a, b, strict=True))
    if isinstance(a, float):
        return a == b or (math.isnan(a) and math.isnan(b))
    return a == b


def run(events, seconds, seed=3, every=25, c_world=None, wire=False, pattern=None, split: list | None = None):
    """events: (t, kind, arg…): power, stream (1/0), block (leg, limit), mute (leg), silent (1/0: the host stops sending), split (a power
    command the two answer differently on purpose, a known C-only divergence: both answers appended to `split`, nothing compared after it)."""
    rng = np.random.default_rng(seed)
    clocks = cold_clocks(seed)
    abs0, cal, theta0 = cal_and_start(clocks, rng)
    kw = {} if pattern is None else {"pattern": pattern[0], "f5n": pattern[1]}  # the delivery's pattern: P ticks, F5 on the first f5n
    c_kw: dict[str, Any] = {"fw": c.FwC(0.0, **kw)} if kw else {}
    worlds = (PyWorld(abs0, cal, theta0, clocks, **kw), (c_world or CWorld)(abs0, cal, theta0, clocks, **c_kw))
    dt = worlds[0].p.dt
    amp = 0.05
    events, stream, silent, k, frames = sorted(events, key=lambda e: e[0]), False, False, 0, []
    q0, answers, done, seen = None, [], {"wlog": 0, "log": 0}, set()  # seen: the states and faults the Python reached
    diverged = False
    for s in range(int(seconds / dt)):
        t = s * dt
        while events and events[0][0] <= t:
            _, kind, *arg = events.pop(0)
            if kind == "power":
                answers.append([w.power(arg[0]) for w in worlds])
                assert answers[-1][0] == answers[-1][1], (t, arg, answers[-1])
            elif kind == "split":
                assert split is not None, "a split event needs split=[]"
                split.append([w.power(arg[0]) for w in worlds])
                diverged = True
            elif kind == "stream":
                stream, q0, k = bool(arg[0]), worlds[0].fw.q.copy(), 0
            elif kind == "amp":
                amp = arg[0]
            elif kind == "silent":
                silent = bool(arg[0])
            elif kind == "held_disable":  # a drive held by the core loses its enable (a supply cut): the C core takes its angle away (SD9)
                for w in worlds:
                    w.p.drives[arg[0]].enabled = False
                diverged = True
            elif kind == "restart":  # a drive's supply cut: its 0x31 starts at 0 where its shaft stands (balance/drive.py read_pos)
                for w in worlds:
                    dv = w.p.drives[arg[0]]
                    dv.zero_at = dv.theta
                diverged = True  # the C core judges the restart (qok, fw_turn.c); the Python spec has no qok: compared no more (SD9)
            else:
                for w in worlds:
                    p: Any = w.p  # (a CrudePlant here: lo / hi are its stops)
                    if kind == "block":  # the shaft jammed where it is, or free again
                        p.lo[arg[0]] = p.hi[arg[0]] = p.theta[arg[0]] if arg[1] else np.nan
                        if not arg[1]:
                            p.lo[arg[0]], p.hi[arg[0]] = -np.inf, np.inf
                    elif kind == "mute":
                        w.p.drives[arg[0]].mute = True
                    elif kind == "unmute":
                        w.p.drives[arg[0]].mute = False
                    elif kind == "disable":  # a drive that lost its enable behind the firmware's back
                        w.p.drives[arg[0]].enabled = False
        if stream and not silent:
            while q0 is not None and k * 1.25e-3 + 0.5e-3 <= t:  # a frame every 1.25 ms, 0.125-1.125 ms in flight
                tag = k * 1.25e-3
                frames.append((tag + 0.125e-3 + 1.0e-3 * ((k * 7919) % 100) / 100, tag))
                k += 1
            frames.sort()
            while frames and frames[0][0] <= t:
                _, tag = frames.pop(0)
                q = q0 + amp * (1 - np.cos(2 * np.pi * 2.0 * tag)) * np.array([1, -1, 1, -1, 0.5, -0.5])
                if wire:  # the USB frame carries float32 angles and a whole-microsecond tag
                    q, tag = q32(q), us(tag)
                for w in worlds:
                    w.usb(q, tag)
        for w in worlds:
            w.step()
        if diverged:
            continue
        for what in ("wlog", "log"):  # frames put on the buses, then what the drives were sent
            a, b = getattr(worlds[0], what), getattr(worlds[1], what)
            n, j0 = min(len(a), len(b)), done[what]
            if not same(a[j0:n], b[j0:n]):
                j = next(j for j in range(j0, n) if not same(a[j], b[j]))
                raise AssertionError(f"t={t:.4f}: {what} {j} differs\n py {a[max(0, j - 6):j + 3]}\n c  {b[max(0, j - 6):j + 3]}")
            done[what] = n
        if s % 5 == 0:
            seen.add(worlds[0].fw.state)
            seen.add(worlds[0].fw.fault or "")
        if s % every == 0:
            sa, sb = worlds[0].snap(), worlds[1].snap()
            bad = [key for key in sa if not same(sa[key], sb[key])]
            assert not bad, f"t={t:.4f}: state differs: " + "; ".join(f"{key}: py {sa[key]} c {sb[key]}" for key in bad[:4])
    assert diverged or (len(worlds[0].log) == len(worlds[1].log) and len(worlds[0].wlog) == len(worlds[1].wlog))
    return worlds, seen


MUTE_RELEASE = [(0.2, "power", "enable"), (0.45, "stream", 1), (0.8, "mute", 3), (1.6, "split", "release"), (1.7, "split", "release")]


def assert_mute_release_split(split):
    """Known C-only divergence (SD9, docs/unify-plan/13-addenda-new-steps.md): at a no-reply fault the C core takes the silent leg's angle
    away (fw_q_forget: a drive that was silent may have restarted, its 0x31 at 0 again), so its Release asks to be confirmed and the second
    one does it; the Python spec (host/firmware.py, closure: no qok before stamp day) releases at once and refuses the second as out of turn.
    Up to the first Release the two agree bit for bit (run compares them)."""
    (py1, c1), (py2, c2) = split
    assert "legs [3]" in c1 and "unknown height (no crank angle, qok 0)" in c1 and c2 == "", (c1, c2)
    assert py1 == "" and "not while off" in py2, (py1, py2)


def test_cold_boot_and_enable_and_the_locked_stream_match():
    (py, cw), seen = run([(0.2, "power", "enable"), (0.45, "stream", 1), (2.0, "stream", 0), (2.05, "power", "release")], 2.5)
    assert {"booting", "off", "enabling", "on"} <= seen and py.fw.state == "off" and cw.snap()["state"] == "off"
    f5 = [e for e in py.log if e[2] == "f5"]
    assert len(f5) > 3000 and all(py.fw.ticks[i].locked for i in range(6)) and len(set(e[3] for e in f5)) > 100


@pytest.mark.parametrize("seed", [5, 9])
def test_estop_resume_and_release(seed):
    _, seen = run([(0.2, "power", "enable"), (0.45, "stream", 1), (1.0, "power", "stop"), (1.3, "power", "enable"),
                   (1.6, "power", "stop"), (1.8, "power", "release")], 2.4, seed=seed)
    assert {"on", "stopped", "off"} <= seen


def test_a_stall_trip_and_its_clear_match():
    _, seen = run([(0.2, "power", "enable"), (0.44, "amp", 0.3), (0.45, "stream", 1), (0.9, "block", 0, 1), (1.8, "stream", 0),
                   (1.9, "block", 0, 0), (2.0, "power", "clear"), (4.0, "power", "release")], 4.4)
    assert {"fault", "clearing"} <= seen and any("stall trip" in f for f in seen)


def test_a_silent_host_and_a_mute_drive_fault_the_same_way():
    _, seen = run([(0.2, "power", "enable"), (0.45, "stream", 1), (1.0, "silent", 1), (1.6, "power", "release")], 2.0)
    assert any("host silent" in f for f in seen)
    split: list = []
    _, seen = run(MUTE_RELEASE, 2.0, split=split)
    assert any("no reply" in f for f in seen)
    assert_mute_release_split(split)


def test_a_short_blip_that_restarts_a_drive_while_off_is_a_fault_in_c_only():
    """SD9 (docs/unify-plan/13-addenda-new-steps.md): after the platform moved and was released, a drive's supply is cut for 0.25 s (one give-up,
    not three) and it comes back with its 0x31 at 0. The C core sees the jump of q on the first reply after the give-ups (fw_turn.c) and faults,
    forgetting that leg's angle; the Python spec has no qok, sees nothing, and stays off. Each side answers as its own model says."""
    (py, cw), _ = run([(0.2, "power", "enable"), (0.45, "stream", 1), (1.2, "stream", 0), (1.3, "power", "release"),
                       (2.5, "mute", 2), (2.55, "restart", 2), (2.75, "unmute", 2)], 3.2)
    assert cw.snap()["state"] == "fault" and "leg 2: its drive restarted" in cw.snap()["fault"]
    assert py.snap()["state"] == "off" and py.snap()["fault"] == ""


def test_commands_out_of_turn_are_refused_in_the_same_words():
    _, seen = run([(0.05, "power", "enable"), (0.06, "power", "clear"), (0.2, "power", "clear"), (0.21, "power", "stop"),
                   (0.22, "power", "enable"), (0.45, "power", "enable"), (0.46, "power", "release"),
                   (0.5, "power", "release"), (0.8, "power", "enable")], 1.2)
    assert {"booting", "off", "enabling", "on"} <= seen


def test_a_boot_with_a_mute_drive_fails_the_same_way():
    _, seen = run([(0.0, "mute", 2), (1.0, "power", "release")], 1.2)
    assert any("no reply" in f for f in seen)


def test_a_drive_that_loses_its_enable_is_a_fault_in_both():
    """ON: the fault is the same in both. SD9: the C core also forgets that leg's angle (fw_reads.c disabled: its 0x31 restarted), so its
    first Release is refused until a second one confirms; the Python spec (no qok) releases at once. Each side answers as its model says."""
    split: list = []
    _, seen = run([(0.2, "power", "enable"), (0.45, "stream", 1), (0.9, "disable", 4), (1.8, "split", "release"), (1.9, "split", "release")], 2.2,
                  split=split)
    assert any("disabled (0x3A = 0)" in f for f in seen)
    (py1, c1), (py2, c2) = split
    assert "unknown height (no crank angle, qok 0)" in c1 and py1 == "" and c2 == "", (py1, c1)


def test_a_drive_that_loses_its_enable_while_stopped_is_a_fault_in_c_only():
    """STOPPED: a held drive (the core still drives it) reads 0x3A = 0 through the gap flags (fw_reads.c, the locked timer), and the C core
    faults and forgets that leg's angle; the Python spec faults only while on, so it stays stopped (SD9)."""
    (py, cw), _ = run([(0.2, "power", "enable"), (0.45, "stream", 1), (1.0, "power", "stop"), (1.3, "held_disable", 2)], 2.2)
    assert cw.snap()["state"] == "fault" and "leg 2: disabled (0x3A = 0) while held (stopped)" in cw.snap()["fault"]
    assert py.snap()["state"] == "stopped" and py.snap()["fault"] == ""


@pytest.mark.parametrize("seed", [11, 12, 13])
def test_other_clocks_other_calibrations_the_same_stream(seed):
    run([(0.2, "power", "enable"), (0.45, "stream", 1), (1.6, "stream", 0), (1.7, "power", "release")], 2.0, seed=seed)


@pytest.mark.parametrize("pattern", [(3, 1), (4, 2), (8, 7), (2, 1)])
def test_the_other_patterns_match_bit_for_bit(pattern):
    """The three drives of a bus under the patterns that share it differently (host/fwsend.py _start_k's staggered starts, the
    reads of every gap staggered by STAGGER): the C core and the Python make the same frames at the same times."""
    (py, cw), _ = run([(0.2, "power", "enable"), (0.45, "stream", 1), (1.8, "stream", 0), (1.9, "power", "release")], 2.2,
                      pattern=pattern)
    assert all(py.fw.ticks[i].locked for i in range(6)) and len([e for e in py.log if e[2] == "f5"]) > 1500
