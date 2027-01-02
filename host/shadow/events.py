"""The link's records as typed events, from a raw log (host/base/rawread.py read_raw). One wire.Decoder a direction, as
linklog.replay: a frame cut across two records is decoded once, whole. Not events here: HEALTH (a diagnostic sample), the ESP tunnel's frames
(AUX, AUXLINE: the ESP's lines, not the machine's), FDIAG (a report of what a drive answered) and the fan and the lamp (FAN, FANSTATE, LIGHT, LIGHTSTATE: the simulated machine has neither, and they move no drive or
crank) and a MOTION (it ends a host-silence hold, SC3 #1199). The motor supply (MPWR, MPWRSTATE) is an event: its OFF unpowers the drives. Times are the link clock's (the record's stamp: when the
bytes were written or read)."""

from __future__ import annotations

from collections.abc import Iterator
from dataclasses import dataclass
from pathlib import Path

import numpy as np

from core import paths
from host.link import wire
from host.base.eventlog import DOWN, UP
from host.base.rawread import segments
from host.base.machines import STEWART


@dataclass(frozen=True)
class Target:  # down: crank angles for host time `tag`
    t_rx: float
    tag: float
    q: np.ndarray


@dataclass(frozen=True)
class Power:  # down: a power command (reboot: `leg`)
    t: float
    seq: int
    action: str
    leg: int | None


@dataclass(frozen=True)
class Reply:  # up: the G474's answer to a command `seq`
    t: float
    seq: int
    ok: bool
    text: str


@dataclass(frozen=True)
class Origin:  # down: set whole crank turns
    t: float
    seq: int
    turns: tuple


@dataclass(frozen=True)
class Config:  # down: the configuration, by its CRC
    t: float
    seq: int
    crc: int


@dataclass(frozen=True)
class Supply:  # down: the motor supply's switch (level: wire MPWR on, off, or query); answered by a SupplyState
    t: float
    seq: int
    level: int


@dataclass(frozen=True)
class SupplyState:  # up: the motor supply as the G474 has it (on; ms since it last changed; the off-dwell left)
    t: float
    seq: int
    on: bool
    ms: int
    dwell_ms: int


@dataclass(frozen=True)
class Status:  # up: the machine's state and each leg's reading (stamp: G474 s of each read)
    t_rx: float
    seq: int
    now: float
    stamp: np.ndarray
    q: np.ndarray
    qok: int
    state: str
    drives: tuple
    fault: str | None
    off: float


Event = Target | Power | Reply | Origin | Config | Supply | SupplyState | Status


def event(t: float, msg) -> Event | None:
    """One decoded frame as an event; None for what the shadow does not use (HEALTH; FDIAG; AUX and AUXLINE: the ESP's lines, not the machine's; FAN, FANSTATE, LIGHT, LIGHTSTATE; MOTION)."""
    if isinstance(msg, wire.Target):
        return Target(t, float(msg.tag), np.asarray(msg.q, float))
    if isinstance(msg, wire.StatusMsg):
        s = msg.status
        return Status(
            t,
            msg.seq,
            float(s.now),
            np.asarray(s.t, float),
            np.asarray(s.q, float),
            msg.qok,
            s.state,
            tuple(s.drives),
            s.fault,
            float(s.off),
        )
    if isinstance(msg, wire.PowerCmd):
        return Power(t, msg.seq, msg.action, msg.leg)
    if isinstance(msg, wire.Reply):
        return Reply(t, msg.seq, bool(msg.ok), msg.text)
    if isinstance(msg, wire.OriginCmd):
        return Origin(t, msg.seq, tuple(msg.turns))
    if isinstance(msg, wire.ConfigCmd):
        return Config(t, msg.seq, msg.crc)
    if isinstance(msg, wire.MpwrCmd):
        return Supply(t, msg.seq, msg.level)
    if isinstance(msg, wire.MpwrState):
        return SupplyState(t, msg.seq, msg.on, msg.ms, msg.dwell_ms)
    return None


class Events:
    """Records (t, direction, bytes) → events in record order; the decoders keep a frame cut across records."""

    def __init__(self):
        self.dec = {DOWN: wire.Decoder(STEWART), UP: wire.Decoder(STEWART)}

    def feed(self, records) -> list[Event]:
        return list(self.iter_events(records))

    def iter_events(self, records) -> Iterator[Event]:
        """Decode on demand, retaining only the incomplete frames between records."""
        for t, direction, data in records:
            for msg in self.dec[direction].feed(data):
                if (e := event(t, msg)) is not None:
                    yield e

    @property
    def bad(self) -> int:
        """Frames that did not parse, both directions."""
        return self.dec[DOWN].bad + self.dec[UP].bad


def raw_base(given: str) -> str:
    """The raw log's base from what was named: the base itself, the event log it sits beside (`link-….jsonl` -> `link-….jsonl.raw`), or
    either as a catalog id (under the state dir). No segment on either disk is SystemExit: a reading of nothing would look as if the
    machine had done nothing (#1048)."""
    roots = [Path(given)] + ([] if Path(given).is_absolute() else [paths.state_dir() / given])
    for named in roots:
        for base in (str(named), f"{named}.raw"):
            if segments(base):
                return base
    raise SystemExit(
        f"{given}: no raw segments (<base>.<n>[.gz]) here, at {given}.raw, or under the state dir {paths.state_dir()}"
    )
