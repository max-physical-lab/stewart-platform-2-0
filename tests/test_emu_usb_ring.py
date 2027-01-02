"""The emulated G474's USB TX ring as the board's usb_cdc.c has it, frame by frame (hwc/motor/emu/c/sim_app.c usb_write, set by
host/emu/emulator.py Emulator._ring): a STATUS (droppable) waits behind a busy endpoint, one at a time, a REPLY is taken while it fits and
counted lost (up_lost) when it does not. Until 11-30 the emulator cut whole batches past the ring, REPLYs with the STATUS around them,
and let STATUS queue: on a hub at scale 1 a third of the power commands "got no reply" and lost the link."""

from hwc.motor import wire
from host.emu.corebuild import BUILD
from hwc.motor.emu.app import AppC
from hwc.motor.emu.emulator import whole_frames
from hwc.motor.linkvocab import PowerCmd
from host.base.machines import STEWART

UP_LOST = 8  # sim_app.c sa_get: the non-droppable writes refused


def _kinds(app):
    return [type(m).__name__ for m in app.messages()]


def test_a_busy_endpoint_holds_one_status_and_takes_every_reply():
    """One STATUS waits behind a transfer in flight (it is a transfer late, not stale); the next is refused until the endpoint
    takes it. Until 12-04 every STATUS was refused while anything was in flight: the ESP's 1 kHz lines cost the host 9% of them."""
    app = AppC(BUILD, 0.0)
    app.run(0.05)
    app.up_bytes()
    app.set_busy(True)
    app.rx(0.051, wire.encode(PowerCmd(7, "stop"), STEWART))
    app.run(0.1)
    assert sorted(_kinds(app)) == ["Reply", "StatusMsg"] and app.count(UP_LOST) == 0
    app.run(0.15)
    assert _kinds(app) == []  # still busy: the one taken waits
    app.set_busy(False)
    seen = []
    for k in range(1, 41):  # the emulator takes the bytes each pass (Emulator._ring)
        app.run(0.15 + k * 0.00125)
        seen += _kinds(app)
    assert seen.count("StatusMsg") >= 39


def test_a_reply_the_ring_cannot_hold_is_the_firmwares_counted_loss():
    app = AppC(BUILD, 0.0)
    app.run(0.05)
    app.up_bytes()
    app.set_room(0)
    app.rx(0.051, wire.encode(PowerCmd(8, "stop"), STEWART))
    app.run(0.1)
    assert _kinds(app) == [] and app.count(UP_LOST) == 1


def test_before_a_host_has_written_the_pty_gets_whole_frames_or_none():
    """A frame cut at the room's edge stayed half in the host's decoder and swallowed the REPLY to its CONFIG, the next bytes (#716)."""
    two = wire.encode(PowerCmd(1, "stop"), STEWART) + wire.encode(PowerCmd(2, "stop"), STEWART)
    first = two.index(0) + 1
    assert whole_frames(two, len(two)) == two
    assert whole_frames(two, len(two) - 1) == two[:first]  # (the second lacks one byte of room)
    assert whole_frames(two, first - 1) == b"" and whole_frames(two, 0) == b""
