"""The firmware's safety blocks B3-B7 over the wire (host/link/wire.py bytes, the real Drive models behind the C core):
STATUS tgt counts the TARGETs taken, a Release over a platform of unknown height is asked twice and its reason fits the REPLY,
POWER reboot brings one leg's crank angle back and its seq is the STATUS ack, and nothing else is touched by it. The same rules
frame by frame against scripted drives: firmware/g474/test/ut_qok.c, ut_stop.c, ut_silent.c, ut_reboot.c, ut_admit.c."""

from __future__ import annotations

import numpy as np
import pytest

from host.link import wire
from tests.test_g474c_admit import on_machine
from tests.test_g474c_app import LEGMAP, SIGN, go, heard, machine

REBOOT = 4  # host/link/wire.py ACTIONS: enable release stop clear reboot


def test_status_tgt_counts_the_targets_taken_not_the_late_the_replayed_or_the_refused():
    w, ad, want = on_machine()
    go(w, 0.01)
    base = heard(ad).tgt
    t0 = w.p.t
    for k in range(5):  # five in order
        ad.usb(w.p.t, want, t0 + k * 1e-3)
        go(w, 1e-3)
    ad.usb(w.p.t, want, t0 + 2e-3)  # a replay of an older tag: dropped
    ad.usb(w.p.t, want, t0 + 4e-3)  # the same tag again
    go(w, 0.01)
    assert heard(ad).tgt == (base + 5) & 0xFFFF and ad.state == "on"
    bad = want.copy()
    bad[2] = 9.0  # not a pose in the envelope: a fault, not counted
    ad.usb(w.p.t, bad, t0 + 20e-3)
    go(w, 0.01)
    assert ad.state == "fault" and heard(ad).tgt == (base + 5) & 0xFFFF
    ad.usb(w.p.t, want, t0 + 30e-3)  # a state that ignores the host still hears it (the host's deaf check runs in every state)
    go(w, 0.01)
    assert heard(ad).tgt == (base + 6) & 0xFFFF


def test_release_over_a_platform_of_unknown_height_is_refused_with_a_reason_that_fits_the_reply():
    w, ad, calib, _ = machine(hardened=True)
    for i, d in enumerate(w.p.drives):
        d.found_enabled(w.p.theta[i])  # the G474 reset under a running machine: every drive still enabled
    ad.config(w.p.t, calib)
    go(w, 1.5)
    assert ad.state == "fault" and heard(ad).qok == 0
    assert not ad.power(w.p.t, 1) and ad.err.endswith("to confirm") and len(ad.err.encode()) <= wire.MAX_TEXT  # all six legs named, not cut
    go(w, 0.2)
    assert all(d.enabled for d in w.p.drives) and ad.state == "fault"  # nothing let go by the refusal
    # (the second command, frame by frame: ut_stop.c; here the drives of this world are not at rest, F3 0 would be the Drive model's to refuse)


@pytest.mark.parametrize("delta", [0.0, 0.05, 0.5])
def test_a_drive_adopted_with_its_coordinates_shifted_releases_where_it_stands(delta):
    """12-04 bench: after a motor power cycle leg 4 came up enabled with its command coordinates an unreadable Δ off its reading
    (servo42d-model §5); the slow F5 "where it reads" that held it, and the one each Release sends, moved it by Δ, and F3 0 10 ms
    later was refused (still running) on every Release, Stop between or not. The Drive model's Δ reproduced it from 0.05 rad (motor);
    an adopted drive now gets one F7 and never an F5, so it goes off and does not move."""
    w, ad, calib, _ = machine(hardened=True)
    w.p.drives[1].found_enabled(w.p.theta[1], delta)
    ad.config(w.p.t, calib)
    go(w, 1.5)
    th = w.p.theta[1]
    assert ad.state == "fault" and not ad.power(w.p.t, 1) and ad.power(w.p.t, 1)  # Release, asked twice
    go(w, 0.6)
    assert ad.state == "off" and heard(ad).status.drives == ("off",) * 6 and not w.p.drives[1].enabled
    assert abs(w.p.theta[1] - th) < 1e-3  # (motor rad: Δ 0.5 moved it 0.51 before)


def test_reboot_brings_one_legs_crank_angle_back_acks_in_status_and_touches_no_other_leg():
    w, ad, calib, want = machine(hardened=True)
    th0 = w.p.theta.copy()  # (the angle is judged from here: gravity may settle it a little while held)
    w.p.drives[1].found_enabled(w.p.theta[1])
    ad.config(w.p.t, calib)
    go(w, 1.5)
    assert ad.state == "fault" and heard(ad).qok == 0x3F & ~(1 << 1)
    assert not ad.power(w.p.t, REBOOT, 1) and "not disabled" in ad.err  # held and running: Release first
    assert not ad.power(w.p.t, REBOOT, 0) and "crank angle is known" in ad.err
    assert not ad.power(w.p.t, 1) and ad.power(w.p.t, 1)  # Release, asked twice
    go(w, 0.6)
    assert ad.state == "off", ad.status(w.p.t)["fault"]
    assert heard(ad).qok == 0x3F & ~(1 << 1)
    assert not ad.power(w.p.t, 0) and "have no crank angle" in ad.err  # Enable still waits for that leg
    n0 = len(w.sent)
    assert ad.power(w.p.t, REBOOT, 1)
    seq = ad.n_seq
    go(w, 0.5)
    assert heard(ad).ack == seq and heard(ad).qok == 0x3F and ad.state == "off"
    assert np.isfinite(heard(ad).status.q).all()
    settled = want[1] + SIGN[1] * (w.p.theta[1] - th0[1]) / 16  # (the leg's angle now)
    assert abs(heard(ad).status.q[1] - settled) < 2.5e-5 * 3  # the boot's own origin: the turn count and the encoder
    moving = {0x92, 0xF3, 0xF5, 0xF7, 0x8C, 0x82, 0x83, 0x96, 0x95, 0x9D, 0x98, 0x4A, 0x01}
    assert isinstance(w.sent, list)  # a test's world keeps every entry (host/emu/record.py)
    assert not [e for e in w.sent[n0:] if e[1] != LEGMAP[1] and e[2] in moving]  # no other drive was written to or moved
    assert ad.power(w.p.t, 0)  # every angle known again


def test_a_read_given_up_on_counts_for_good_while_misses_goes_back_to_zero_on_the_answer():
    """C2 gives up on a read unanswered 150 ms and asks again. misses counts those in a row (the answer clears it); giveups never goes down."""
    w, ad, calib, _ = machine()
    ad.config(w.p.t, calib)
    go(w, 1.5)
    before = ad.health[-1].giveups[3]
    w.p.drives[3].mute = True  # leg 3: silent for 0.2 s, past the 150 ms the core waits for a reply
    go(w, 0.2)
    w.p.drives[3].mute = False
    go(w, 0.5)
    h = ad.health[-1]
    assert h.giveups[3] > before and h.misses[3] == 0
    assert h.asks[3] > h.giveups[3]  # (a give-up is also an ask: asks is every request, unchanged)


def test_in_fault_a_valid_target_is_counted_but_never_moves_the_held_drives():
    """The upper layer need not stop talking to make a fault safe: the firmware ignores the host in every state but `on`, so a residual
    command after a fault is heard (the deaf check) and not applied (the drives keep what they held)."""
    w, ad, want = on_machine()
    go(w, 0.01)
    t0 = w.p.t
    bad = want.copy()
    bad[2] = 9.0
    ad.usb(w.p.t, bad, t0 + 1e-3)
    go(w, 0.02)
    assert ad.state == "fault"
    held = w.p.cranks()[0].copy()
    far = want + np.radians(8.0)  # 8 degrees away from where it holds, and a pose in the envelope
    for _ in range(40):
        ad.usb(w.p.t, far, w.p.t + 1e-3)
        go(w, 2e-3)
    assert ad.state == "fault"
    assert np.abs(w.p.cranks()[0] - held).max() < np.radians(0.5)
