"""The whole firmware app (core + USB codec) as the PC sees it, over host/link/wire.py's bytes: the core's scenarios
(tests/test_g474c_scenarios.py, the host frames quantized as the wire quantizes them; pinned per platform, recorded 12-01 while
they matched the retired Python firmware bit for bit), the CONFIG (leg map, signs, turn counts), the unsafe-reset fault, the
console's X lines, a busy USB pipe. Every STATUS the app sends is checked against the core's own status."""

from __future__ import annotations

from itertools import pairwise

import re
from typing import cast

import numpy as np
import pytest

from host.link import wire
from host.link.calmodel import TURN, Calib
from tests.conftest import cold_clocks
from tests.g474c.appworld import AppAdapter
from host.emu.settings import SettingsWorld
from host.emu.world import World as CWorld
from tests.test_g474c_scenarios import MUTE_RELEASE, assert_mute_release, run


def app_world(abs0, cal, theta0, clocks):
    return CWorld(abs0, cal, theta0, clocks, fw=AppAdapter(0.0))


def test_the_app_over_bytes_boots_enables_and_streams(golden):
    cw, _, seen, digest = run(
        [(0.2, "power", "enable"), (0.45, "stream", 1), (2.0, "stream", 0), (2.05, "power", "release")],
        2.5,
        c_world=app_world,
        wire=True,
    )
    assert {"booting", "off", "enabling", "on"} <= seen and cw.snap()["state"] == "off"
    assert cast(AppAdapter, cw.fw).statuses > 1900 and len([e for e in cw.log if e[2] == "f5"]) > 3000
    golden("app_stream", digest)


def test_estop_and_a_mute_drive_over_bytes(golden):
    _, answers, seen, digest = run(
        [
            (0.2, "power", "enable"),
            (0.45, "stream", 1),
            (1.0, "power", "stop"),
            (1.3, "power", "enable"),
            (1.8, "power", "release"),
        ],
        2.4,
        seed=5,
        c_world=app_world,
        wire=True,
    )
    assert {"on", "stopped", "off"} <= seen and answers[:3] == [
        ""
    ] * 3  # (the Release at 1.8 s: refused while the legs still move)
    golden("app_estop", digest)
    _, answers, seen, digest = run(MUTE_RELEASE, 2.0, c_world=app_world, wire=True)
    assert_mute_release(answers, seen)
    golden("app_mute_release", digest)


# ---- the CONFIG: leg map, signs, turns ----
LEGMAP, SIGN = (3, 1, 2, 4, 6, 5), (1, -1, 1, -1, -1, 1)


def machine(seed=7, legmap=LEGMAP, sign=SIGN, reset=0, hardened=False):
    """A cold machine lying at `land` (crank rad per leg, several turns off zero) with encoder offsets `abs0`, a CWorld
    wired as `legmap`; the app has no CONFIG yet. Returns (world, adapter, calib) with the turn counts the host would send."""
    rng = np.random.default_rng(seed)
    abs0, land = rng.uniform(-0.4, 0.4, 6), rng.uniform(-0.9, 0.5, 6)  # motor rad of encoder offset; crank rad
    ad = AppAdapter(0.0, reset=reset, hardened=hardened)
    w = (SettingsWorld if hardened else CWorld)(
        abs0, None, np.array(sign) * 16 * land, cold_clocks(seed), fw=ad, addr=legmap
    )
    want = land + np.array(sign) * abs0 / 16  # what the encoders say the crank is
    turns = tuple(int(k) for k in np.floor(want / TURN))
    return w, ad, Calib(legmap, sign, turns, (0.0,) * 6), want


def go(w, seconds):
    for _ in range(int(seconds / w.p.dt)):
        w.step()


def test_nothing_boots_until_the_host_says_which_address_is_which_leg():
    w, ad, calib, _ = machine()
    go(w, 0.2)
    assert w.wlog == [] and ad.state == "booting" and ad.cfg_crc == 0
    assert ad.statuses > 150  # (the STATUS stream runs anyway: the host sees "booting", cfg 0)
    r = ad.config(w.p.t, calib)
    assert r.ok and ad.cfg_crc == calib.config().crc
    go(w, 1.2)
    assert ad.state == "off" and ad.count(12) == 63 and w.wlog


def stream(w, ad, q_of_s, seconds):
    """The host's frames every 1.25 ms for `seconds`: q_of_s(seconds since the first) is what each carries."""
    t0 = w.p.t
    for k in range(int(seconds / 1.25e-3)):
        t = t0 + k * 1.25e-3
        while w.p.t < t:
            w.step()
        ad.usb(w.p.t, q_of_s(w.p.t - t0), w.p.t)


def test_the_boot_finds_each_crank_from_the_hosts_turn_counts_and_signs():
    w, ad, calib, want = machine()
    ad.config(w.p.t, calib)
    go(w, 1.5)
    assert ad.state == "off"
    assert np.allclose(
        [ad.get(2, i) for i in range(6)], want, atol=2.5e-5, rtol=0
    )  # (a 14-bit encoder: 2.4e-5 crank rad a count)
    assert len(set(calib.turns)) > 2


def test_each_leg_is_sent_to_its_own_address_on_the_bus_that_address_is_wired_to():
    w, ad, calib, _ = machine()
    ad.config(w.p.t, calib)
    go(w, 1.5)
    assert {a for _, a, _ in w.sent} == set(LEGMAP) and all(b == (a - 1) // 3 for b, a, _ in w.sent)


def test_a_permuted_wiring_and_mirrored_legs_run_end_to_end():
    w, ad, calib, want = machine()
    ad.config(w.p.t, calib)
    go(w, 1.5)
    th0 = w.p.theta.copy()
    assert ad.power(w.p.t, 0)
    stream(w, ad, lambda s: want, 0.3)
    assert ad.state == "on", ad.status(w.p.t)["fault"]
    stream(w, ad, lambda s: want + 0.05 * min(1.0, s / 0.25), 1.0)  # a gentle ramp of every crank by +0.05 rad
    assert ad.state == "on", ad.status(w.p.t)["fault"]
    moved = w.p.theta - th0
    assert np.all(np.sign(moved) == np.array(SIGN)), (moved, SIGN)  # +q turns each motor the way its sign says
    assert np.allclose(moved, np.array(SIGN) * 16 * 0.05, atol=0.1), moved  # and it got there


@pytest.mark.parametrize(
    ("bad", "why"),
    [
        (Calib((1, 1, 3, 4, 5, 6), (1,) * 6, (0,) * 6, (0.0,) * 6), "addresses must be 1-6, each once"),
        (Calib((1, 2, 3, 4, 5, 7), (1,) * 6, (0,) * 6, (0.0,) * 6), "addresses must be 1-6, each once"),
        (Calib((1, 2, 3, 4, 5, 6), (1, 1, 1, 1, 1, 2), (0,) * 6, (0.0,) * 6), "a sign is +1 or -1"),
        (Calib((1, 2, 3, 4, 5, 6), (1,) * 6, (0, 0, 0, 0, 0, 41), (0.0,) * 6), "a turn count is within +-40"),
    ],
)
def test_a_config_that_cannot_be_the_wiring_is_refused_with_the_reason(bad, why):
    ad = AppAdapter(0.0)
    r = ad.config(0.0, bad)
    assert not r.ok and r.text == f"config: {why}" and ad.cfg_crc == 0 and ad.state == "booting"


def test_a_repeat_changes_nothing_a_change_is_taken_only_while_off():
    w, ad, calib, want = machine()
    ad.config(w.p.t, calib)
    go(w, 1.5)
    assert ad.config(w.p.t, calib).ok and ad.state == "off" and ad.count(12) == 63  # again: the same wiring, no re-boot
    other = Calib(calib.legmap, calib.sign, tuple(k + 1 for k in calib.turns), calib.zero)
    assert ad.config(w.p.t, other).ok and ad.cfg_crc == other.config().crc and ad.state == "booting"
    go(w, 1.5)
    # #524 (fw_config.c): a CONFIG that changes only the turn counts, taken while off, keeps every leg's known angle: the new turns are
    # the window for a boot without a reference, not a relabel of a leg that has one. (This line expected `want + TURN` before #524.)
    assert ad.state == "off" and np.allclose([ad.get(2, i) for i in range(6)], want, atol=2.5e-5, rtol=0)
    assert ad.power(w.p.t, 0)
    go(w, 0.3)
    r = ad.config(w.p.t, calib)
    assert not r.ok and "not off" in r.text and ad.cfg_crc == other.config().crc


@pytest.mark.parametrize("reset", [0, 1, 2, 3, 4])
def test_the_reset_flag_decides_nothing_disabled_drives_boot_to_off_whatever_reset_it_was(reset):
    w, ad, calib, _ = machine(reset=reset, hardened=True)
    ad.config(w.p.t, calib)
    go(w, 1.5)
    assert ad.state == "off" and ad.count(12) == 63 and heard(ad).qok == 0x3F
    assert ("reset" in ad.console()) == (reset != 0)  # the console says why it came up, nothing else


def test_a_drive_found_enabled_is_held_not_written_or_zeroed_and_the_boot_ends_in_fault():
    w, ad, calib, _ = machine(hardened=True)
    w.p.drives[1].found_enabled(w.p.theta[1])  # the G474 reset under a running machine: leg 1's drive still enabled
    ad.config(w.p.t, calib)
    go(w, 1.5)
    st = ad.status(w.p.t)
    assert ad.state == "fault" and "legs [1]: enabled at power-up" in st["fault"] and ad.count(12) == 63
    assert heard(ad).qok == 0x3F & ~(1 << 1)  # leg 1's q is relative to the power-up pose: not a crank angle
    s = heard(ad).status
    assert (
        np.isnan(s.q[1]) and np.isnan(s.t[1]) and np.isfinite(np.delete(s.q, 1)).all()
    )  # and the wire says so: no pose, not a number
    sent = [(a, c) for _, a, c in w.sent if a == LEGMAP[1]]
    assert cast(SettingsWorld, w).writes[1] == 0 and not {0x92, 0x8C, 0x82, 0x83, 0x95, 0x4A} & {
        c for _, c in sent
    }  # nothing written to it
    assert not [
        e for e in w.log if e[2] == "f5"
    ]  # no F5 to any drive: leg 1's command coordinates are unknown (servo42d-model §5), the others are off
    assert [e for e in w.log if e[1] == 1 and e[2] == "f7"]  # leg 1 braked to rest where it stands
    assert not ad.power(w.p.t, 0)  # Enable: refused in fault
    assert ad.power(w.p.t, 1)  # Release: taken at once, whatever the pose (#678)
    go(w, 1.0)
    assert ad.state == "off" and not w.p.drives[1].enabled
    assert not ad.power(w.p.t, 0) and "have no crank angle" in ad.err  # and still no Enable: leg 1 has no q


def test_a_config_is_taken_only_while_booting_or_off_the_same_one_too():
    w, ad, calib, want = machine()
    assert ad.config(w.p.t, calib).ok  # booting (waiting for it)
    go(w, 0.01)
    assert ad.state == "booting" and ad.config(w.p.t, calib).ok  # booting (under way): the same wiring again
    go(w, 1.5)
    assert ad.state == "off"
    assert ad.power(w.p.t, 0)
    stream(w, ad, lambda s: want, 0.4)
    assert ad.state == "on"
    for _ in range(2):  # on: no, not even the wiring it already has
        r = ad.config(w.p.t, calib)
        assert not r.ok and "not off or booting" in r.text and ad.cfg_crc == calib.config().crc
    assert ad.power(w.p.t, 2)
    go(w, 0.3)
    assert ad.state == "stopped" and not ad.config(w.p.t, calib).ok
    assert ad.power(w.p.t, 0)
    stream(w, ad, lambda s: want, 0.3)
    go(w, 0.4)  # the host goes silent: quiet and holding (#945), still on: no wiring now either
    assert ad.state == "on" and not ad.status(w.p.t)["fault"]
    assert not ad.config(w.p.t, calib).ok and ad.cfg_crc == calib.config().crc


def test_status_goes_up_at_800_hz_in_every_state_the_tiers_only_govern_the_can_traffic():
    w, ad, calib, want = machine()

    def rate(seconds, host=False):
        n0 = ad.statuses
        stream(w, ad, lambda s: want, seconds) if host else go(w, seconds)
        return (ad.statuses - n0) / seconds

    seen = {"booting (no config)": rate(0.5)}
    ad.config(w.p.t, calib)
    seen["booting"] = rate(0.4)
    go(w, 1.0)
    seen["off"] = rate(0.5)
    ad.power(w.p.t, 0)
    seen["on"] = rate(1.0, host=True)
    ad.power(w.p.t, 2)
    seen["stopped"] = rate(0.5)
    ad.power(w.p.t, 0)
    stream(w, ad, lambda s: want, 0.3)
    seen["on, host quiet"] = rate(0.5)
    assert ad.state == "on"
    assert all(790 <= v <= 810 for v in seen.values()), seen


def heard(ad) -> wire.StatusMsg:
    assert ad.last_msg is not None
    return ad.last_msg


def test_status_tgt_and_ack_are_the_hosts_proof_that_it_is_heard():
    w, ad, calib, want = machine()
    assert ad.config(w.p.t, calib).ok
    go(w, 1.5)
    s = heard(ad)
    assert (s.tgt, s.ack) == (0, ad.n_seq)  # the CONFIG's seq
    assert not ad.power(w.p.t, 2)  # stop while off: refused, and still processed
    go(w, 0.01)
    assert heard(ad).ack == ad.n_seq and heard(ad).tgt == 0
    for k in range(5):
        ad.usb(w.p.t, want, w.p.t + k * 1e-3)
    go(w, 0.01)
    assert heard(ad).tgt == 5 and heard(ad).ack == ad.n_seq
    ad.rx(w.p.t, b"\x01\x02\x03 not a frame \x00")  # a bad frame is not an applied TARGET
    go(w, 0.005)
    assert heard(ad).tgt == 5
    for _ in range(65540):  # tgt wraps at 65536
        ad.usb(w.p.t, want, w.p.t)
    go(w, 0.01)
    assert heard(ad).tgt == (5 + 65540) & 0xFFFF == 9


def test_a_busy_usb_pipe_drops_a_status_never_a_reply():
    w, ad, calib, _ = machine()
    ad.config(w.p.t, calib)
    go(w, 0.5)
    sent, lost = ad.count(0), ad.count(1)
    ad.set_busy(True)
    go(w, 0.1)
    # (the first STATUS after the edge is taken and waits behind the busy endpoint, as usb_cdc.c status_at keeps one: every later one is dropped)
    assert ad.count(1) > lost + 50 and ad.count(0) == sent + 1
    r = ad.config(w.p.t, calib)
    assert r.ok  # (the reply got through the busy pipe)
    ad.set_busy(False)
    ad.last_status_seq = None  # (the gap is the point)
    go(w, 0.1)
    assert ad.count(0) > sent + 50 and ad.count(8) == 0


def test_a_drive_that_stops_answering_is_a_line_on_the_console_with_its_bus():
    w, ad, calib, _ = machine()
    ad.config(w.p.t, calib)
    go(w, 1.5)
    w.p.drives[3].mute = True  # leg 3: address 4, bus 1
    go(w, 0.6)
    lines = [ln for ln in ad.console().splitlines() if ln.startswith("X")]
    assert lines and all(re.fullmatch(r"X 1 \d+ 1", ln) for ln in lines), lines
    assert ad.state == "fault"
    assert wire.STATES[ad.status(w.p.t)["state"]] == "fault"


def test_health_frames_come_at_10_hz_and_their_counts_only_grow():
    """The per-leg health counters (stamp day 2026-11-27, firmware firmware app source HEALTH): one frame every 80 STATUS, a sequence with no gap,
    counts that never go down, and the decoder finds no bad frame among them."""
    w, ad, calib, _ = machine(seed=3, hardened=True)
    ad.config(w.p.t, calib)
    go(w, 1.5)  # configured, booted
    assert ad.power(w.p.t, 0)  # enable: the reads run
    ad.set_ec(1, 37, 5)  # the port's bus-1 error counters: the frames carry them (the mock's set values)
    t0, n0 = w.p.t, len(ad.health)
    while w.p.t < t0 + 2.0:
        w.step()
    h = ad.health[n0 - 1 :]  # (the frame before the window is the first pair's)
    assert 18 <= len(h) <= 22, len(h)  # 2 s at 10 Hz
    assert all((b.seq - a.seq) & 0xFFFF == 1 for a, b in pairwise(h))
    for a, b in pairwise(h):
        assert all(
            x <= y
            for x, y in zip(a.asks + a.misses + a.skips + a.slips, b.asks + b.misses + b.skips + b.slips, strict=True)
        )
    assert h[-1].asks[0] > 0 and h[-1].bad_crc == 0
    assert h[-1].tec == (0, 37) and h[-1].rec == (0, 5)
