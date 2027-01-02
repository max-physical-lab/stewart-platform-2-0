"""B6, what a TARGET may ask, over the wire: the app decodes hwc/motor/wire.py bytes and a bad angle is a fault with
the reason in the STATUS text (the targets held), a late frame is dropped, a step is cut to the certified speed. The firmware's
crank envelope must be the one of the certified motion space (motion_space JSON (generated in web/assets/))."""

from __future__ import annotations

import json
import math
import re
import struct

import numpy as np
import pytest

from hwc.motor import wire
from hwc.motor.emu.world import World
from tests.built import _built
from tests.test_g474c_app import go, heard, machine, stream
from tests.test_repo_rules import ROOT
from host.base.machines import STEWART

HEADER = ROOT / "firmware" / "g474" / "machines" / "stewart" / "machine.h"


def on_machine():
    w, ad, calib, want = machine()
    ad.config(w.p.t, calib)
    go(w, 1.5)
    assert ad.power(w.p.t, 0)
    stream(w, ad, lambda s: want, 0.3)
    assert ad.state == "on", ad.status(w.p.t)["fault"]
    return w, ad, want


@pytest.mark.parametrize(
    ("leg", "value", "text"),
    [
        (3, math.nan, "TARGET: q[3] is not finite"),
        (1, math.inf, "TARGET: q[1] is not finite"),
        (0, 1e30, "TARGET: q[0] = "),
        (2, 4.0, "TARGET: q[2] = 4.0"),
        (5, -4.0, "TARGET: q[5] = -4.0"),
    ],
)
def test_a_bad_angle_is_a_fault_with_the_reason_in_status_and_the_targets_held(leg, value, text):
    w, ad, want = on_machine()
    q = want.copy()
    q[leg] = value
    # (hwc/motor/wire.py's own encoder refuses a NaN or Inf: the frame is built by hand, as a broken or hostile sender would)
    ad.rx(w.p.t, wire.frame(wire.T_TARGET, struct.pack("<q6f", round((w.p.t + 1e-3) * 1e6), *q)))
    go(w, 0.01)
    st = ad.status(w.p.t)
    assert ad.state == "fault" and text in st["fault"], st["fault"]
    assert text in heard(ad).status.fault  # and it is what the host reads
    go(w, 0.3)
    assert ad.state == "fault" and set(ad.status(w.p.t)["drives"]) == {1}  # held (still enabled), not released


def test_a_speed_above_slew_within_accel_is_cut_and_an_accel_spike_faults():
    w, ad, want = on_machine()
    # Smoothly accelerate leg 0 at 80 rad/s² (~4,584 deg/s² < FW_ACCEL_LIM) past FW_SLEW (~16.36 rad/s):
    # clipped to FW_SLEW without faulting, and counted in usb_slewed (15).
    q0 = want.copy()
    q0[0] = -1.5
    stream(
        w,
        ad,
        lambda s: (
            want
            + np.where(np.arange(6) == 0, (q0[0] - want[0]) * 0.5 * (1 - math.cos(math.pi * min(s / 0.6, 1.0))), 0.0)
        ),
        0.65,
    )
    assert ad.state == "on", ad.status(w.p.t)["fault"]
    n0, slewed0 = len(w.log), ad.count(15)
    stream(w, ad, lambda s: q0 + np.where(np.arange(6) == 0, 0.5 * 80.0 * s * s, 0.0), 0.23)
    assert ad.state == "on", ad.status(w.p.t)["fault"]
    assert isinstance(w.log, list)  # a test's world keeps every entry (hwc/motor/emu/record.py)
    f5 = [e[3] for e in w.log[n0:] if e[1] == 0 and e[2] == "f5"]
    steps = np.abs(np.diff(f5))
    assert steps.max() < 1.0 and steps.max() > 0.05 and ad.count(15) > slewed0


def test_crank_acceleration_over_limit_is_a_fault_and_keeps_drives_held():
    w, ad, want = on_machine()
    q = want.copy()
    q[0] += math.radians(6000.0) * (1.25e-3) ** 2  # 6,000 deg/s² from rest over 1.25 ms
    ad.usb(w.p.t, q, w.p.t + 1.25e-3)
    go(w, 0.01)
    st = ad.status(w.p.t)
    assert ad.state == "fault" and "TARGET: leg 0 crank acceleration" in st["fault"], st["fault"]
    fault = heard(ad).status.fault
    assert fault is not None and "TARGET: leg 0 crank acceleration" in fault
    assert ad.count(25) == 1  # usb_accel counted
    go(w, 0.3)
    assert ad.state == "fault" and set(ad.status(w.p.t)["drives"]) == {1}  # held enabled, not released


def test_a_replayed_frame_does_not_keep_a_silent_host_alive():
    w, ad, want = on_machine()
    ad.usb(w.p.t, want, w.p.t)
    stale = wire.encode(wire.Target(w.p.t, want), STEWART)
    for _ in range(400):  # the same tag again and again, 1.25 ms apart
        ad.rx(w.p.t, stale)
        go(w, 1.25e-3)
    assert (
        ad.state == "on" and not ad.status(w.p.t)["fault"] and ad.health[-1].quiet is not None
    )  # (0.5 s of it: quiet, holding: no longer a fault, #945)
    go(w, 6.0)  # the replay goes on for seconds: still no sign of a live host, and still held, never released (#953)
    assert ad.state == "on" and ad.health[-1].quiet[1] == 1


def test_the_envelope_is_the_certified_motion_space():
    crank = json.loads(_built("motion_space.json").read_text())["crank"]
    h = HEADER.read_text()
    lo = float(re.search(r"FW_Q_LO_EVEN \((-?[\d.]+)\)", h).group(1))  # pyright: ignore[reportOptionalMemberAccess]  # a missing match fails the test: the firmware's log line format
    hi = float(re.search(r"FW_Q_HI_EVEN \((-?[\d.]+)\)", h).group(1))  # pyright: ignore[reportOptionalMemberAccess]  # a missing match fails the test: the firmware's log line format
    for leg, c in enumerate(crank):
        a, b = (lo, hi) if leg % 2 == 0 else (-hi, -lo)
        lo_c, hi_c = (
            math.radians(c["min"]),
            math.radians(c["max"]),
        )  # (the firmware's may be wider by rounding, never narrower)
        assert 0 <= lo_c - a < 1e-4 and 0 <= b - hi_c < 1e-4, (leg, c, a, b)


def test_the_world_is_what_the_hardened_app_boots_against():
    w, ad, calib, _ = machine()
    assert isinstance(w, World)


# ---- host silence (#945): a stall of the host is a hold, never a fault; a long one releases ----
def _moving(want, w0):
    """A slow crank sweep on leg 0 (0.2 rad/s with a 0.02 s ease-in at 573 deg/s²: inside FW_SLEW and FW_ACCEL_LIM), from the held pose."""
    r = 0.02
    return lambda s: want + np.where(np.arange(6) == 0, 0.2 * (0.5 * s * s / r if s < r else s - 0.5 * r), 0.0)


def test_a_host_stall_of_400_ms_mid_move_is_a_hold_that_the_stream_coming_back_does_not_end():
    """SC3 (#1199): past 250 ms of host silence the G474 holds at the measured pose, no fault. The stream coming back is refused, so the old
    motion never resumes; only the host's MOTION naming the hold ends it, and the stream after it is taken (walked, slew-limited)."""
    w, ad, want = on_machine()
    q_of = _moving(want, w)
    stream(w, ad, q_of, 0.3)  # moving
    assert ad.state == "on"
    n0 = len(ad.health)
    go(w, 0.4)  # the host stalls 400 ms (past the old 250 ms fault, however long it lasts it is a hold)
    st = ad.status(w.p.t)
    assert ad.state == "on" and not st["fault"], st["fault"]  # no fault: the drives hold
    held = ad.get(2, 0)
    go(w, 0.1)
    assert abs(ad.get(2, 0) - held) < 2e-3  # holding still, not drifting
    assert (
        ad.health[-1].quiet is not None and ad.health[-1].quiet[1] == 1 and len(ad.health) > n0
    )  # HEALTH says host_quiet now
    t0 = w.p.t
    stream(
        w, ad, lambda s: q_of(w.p.t - t0 + 0.3 + 0.5), 0.5
    )  # the stream comes back, 0.5 s further along the same sweep
    assert ad.state == "on" and not ad.status(w.p.t)["fault"]
    assert abs(ad.get(2, 0) - held) < 2e-3  # refused: the old motion did not resume
    q = ad.health[-1].quiet
    assert q is not None and q[0] == 1 and q[1] == 1  # one episode, still live
    assert ad.motion(w.p.t, q[0]).ok  # the host's explicit request for a new motion ends it
    pose = np.array([ad.get(2, i) for i in range(6)])
    ad.usb(w.p.t, pose + np.where(np.arange(6) == 0, 0.3, 0.0), w.p.t)  # past one step (FW_SLEW x FW_SLEW_DT, 0.16 rad)
    go(w, 0.01)
    assert abs(ad.get(2, 0) - held) < 2e-3  # refused: the first TARGET after a hold starts where the axes are held
    new = _moving(pose, w)
    stream(w, ad, new, 0.5)  # the new motion, from the held pose
    assert ad.state == "on" and not ad.status(w.p.t)["fault"]
    q = ad.health[-1].quiet
    assert q is not None and q[0] == 1 and q[1] == 0 and abs(q[2] - 1000) <= 2.5, (
        q
    )  # one episode, ended by the MOTION 1.0 s after the last frame taken (ms, within two 1.25 ms frames)
    assert abs(ad.get(2, 0) - new(0.5)[0]) < 0.02  # and it follows


def test_a_host_silent_for_ever_keeps_the_drives_enabled_at_the_pose_they_stand_in():
    """#953: no timer lets go: 30 s of silence, the drives are still on, held where they are, with no fault and no release."""
    w, ad, want = on_machine()
    stream(w, ad, _moving(want, w), 0.3)
    go(w, 30.0)
    assert ad.state == "on" and set(ad.status(w.p.t)["drives"]) == {1} and not ad.status(w.p.t)["fault"]
    held = ad.get(2, 0)
    go(w, 1.0)
    assert abs(ad.get(2, 0) - held) < 2e-3  # not drifting
    q = ad.health[-1].quiet
    assert q is not None and q[0] == 1 and q[1] == 1  # one episode, still live


# ---- SC10 (#1118, #1109): a stop is never queued behind a backlog of TARGETs ----
def test_a_stop_behind_a_second_of_backlogged_targets_is_taken_in_the_same_receive_and_the_targets_after_it_move_nothing():
    """#1109: the host fell 13 s behind, and what it wrote reached the G474 in bursts. A stop at the end of a burst of 800 TARGETs (1 s of
    frames, the oldest past FW_PLAY_AGE: #1116 drops those) is answered and applied in that same receive, before the next tick, not after
    the frames ahead of it have played; the TARGETs behind it in the burst move nothing. The bench half (a stop's reply under a host backlog
    on the board itself) was not measured: the G474 handles the USB bytes in order (fw_app.c fw_app_rx), which this pins on the C core."""
    w, ad, want = on_machine()
    stream(w, ad, lambda s: want, 0.05)
    held = np.array([ad.get(2, i) for i in range(6)])
    t = w.p.t
    ahead = b"".join(wire.encode(wire.Target(t - 1.0 + k * 1.25e-3, want), STEWART) for k in range(800))
    ad.n_seq = (ad.n_seq + 1) & 0xFFFF  # (the adapter's command seq: its replies are checked against it)
    stop = wire.PowerCmd(ad.n_seq, "stop")
    away = want + np.where(np.arange(6) == 0, 0.05, 0.0)  # a step the board would walk to if it still took TARGETs
    behind = b"".join(wire.encode(wire.Target(t + k * 1.25e-3, away), STEWART) for k in range(1, 81))
    ad.rx(t, ahead + wire.encode(stop, STEWART) + behind)
    replies = [m for m in ad.messages() if isinstance(m, wire.Reply)]  # (before any tick: what this receive answered)
    assert [(r.seq, r.ok) for r in replies] == [(stop.seq, True)], replies
    assert ad.state == "stopped", ad.status(t)["fault"]
    go(w, 0.1)
    assert heard(ad).ack == stop.seq and heard(ad).status.state == "stopped"
    assert (
        np.abs(np.array([ad.get(2, i) for i in range(6)]) - held).max() < 2e-3
    )  # braked where it stood: leg 0 did not walk to `away`
