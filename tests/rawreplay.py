"""Decode a raw link log's records with the wire codec, one decoder a direction: (t, dir, message). The surviving reader is
host/base/rawread.py read_raw; the decoder is host/link/wire.py Decoder."""

from __future__ import annotations

from pathlib import Path
from typing import Iterator

from host.base.eventlog import DOWN, UP
from host.base.rawread import read_raw
from host.link import wire
from host.base.machines import STEWART


def replay(base: str | Path) -> Iterator[tuple[float, int, object]]:
    decoders = {DOWN: wire.Decoder(STEWART), UP: wire.Decoder(STEWART)}
    for t, direction, data in read_raw(base):
        for msg in decoders[direction].feed(data):
            yield t, direction, msg
