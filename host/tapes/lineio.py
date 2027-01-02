"""The one line iterator of a Stewart tape (hwc.tape.lines with this machine's layout).

uv run python -m host.tapes.lineio SRC DST.mcap    a tape rewritten as MCAP (SRC is read, never changed; an existing DST is refused)"""

from __future__ import annotations

from functools import partial

from hwc.tape import lines as _lines

from host.tapes.mcaptape import LAYOUT

lines = partial(_lines.lines, LAYOUT)  # (path): the tape's lines as dicts, whatever file holds it
convert = partial(_lines.convert, LAYOUT)  # (source, dest)

if __name__ == "__main__":
    _lines.main(LAYOUT)
