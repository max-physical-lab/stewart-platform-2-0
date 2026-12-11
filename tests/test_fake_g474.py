"""The scripted G474 (tests/fake_g474.py) answers a command whatever the pipe holds: a REPLY waits for the pty's room and a frame is never cut,
so a host that reads late gets every REPLY and a whole stream. Before the fix a full pty lost the REPLY to a CONFIG (the decoder took the cut
frame's tail for a header), which made test_config_reference's keeper case fail about 1 run in 30."""

import time

from host.link import wire
from tests.fake_g474 import FakeG474
from tests.test_config_reference import BASE, NEW


def test_a_reply_is_not_lost_behind_a_full_pipe():
    g = FakeG474(state="off", hz=400.0, cfg=BASE.config().crc)
    t = g.connect()
    try:
        time.sleep(0.5)  # the host does not read: the pty fills with STATUS frames
        t.write(wire.encode(NEW.config(1, NEW.home_crank())))
        time.sleep(0.1)  # still not reading when the G474 answers
        dec, got = wire.Decoder(), []
        end = time.monotonic() + 0.6
        while time.monotonic() < end:
            got += dec.feed(t.read(0.02))
        assert [(m.seq, m.ok) for m in got if isinstance(m, wire.Reply)] == [(1, True)]
        assert dec.bad == 0  # no cut frame: the stream stayed whole
    finally:
        t.close()
        g.close()
