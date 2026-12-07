"""B6, what a TARGET may ask, over the wire: the hardened app decodes host/link/wire.py bytes and a bad angle is a fault with
the reason in the STATUS text (the targets held), a late frame is dropped, a step is cut to the certified speed. The firmware's
crank envelope must be the one of the certified motion space (motion_space JSON (generated in web/assets/))."""

from __future__ import annotations

import json
import math
import re
import struct

import numpy as np
import pytest

from host.link import wire
from host.emu.settings import SettingsWorld
from tests.built import _built
from tests.test_g474c_app import go, heard, machine, stream
from tests.test_repo_rules import ROOT

HEADER = ROOT / "firmware" / "g474" / "core" / "fw_cfg.h"


def on_machine():
    w, ad, calib, want = machine(hardened=True)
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
    # (host/link/wire.py's own encoder refuses a NaN or Inf: the frame is built by hand, as a broken or hostile sender would)
    ad.rx(w.p.t, wire.frame(wire.T_TARGET, struct.pack("<q6f", round((w.p.t + 1e-3) * 1e6), *q)))
    go(w, 0.01)
    st = ad.status(w.p.t)
    assert ad.state == "fault" and text in st["fault"], st["fault"]
    assert text in heard(ad).status.fault  # and it is what the host reads
    go(w, 0.3)
    assert ad.state == "fault" and set(ad.status(w.p.t)["drives"]) == {1}  # held (still enabled), not released


def test_a_step_is_cut_to_the_certified_speed_and_the_machine_keeps_going():
    w, ad, want = on_machine()
    th0 = w.p.theta.copy()
    n0 = len(w.log)
    jump = lambda s: want + np.where(np.arange(6) == 0, 0.5, 0.0)  # a 0.5 rad step on leg 0
    stream(w, ad, jump, 0.2)
    assert ad.state == "on", ad.status(w.p.t)["fault"]
    assert isinstance(w.log, list)  # a test's world keeps every entry (host/emu/record.py)
    f5 = [e[3] for e in w.log[n0:] if e[1] == 0 and e[2] == "f5"]
    steps = np.abs(np.diff(f5))
    # the step is 0.5 crank rad = 8 motor rad: uncut it is one F5 of 8; cut, no F5 moves the target more than the slew (0.33 rad per 1.25 ms)
    assert steps.max() < 1.0 and steps.max() > 0.05 and ad.count(15) > 0
    stream(w, ad, jump, 0.8)
    assert ad.state == "on" and abs(abs(w.p.theta[0] - th0[0]) / 16 - 0.5) < 0.2 and np.isclose(f5[-1], f5[-1])


def test_a_replayed_frame_does_not_keep_a_silent_host_alive():
    w, ad, want = on_machine()
    ad.usb(w.p.t, want, w.p.t)
    stale = wire.encode(wire.Target(w.p.t, want))
    for _ in range(400):  # the same tag again and again, 1.25 ms apart
        ad.rx(w.p.t, stale)
        go(w, 1.25e-3)
    assert ad.state == "fault" and "host silent" in ad.status(w.p.t)["fault"]


def test_the_envelope_is_the_certified_motion_space():
    crank = json.loads(_built("motion_space.json").read_text())["crank"]
    h = HEADER.read_text()
    lo = float(re.search(r"FW_Q_LO_EVEN \((-?[\d.]+)\)", h).group(1))  # pyright: ignore[reportOptionalMemberAccess]  # a missing match fails the test: the firmware's log line format
    hi = float(re.search(r"FW_Q_HI_EVEN \((-?[\d.]+)\)", h).group(1))  # pyright: ignore[reportOptionalMemberAccess]  # a missing match fails the test: the firmware's log line format
    for leg, c in enumerate(crank):
        a, b = (lo, hi) if leg % 2 == 0 else (-hi, -lo)
        lo_c, hi_c = math.radians(c["min"]), math.radians(c["max"])  # (the firmware's may be wider by rounding, never narrower)
        assert 0 <= lo_c - a < 1e-4 and 0 <= b - hi_c < 1e-4, (leg, c, a, b)


def test_settings_world_is_what_the_hardened_app_boots_against():
    w, ad, calib, _ = machine(hardened=True)
    assert isinstance(w, SettingsWorld)
