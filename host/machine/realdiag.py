"""LOG! on the live link: the console's text read with the link's reader held (RealMachine.diag).

The G474 answers a console word with ASCII on the USB pipe that also carries its binary frames (STATUS about every 1 ms), so the text is
pulled out of the mixed bytes here. The bytes are cut at the frames' zero delimiters (COBS: a frame has none inside, and the text has none
at all). A chunk's text is the part before a suffix that decodes as a frame (wire.decode: COBS and CRC16); a frame is a suffix of its chunk,
since nothing but its own delimiter follows it. The text is then exactly the firmware's: fw_diag.c's lines, ending with "LOG end".
"""

from __future__ import annotations

from host.link import wire

LOG_WORD = b"LOG!\n"
END = b"LOG end\n"  # the last line fw_diag_log writes (firmware/g474/core/fw_diag.c)
WINDOW = 512  # bytes at a chunk's end where a frame can start (a frame is far shorter)


def text_of(raw: bytes) -> str:
    """The console text in a mixed stream of frames and text (the bytes as the pipe gave them), cut at the terminator: what follows "LOG end"
    is the frames the link carries on (a frame a read ends inside is neither a frame here nor text)."""
    out = bytearray()
    for chunk in raw.split(b"\x00"):
        out += _text_part(chunk)
    cut = out.find(END)
    if cut >= 0:
        del out[cut + len(END) :]
    return out.decode("ascii", "replace")


def _text_part(chunk: bytes) -> bytes:
    for i in range(
        max(0, len(chunk) - WINDOW), len(chunk)
    ):  # the smallest suffix that is a whole frame: what precedes it is text
        try:
            wire.decode(chunk[i:])
        except (wire.WireError, ValueError):
            continue
        return chunk[:i]
    return chunk


def done(raw: bytes) -> bool:
    """The terminator has come (the text is complete)."""
    return END in raw
