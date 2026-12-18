"""Replay of a raw link log (host/base/eventlog.py `read_raw`): the records decoded with the wire codec, one decoder a direction,
into (t, dir, message).
"""

from __future__ import annotations

from pathlib import Path
from typing import Iterator

from host.base.eventlog import DOWN, UP, read_raw

from . import wire


def replay(base: str | Path) -> Iterator[tuple[float, int, object]]:
    decoders = {DOWN: wire.Decoder(), UP: wire.Decoder()}
    for t, direction, data in read_raw(base):
        for msg in decoders[direction].feed(data):
            yield t, direction, msg
