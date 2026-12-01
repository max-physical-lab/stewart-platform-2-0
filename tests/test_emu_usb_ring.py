"""The emulated G474's USB TX ring as the board's usb_cdc.c has it, frame by frame (firmware/g474/test/sim_app.c usb_write, set by
host/emu/emulator.py Emulator._ring): a STATUS (droppable) is refused while anything is in the ring, a REPLY is taken while it fits and
counted lost (up_lost) when it does not. Until 11-30 the emulator cut whole batches past the ring, REPLYs with the STATUS around them,
and let STATUS queue: on a hub at scale 1 a third of the power commands "got no reply" and lost the link."""

from host.link import wire
from host.emu.applib import AppC
from host.link.wiremsg import PowerCmd

UP_LOST = 8  # sim_app.c sa_get: the non-droppable writes refused


def _kinds(app):
    return [type(m).__name__ for m in app.messages()]


def test_a_busy_ring_refuses_the_status_and_takes_the_reply():
    app = AppC(0.0)
    app.run(0.05)
    app.up_bytes()
    app.set_busy(True)
    app.rx(0.051, wire.encode(PowerCmd(7, "stop")))
    app.run(0.1)
    msgs = app.messages()
    assert [(type(m).__name__, m.seq) for m in msgs] == [("Reply", 7)] and app.count(UP_LOST) == 0
    app.set_busy(False)
    app.run(0.15)
    assert "StatusMsg" in _kinds(app)


def test_a_reply_the_ring_cannot_hold_is_the_firmwares_counted_loss():
    app = AppC(0.0)
    app.run(0.05)
    app.up_bytes()
    app.set_room(0)
    app.rx(0.051, wire.encode(PowerCmd(8, "stop")))
    app.run(0.1)
    assert _kinds(app) == [] and app.count(UP_LOST) == 1
