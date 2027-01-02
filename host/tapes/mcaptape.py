"""Stewart's tapes as MCAP files (hwc.tape.mcap): its sources (host/tapes/sources.py), its profile, and the run's pinned inputs attached with
the header (host/tapes/pins.py)."""

from __future__ import annotations

from functools import partial

from hwc.tape import mcap

from host.tapes import pins
from host.tapes import sources as src

PROFILE = "sp2.tape"  # the container's profile; the tape's schema version rides in the /env message (the header line's `schema`)
LAYOUT = mcap.Layout(
    PROFILE, "sp2 host.tapes.mcaptape", "sp2", src.TICKS, src.EVENT_SOURCES, attach=pins.found, media=pins.MEDIA
)
Stream = partial(mcap.Stream, LAYOUT)  # (raw, chunk_size=...): tape lines into a file as they come
write = partial(mcap.write, LAYOUT)  # (path, lines): one file, committed atomically
lines = partial(mcap.lines, LAYOUT)  # (path): the line dicts of a file, a cut one up to the cut
