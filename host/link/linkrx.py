"""The real link's receive handlers: what a LinkCore does with a frame that is not a STATUS (host/link/linkcore.py `on_frame` dispatches here).

A REPLY wakes the command that waits for it (or is logged when nobody waits), a HEALTH is kept and watched, an ESP line is kept and counted.
They act on the LinkCore's own state under its `cond` and counters; the split is by responsibility (the frame layer: linkcore.py; its
receivers: here)."""

from __future__ import annotations

from typing import TYPE_CHECKING

from . import wire
from host.base.linkvocab import aux_lost

if TYPE_CHECKING:
    from .linkcore import LinkCore


def on_other(core: LinkCore, m, now: float) -> None:
    """A frame that is not a STATUS: a REPLY, a HEALTH, an ESP line (anything else the G474 does not send: dropped)."""
    if isinstance(m, wire.Answer):
        on_reply(core, m)
    elif isinstance(m, wire.AuxLine):
        on_aux(core, m, now)
    elif isinstance(m, wire.HealthMsg):
        with core.cond:
            core.health_rx.append((now, m))
            if m.quiet is not None:
                on_quiet(core, m.quiet)
        core.watch.on_health(now, m)
        crc_witness(core, m)


def on_quiet(core: LinkCore, quiet: tuple[int, int, int]) -> None:
    """HEALTH's host-silence tail (begun, quiet now 0/1, longest ms): the hold it says is live, by its count, or none (SC3, #1199). TARGETs
    written into a hold the host had not heard of yet were refused, not unheard: they leave the deaf check (`check_heard`). Under `cond`."""
    begun, now, _ = quiet
    held = begun if now == 1 else None
    if held is not None and core.held is None:
        with core._stats_lock:
            core.sent_times.clear()
    core.held = held


def on_aux(core: LinkCore, m: wire.AuxLine, now: float) -> None:
    """A line from the ESP32-C3 (host/machine/espaux.py reads them); a jump in the G474's count is lines its USB could not take."""
    with core.cond:
        if lost := aux_lost(core.aux_seq, m.seq):
            core._count("aux_lost", lost)
        core.aux_seq = m.seq
        core.aux_rx.append((now, m))
        core.cond.notify_all()
    if (hear := core.on_aux) is not None:
        hear(now, m, lost)


def on_reply(core: LinkCore, m: wire.Answer) -> None:
    with core.cond:
        if m.seq in core.waiting:
            core.replies[m.seq] = m
            core.cond.notify_all()
            return
    if isinstance(m, wire.LightState):  # (the answer to a LIGHT whose asker gave up)
        core.log.add("light_unclaimed", seq=m.seq, level=m.level)
    elif isinstance(m, wire.FanState):  # (the answer to a FAN whose asker gave up)
        core.log.add("fan_unclaimed", seq=m.seq, level=m.level, duty=m.duty)
    elif isinstance(m, wire.MpwrState):  # (the answer to an MPWR whose asker gave up: the switch is still what it says)
        core.log.add("mpwr_unclaimed", seq=m.seq, on=m.on, ms=m.ms)
    elif m.seq == core.cfg_seq:  # the answer to a CONFIG nobody waits for (the runtime resend)
        core.cfg_note = "" if m.ok else m.text
        core.log.add("config_reply", seq=m.seq, ok=m.ok, text=m.text)
    else:
        core.log.add(
            "reply_unclaimed", seq=m.seq, ok=m.ok, text=m.text
        )  # (a late answer to a command that timed out, …)


def crc_witness(core: LinkCore, m: wire.HealthMsg) -> None:
    """X47b: the G474 rejected `bad_crc - last` of our frames since the last health frame (10 Hz): corroboration, logged in the
    round-trip counters, never a shift of the TARGET pairing (host/link/rtt.py). A counter that went back is a G474 reset."""
    last = core._bad_crc
    core._bad_crc = m.bad_crc
    if last is not None and m.bad_crc > last:
        core.rtt.crc_seen(m.bad_crc - last)
        fields = core.rtt.fields()
        with core._stats_lock:
            core.stats.update(fields)
