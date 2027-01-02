"""At open: settle a pending re-zero a dead host left in the journal (host/cal/calstore.py begin/commit/abort), from what the G474 holds
(its config CRC, its reads), before anything may move the machine. Split from host/calrun/rezero.py (the operation itself).

    journal_crcs(store, calib)       the config CRC the pending operation was making: the handshake accepts it (no CONFIG overwrites it)
    reconcile(machine, store, calib) the operation committed, aborted, undone or held, by what the G474 holds"""

from __future__ import annotations

import time
from dataclasses import replace

import numpy as np

from host.calrun import zerocheck
from host.calrun.rezero import TOLERANCE
from host.calrun.zerojournal import hold_unknown, set_legs
from host.cal.calstore import CalStore, origin_of
from host.link.calmodel import Calib
from host.base.machines import QOK_ALL
from host.rules import zeros

RECONCILE = "host:reconcile"


def journal_crcs(store: CalStore, calib: Calib) -> frozenset[int]:
    """The config CRC a pending operation was making: the G474 may hold it (an ORIGIN whose file write never landed). The handshake takes
    it as it is, so no CONFIG overwrites it before reconcile decides; empty when nothing is pending."""
    pend = store.read().get("pending")
    new = _pending_calib(calib, pend) if pend else None
    return frozenset() if new is None else frozenset({new.config().crc})


def _valid(machine) -> bool:
    msg = machine.msg
    return msg is not None and msg.qok == QOK_ALL


def _note(log, **kw) -> None:
    if log is not None:
        log.add("cal_reconcile", **kw)


def _pending_calib(calib: Calib, pend: dict) -> Calib | None:
    """The calibration the pending operation was making (its `new`), or None when the journal does not say."""
    new = pend.get("new")
    return None if not new else replace(calib, turns=tuple(new["turns"]), zero=tuple(new["zero"]))


def reconcile(machine, store: CalStore, calib: Calib, log=None, wait: float = 1.0) -> Calib:
    """Settle a pending operation a dead host left in the journal, from what the G474 holds (its CRC, its reads). Run once at open, before
    Enable. -> the calibration to hold (the file's, or the one the G474 holds and the journal now records). Without a valid STATUS within
    `wait` link seconds, nothing is decided: `pending` stays and Enable is held."""
    pend = store.read().get("pending")
    if not pend:
        return calib
    oid = pend.get("id")
    ro = origin_of(
        "reconcile", verb="reconcile", settles=pend.get("origin")
    )  # (the write records what it settles: the journal's origin)
    clock = machine.clock
    now, sleep = (clock.now, clock.sleep) if clock is not None else (time.monotonic, time.sleep)
    end = now() + wait
    while not _valid(machine) and now() < end:
        sleep(0.01)
    if not _valid(machine):
        hold_unknown(machine, store, oid, "no valid status to tell what the G474 holds", RECONCILE, ro)
        _note(log, op=pend.get("op"), id=oid, branch="held")
        return calib
    cfg, new = machine.msg.cfg, _pending_calib(calib, pend)
    if cfg == calib.config().crc:  # the G474 holds the file's config: ORIGIN never landed, or was undone
        store.abort(
            oid,
            RECONCILE,
            "G474 holds the file's config: ORIGIN never landed or was undone",
            rolled_back=True,
            origin=ro,
        )
        _note(log, op=pend.get("op"), id=oid, branch="aborted")
        return calib
    if new is not None and cfg == new.config().crc:  # the G474 holds what the operation made: the file never got it
        legs = list(pend["legs"])
        if machine.adopt(new):
            read = machine.status().q + new.zero_error
            if np.all(np.abs(read - np.asarray(pend["want"], float))[legs] < TOLERANCE):
                doc = store.commit(
                    oid,
                    RECONCILE,
                    set_legs(legs, new, read - new.zero_error, camera=bool(pend.get("camera"))),
                    "reconcile rezero",
                    origin=ro,
                )
                out = replace(new, rev=doc["rev"])
                # a committed zero ends the turns-proven state before the machine takes it (host/rules/zeros.py)
                zeros.end_turns_proven(machine)
                machine.calib = out
                machine.zeros_unverified = zerocheck.flags(doc.get("zeros"))
                _note(log, op=pend.get("op"), id=oid, branch="committed", rev=doc["rev"])
                return out
            try:  # the legs do not read what the operation wanted: put the G474 back to the whole turns it read before (the journal's floor0)
                machine.origin({int(i): int(k) for i, k in pend["floor0"].items()}, origin={**ro, "verb": "rollback"})
            except Exception as e:  # noqa: BLE001 a failed undo is held (the outcome is unknown until reconcile)
                hold_unknown(machine, store, oid, f"reconcile could not undo ORIGIN ({e})", RECONCILE, ro)
                _note(log, op=pend.get("op"), id=oid, branch="unknown")
                return new
            # the zero write-back is outside origin's TurnsProof.writing bracket (host/rtclient/turnsproof.py): the end right before it is
            # what guards it (host/rules/zeros.py)
            zeros.end_turns_proven(machine)
            machine.calib = replace(
                machine.calib, zero=calib.zero
            )  # (the turns the G474 holds stay: its CRC is then the machine's)
            store.abort(
                oid, RECONCILE, "legs do not read the wanted angle after ORIGIN: undone", rolled_back=True, origin=ro
            )
            _note(log, op=pend.get("op"), id=oid, branch="undone")
            return machine.calib  # (the file's zero on the turns the G474 holds: the one calibration, the machine's)
    store.abort(
        oid, RECONCILE, "G474 reset: file authoritative", rolled_back=False, origin=ro
    )  # (another config: the file is the truth)
    _note(log, op=pend.get("op"), id=oid, branch="reset")
    return calib
