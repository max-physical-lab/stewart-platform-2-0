"""Sign-off: whether the real machine may run on a calibration file (pure dict functions; stdlib only, host.calib imported lazily).

The operator signs a calibration off in a terminal (host/calcli.py `signoff`; agents do not sign: docs/bringup.md). The record binds the
sign-off to the wiring it was made for: a hash of (legmap, sign) and, when bring-up measured the leg map, that step's seq. Changing turns,
zero or current_ma keeps it (a rezero, a trim or a current is not a re-wiring). A flat file (no steps, no leg_map, no signoff: the files
that predate the store) is `legacy`: its `meta.signed_off` decides until a store sign-off replaces it."""

from __future__ import annotations

import hashlib
import json
import os
import socket
from dataclasses import dataclass
from pathlib import Path

from . import calhist
from .calstore import CalStore

BASES = ("legmap-step", "operator")  # legmap-step: bring-up measured the leg map and the operator confirmed it; operator: none was measured


@dataclass(frozen=True)
class Verdict:
    ok: bool
    code: str  # signed | legacy_signed | unsigned | stale_signoff | unconfirmed_legmap | placeholder | identity | foreign
    legacy: bool
    msg: str  # starts with "[code] " so a refusal names its code
    warnings: tuple[str, ...] = ()


def wiring_hash(legmap, sign) -> str:
    """The wiring a sign-off is bound to: a change of the leg map or of the signs voids it."""
    return hashlib.sha256(json.dumps({"legmap": legmap, "sign": sign}, sort_keys=True).encode()).hexdigest()[:16]


def _refuse(msg: str) -> None:
    from .calib import CalibrationError  # noqa: PLC0415 (host.calib imports this module lazily too)
    raise CalibrationError(msg)


def _identity(doc: dict) -> bool:
    lm, sign, turns, zero = doc.get("legmap"), doc.get("sign"), doc.get("turns"), doc.get("zero")
    return (isinstance(lm, list) and lm == list(range(1, len(lm) + 1)) and sign == [1] * len(lm) and turns == [0] * len(lm)
            and not any(zero or []))


def _fail(code: str, what: str, warnings: tuple[str, ...] = (), legacy: bool = False) -> Verdict:
    return Verdict(False, code, legacy, f"[{code}] {what}", warnings)


def _legacy(doc: dict) -> Verdict:
    meta = doc.get("meta") or {}
    if meta.get("signed_off") is True:
        return Verdict(True, "legacy_signed", True, "[legacy_signed] signed off by the flat meta.signed_off (not bound to the wiring)",
                       ("legacy sign-off: not bound to the wiring; run `calcli signoff` after U5",))
    if meta.get("placeholder"):
        code, what = "placeholder", "a placeholder: nothing was measured"
    elif _identity(doc):
        code, what = "identity", "the identity wiring (legmap 1-6, sign +1, no turns, no zero error): nothing was measured"
    else:
        code, what = "unsigned", "not signed off"
    return _fail(code, f"this calibration is {what}. A wrong map drives the wrong leg or the right one the wrong way. Run the bring-up flow "
                 "(docs/bringup.md §1), or, once the mapping is checked against the wiring (or nothing is attached), sign it off "
                 "(`host.calcli signoff`) or set \"meta.signed_off\": true", legacy=True)


def verdict(doc: dict) -> Verdict:
    """What the real machine may make of the calibration file `doc` (a dict as read; validated or not). Never raises."""
    if not doc.get("steps") and "leg_map" not in doc and "signoff" not in doc:
        return _legacy(doc)
    warnings = ("meta.signed_off is ignored in the store format: only a store sign-off counts",) if "signed_off" in (doc.get("meta") or {}) else ()
    so = doc.get("signoff")
    if not isinstance(so, dict):
        return _fail("unsigned", "no sign-off: run `uv run python -m host.calcli signoff --by <you> --basis ...` in a terminal "
                     "(docs/bringup.md)", warnings)
    if so.get("wiring") != wiring_hash(doc.get("legmap"), doc.get("sign")):
        return _fail("stale_signoff", "the sign-off was made for another wiring (the leg map or the signs changed since): sign off again", warnings)
    if so.get("basis") == "legmap-step":
        seq = ((doc.get("steps") or {}).get("legmap") or {}).get("seq")
        if (doc.get("leg_map") or {}).get("confirmed") is not True or seq is None or so.get("leg_map_seq") != seq:
            return _fail("unconfirmed_legmap", "the leg map was not confirmed, or changed after the sign-off: confirm it (`legmap --confirm`), "
                         "then sign off again", warnings)
    elif so.get("basis") == "operator":
        if "leg_map" in doc:
            return _fail("unconfirmed_legmap", "a measured leg map is in the file: it needs a sign-off with basis legmap-step", warnings)
    else:
        return _fail("unsigned", f"unknown sign-off basis {so.get('basis')!r}: want one of {', '.join(BASES)}", warnings)
    return Verdict(True, "signed", False, "[signed] signed off against the wiring it was made for", tuple(warnings))


def file_verdict(path: str | Path, raw: bytes, doc: dict) -> Verdict:
    """verdict(doc) checked against the file's history. A file the store has written must still be the bytes its last rev recorded: a hand
    edit (which could forge the sign-off's wiring hash) or an older copy put back is `foreign`. A flat meta.signed_off counts only for a file
    no store has written (the pre-store files). Forging a sign-off also needs the history rewritten: that is not guarded here."""
    p = Path(path)
    hdir = p.with_name(p.stem + ".history")
    v = verdict(doc)
    if calhist.last_rev(hdir) == 0:
        if "signoff" in doc:  # (a store sign-off always leaves a snapshot: one with no history was written by hand)
            return _fail("foreign", "a store sign-off with no history: the store never wrote this file. Sign off again with `calcli signoff`")
        return v
    if "rev" not in doc or calhist.last_digest(hdir) != calhist.digest(raw):
        return _fail("foreign", "the file does not match its history: it was rewritten outside the store. Look with `calcli status` and "
                     "`calcli diff`, then `calcli adopt --by NAME` (adopting clears the sign-off: sign off again)", v.warnings)
    if v.legacy:
        return _fail("unsigned", "the flat meta.signed_off counts only for a file the store has never written: sign off with `calcli signoff`",
                     v.warnings)
    return v


def signoff(store: CalStore, by: str, basis: str, note: str = "", *, expect_rev: int | None = None) -> dict:
    """Write the sign-off of the file at `store` (actor cal:signoff). Refused (CalibrationError) when `by` is empty, the basis is not
    met (legmap-step: the leg map must be confirmed and its step recorded) or an operation is pending. `expect_rev`: the rev the
    operator was shown; a file changed since is a Conflict, not a sign-off of something else."""
    if not by.strip():
        _refuse("sign-off needs --by: the operator's name, recorded with this host and pid")
    if basis not in BASES:
        _refuse(f"sign-off basis {basis!r}: want one of {', '.join(BASES)}")

    def fn(d: dict) -> None:
        if "pending" in d:
            _refuse(f"a {d['pending'].get('op')} is pending ({d['pending'].get('id')}): reconcile it before a sign-off")
        seq = None
        if basis == "operator" and "leg_map" in d:  # (refused, not written: a flag the gate would only refuse later tells the operator nothing)
            _refuse("operator: a measured leg map is in the file: sign off with basis legmap-step (after `legmap --confirm`)")
        if basis == "legmap-step":
            if (d.get("leg_map") or {}).get("confirmed") is not True:
                _refuse("legmap-step: the leg map is not confirmed (`ident.bringup legmap --confirm` first)")
            seq = ((d.get("steps") or {}).get("legmap") or {}).get("seq")
            if seq is None:
                _refuse("legmap-step: the legmap step has not been recorded")
        d["signoff"] = {"by": by, "basis": basis, "note": note, "at": calhist.now(), "wiring": wiring_hash(d.get("legmap"), d.get("sign")),
                        "leg_map_seq": seq, "host": socket.gethostname(), "pid": os.getpid()}
    return store.update("cal:signoff", f"sign-off ({basis}) by {by}", fn, expect_rev=expect_rev)
