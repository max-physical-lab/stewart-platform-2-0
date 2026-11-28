"""The firmware's HEALTH frame says why the chip came up and how long it has been up (2026-11-28: a board that rebooted could not be told from
a drive supply that was cut): the cause is latched at boot, so a host that connects late still reads it, and the uptime counts from boot."""

from tests.test_g474c_app import go, machine

WATCHDOG, POWER = 3, 0  # firmware/g474/core/fw_app.h fw_reset: power, pin, software, watchdog, low-power


def test_every_health_frame_carries_the_reset_cause_the_chip_came_up_with():
    for cause in (POWER, WATCHDOG):
        w, ad, calib, _ = machine(seed=3, reset=cause, hardened=True)
        ad.config(w.p.t, calib)
        go(w, 1.0)
        assert ad.health and {h.reset for h in ad.health} == {cause}


def test_the_uptime_counts_from_boot_in_ms_and_only_grows():
    w, ad, calib, _ = machine(seed=3, hardened=True)
    ad.config(w.p.t, calib)
    go(w, 1.5)
    ups = [h.up_ms for h in ad.health]
    assert len(ups) >= 10 and all(b > a for a, b in zip(ups, ups[1:]))
    assert abs(ups[-1] - w.p.t * 1e3) < 200  # (the frame is up to a tenth of a second old)
