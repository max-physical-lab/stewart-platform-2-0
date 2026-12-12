"""The console text pulled out of a live pipe's mixed bytes (host/machine/realdiag.py): the G474's frames and its LOG! text come down one USB pipe,
and the text must come out exactly, frames removed. The bytes are the emulated core's own (host/emu/applib.py AppC), not made up."""

import pytest

from host.machine import realdiag
from host.emu.applib import AppC
from host.link.fwdiag import parse_log


def mixed_stream(reset: int = 3, ticks: int = 40) -> tuple[bytes, str]:
    """(the pipe's bytes: STATUS frames, then the LOG! answer among them, not drained), and the answer's text as the core wrote it."""
    app = AppC(0.0, reset=reset)
    for k in range(ticks):  # the core's own STATUS frames: several, each a COBS frame with its zero
        app.run(0.005 * k)
    app.rx(0.2, b"LOG!\n")
    raw = app.up_bytes()
    text = raw[raw.rindex(b"N |reset=") :].decode("ascii")  # (the boot note is empty on the emulator)
    return raw, text


def test_text_comes_out_of_a_stream_of_frames_exactly():
    raw, text = mixed_stream()
    assert b"\x00" in raw  # frames are in the stream
    got = realdiag.text_of(raw)
    assert got == text  # the text, byte for byte
    assert realdiag.done(raw) and parse_log(got)["complete"]
    assert parse_log(got)["reset"] == 3


def test_a_stream_of_frames_alone_has_no_text():
    app = AppC(0.0, reset=0)
    for k in range(20):
        app.run(0.005 * k)
    assert realdiag.text_of(app.up_bytes()) == ""


def test_text_alone_is_text():
    app = AppC(0.0, reset=0)
    app.up_bytes()
    app.rx(0.0, b"LOG!\n")
    text = app.up_bytes().decode("ascii")
    assert realdiag.text_of(text.encode()) == text
    assert realdiag.done(text.encode())


def test_not_done_until_the_terminator():
    assert not realdiag.done(b"N x|reset=0\nM \nP tick n=0")


def test_a_frame_between_two_pieces_of_the_text_is_taken_out_and_the_text_joins():
    """The board writes LOG! in 128-byte pieces, and the G474's frames go out between them: a frame can split a line."""
    app = AppC(0.0, reset=3)
    app.up_bytes()
    app.rx(0.0, b"LOG!\n")
    text = app.up_bytes()
    app.up_bytes()
    for k in range(6):
        app.run(0.005 * k)
    frames = app.up_bytes()
    assert frames and b"\x00" in frames
    split = 128
    raw = text[:split] + frames + text[split:]
    assert realdiag.text_of(raw) == text.decode("ascii")


def test_bytes_after_the_terminator_are_not_text():
    """The G474's STATUS frames go on after "LOG end"; a read can end inside one, and that cut frame is neither a frame nor the text (#518)."""
    app = AppC(0.0, reset=3)
    app.up_bytes()
    app.rx(0.0, b"LOG!\n")
    text = app.up_bytes()
    for k in range(6):
        app.run(0.005 * k)
    frames = app.up_bytes()
    assert frames and b"\x00" in frames
    raw = text + frames[: len(frames) - 7]  # the last frame's final bytes are still on the wire
    assert realdiag.text_of(raw) == text.decode("ascii")
    assert realdiag.text_of(raw).endswith(realdiag.END.decode("ascii"))


def test_the_interrupt_costs_are_parsed_from_the_i_line():
    """#796/#632: LOG!'s I line (what FDCAN1, FDCAN2 and USB cost, hal_isr.h) is in the parse, and the legs after it still are."""
    _, text = mixed_stream()
    got = parse_log(text)
    assert set(got["isr"]) == {"can1", "can2", "usb"} and set(got["isr"]["can1"]) == {"n", "avg", "max", "sum_k"}
    assert len(got["legs"]) == 6 and got["complete"]  # (the emulator has no handlers: its counts read 0)
    with pytest.raises(ValueError, match="I line"):
        parse_log(text.replace("\nI can1 ", "\nI can1 x "))
