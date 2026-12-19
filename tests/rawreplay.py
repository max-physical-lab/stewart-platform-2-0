"""Decode a raw link log's records with the wire codec, one decoder a direction: (t, dir, message). The surviving reader is
host/base/eventlog.py read_raw; the decoder is host/link/wire.py Decoder. The deleted host/link/linklog.py replay was this and nothing more."""

from __future__ import annotations

from pathlib import Path
from typing import Iterator

from host.base.eventlog import DOWN, UP, read_raw
from host.link import wire


def replay(base: str | Path) -> Iterator[tuple[float, int, object]]:
    decoders = {DOWN: wire.Decoder(), UP: wire.Decoder()}
    for t, direction, data in read_raw(base):
        for msg in decoders[direction].feed(data):
            yield t, direction, msg
