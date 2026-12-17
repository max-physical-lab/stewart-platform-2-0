"""The dark start's premise (#512, docs/hardware/controller-g474.md, the CONFIG rule): a G474 that boots with its motor supply off holds no
config (cfg 0) and no drive is powered, so no wiring is under power and the host may give it one while it boots. Anything else it holds is a
wiring the G474 has: the handshake refuses it as before, and a runtime resend leaves it alone (the Q2 rule). Each case here is one side of that
premise; the mutants that break it are named in the commit that adds this file."""

import time

import pytest

from host.link.calmodel import IDENTITY
from host.base.linkvocab import LinkError
from tests.fake_g474 import FakeG474
from tests.linkkit import IDENTITY_CRC, machine

OTHER = 0x1234  # a config the G474 holds that is not ours and not 0 (a wiring it was given before)


@pytest.mark.parametrize(
    ("state", "cfg", "supply_on", "accepted"),
    [
        (
            "fault",
            0,
            False,
            True,
        ),  # the dark start: no config, switch off, no drive on: the host gives it one (the boot waits for it)
        (
            "fault",
            0,
            True,
            False,
        ),  # no config with the switch ON: a fault the host never caused, not a dark start: refused
        (
            "fault",
            OTHER,
            False,
            False,
        ),  # a wiring it holds, even with the switch off: refused (the premise needs cfg 0)
        ("fault", OTHER, True, False),  # a wiring it holds under power: refused
    ],
)
def test_the_handshake_takes_a_dark_unconfigured_core_and_refuses_any_other(state, cfg, supply_on, accepted):
    fake = FakeG474(state=state, cfg=cfg, supply_on=supply_on)
    m = machine(fake, calib=IDENTITY)
    try:
        if accepted:
            m.open()
            assert m.status().state == "fault" and m.lost is None
        else:
            with pytest.raises(LinkError):
                m.open()
    finally:
        m.close()
        fake.close()


def test_a_switch_on_core_with_no_config_that_reports_its_drives_off_is_refused():
    """The MPWR query is the only evidence of power when every drive reports off: a core with cfg 0, fault and the switch ON is not a dark start
    (with the query dropped, the drives' report alone accepts it)."""
    fake = FakeG474(state="fault", cfg=0, supply_on=True, drives_off=True)
    m = machine(fake, calib=IDENTITY)
    try:
        with pytest.raises(LinkError):
            m.open()
    finally:
        m.close()
        fake.close()


def _open_ours():
    fake = FakeG474(state="off", cfg=IDENTITY_CRC)
    m = machine(fake, calib=IDENTITY)
    m.open()
    return fake, m


def _configs_within(fake, seconds: float) -> int:
    """How many CONFIGs the G474 received within `seconds` of wall time (the supervision's resend runs on the reader thread)."""
    before = len(fake.configs)
    end = time.monotonic() + seconds
    while time.monotonic() < end:
        time.sleep(0.02)
    return len(fake.configs) - before


def test_a_core_that_reset_with_drives_on_and_another_config_is_not_sent_ours():
    """Q2: a G474 booting with drives it found on and a wiring that is not ours is powered: the supervision does not send a CONFIG over it."""
    fake, m = _open_ours()
    try:
        fake.cfg, fake.state, fake.adopted = OTHER, "booting", True
        assert _configs_within(fake, 1.5) == 0
    finally:
        m.close()
        fake.close()


def test_a_dark_started_core_with_no_config_is_sent_ours_while_it_boots_even_with_drives_on():
    """The premise's other half: cfg 0 while booting with a drive reporting on is the power-up of a fresh drive, not a wiring: sent ours."""
    fake, m = _open_ours()
    try:
        fake.cfg, fake.state, fake.adopted = 0, "booting", True
        assert _configs_within(fake, 2.0) >= 1
    finally:
        m.close()
        fake.close()


def test_a_dark_start_says_the_firmwares_own_fault_not_a_note_about_power():
    """#592: a core that resets dark (fault, cfg 0, nothing powered) waits for the switch; its status keeps the firmware's fault text and the link
    sets no 'powered: ... not sent again' note (nothing is under power there), while a core that holds another config under power still gets it."""
    fake = FakeG474(state="fault", cfg=0, supply_on=False)
    fake.fault = "motor power off (power motor on brings it back)"
    m = machine(fake, calib=IDENTITY)
    try:
        m.open()
        time.sleep(0.5)  # (the supervision has looked at several STATUS)
        assert m.link.cfg_note == ""
        assert m.status().fault == fake.fault
    finally:
        m.close()
        fake.close()
    fake, m = _open_ours()
    try:
        fake.cfg, fake.state, fake.adopted = OTHER, "booting", True
        time.sleep(0.5)
        assert m.link.cfg_note.startswith("powered:")
    finally:
        m.close()
        fake.close()
