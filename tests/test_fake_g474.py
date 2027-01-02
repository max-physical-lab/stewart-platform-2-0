"""The scripted G474 (tests/fake_g474.py) answers a command whatever the pipe holds: a REPLY waits for the pty's room and a frame is never cut,
so a host that reads late gets every REPLY and a whole stream. Before the fix a full pty lost the REPLY to a CONFIG (the decoder took the cut
frame's tail for a header), which made test_config_reference's keeper case fail about 1 run in 30. And it refuses a POWER where the firmware does."""

import time

import pytest

from host.link import wire
from tests.fake_g474 import FakeG474
from tests.test_config_reference import BASE, NEW
from host.base.machines import STEWART


def test_a_reply_is_not_lost_behind_a_full_pipe():
    g = FakeG474(state="off", hz=400.0, cfg=BASE.config().crc)
    t = g.connect()
    try:
        time.sleep(0.5)  # the host does not read: the pty fills with STATUS frames
        t.write(wire.encode(NEW.config(1, NEW.home_crank()), STEWART))
        time.sleep(0.1)  # still not reading when the G474 answers
        dec, got = wire.Decoder(STEWART), []
        end = time.monotonic() + 0.6
        while time.monotonic() < end:
            got += dec.feed(t.read(0.02))
        assert [(m.seq, m.ok) for m in got if isinstance(m, wire.Reply)] == [(1, True)]
        assert dec.bad == 0  # no cut frame: the stream stayed whole
    finally:
        t.close()
        g.close()


@pytest.mark.parametrize(
    ("made", "action", "leg", "refusal"),
    [
        (dict(state="off"), "enable", None, ""),
        (dict(state="off", qok=0x2F), "enable", None, "no crank angle"),
        (dict(state="fault"), "enable", None, ""),  # (a fault resumes where the plate stands, #953)
        (dict(state="off"), "inject", None, "not while off"),
        (dict(state="fault", supply_on=False), "release", None, "the motor supply is off"),
        (dict(state="fault", supply_on=False), "stop", None, ""),
        (dict(state="off"), "stop", None, "not while off"),
        (dict(state="booting", adopted=True), "stop", None, ""),
        (dict(state="on"), "clear", None, "not while on"),
        (dict(state="fault"), "clear", None, "no drive is tripped"),
        (dict(state="on", qok=0), "reboot", 2, "off or fault only"),
        (dict(state="off"), "reboot", 2, "crank angle is known"),
        (dict(state="off", qok=0x3B), "reboot", 2, ""),
    ],
)
def test_a_power_command_is_answered_as_the_firmware_answers_it(made, action, leg, refusal):
    """The fake took each of the refused ones (#847), so a host that sent it passed here and was refused by the board."""
    g = FakeG474(**made)
    t = g.connect()
    try:
        t.write(wire.encode(wire.PowerCmd(7, action, leg), STEWART))
        dec, got, end = wire.Decoder(STEWART), [], time.monotonic() + 2.0
        while not got and time.monotonic() < end:
            got = [m for m in dec.feed(t.read(0.02)) if isinstance(m, wire.Reply)]
        assert [(m.seq, m.ok) for m in got] == [(7, not refusal)] and refusal in got[0].text
    finally:
        t.close()
        g.close()
