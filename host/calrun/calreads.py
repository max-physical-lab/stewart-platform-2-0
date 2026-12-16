"""The calibration reads (the `cal.*` verbs): free, any page, on the real machine, the emulator and the simulation alike, because
they read the one calibration file and nothing else. No write, no lock beyond the store's read. Split from host/calrun/calwrites.py so
the reads import nothing that moves a leg.

`answer` is the one reply shape of a cal verb (the sim and the real machine both send it: the page reads `type`, `action`, `ok`, `data`)."""

from __future__ import annotations

import json
import time
from concurrent.futures import Future
from pathlib import Path

from host.cal import calib as _calib
from host.cal import calhist, imucal, imuid
from host.cal.bringup_steps import BY_ID, PRODUCES, STEPS, next_info, step_list
from host.cal.calstore import CalStore
from host.cal.calfile import CalFile
from host.link import calmodel as _calmodel
from host.rules.applied import APPLY_NEXT


def store(session=None) -> CalStore:
    """The calibration store the writes use: the session's own file (realsession `calib_path`), else the environment default."""
    if session is None:
        return CalStore(_calib.default_path())
    return CalStore(session.calib_path or _calib.default_path(), geom=session.geom)


def jsonable(x: object) -> object:
    """A value the page can read: tuples and paths as lists and strings; numbers as they are."""
    if isinstance(x, dict):
        return {str(k): jsonable(v) for k, v in x.items()}
    if isinstance(x, (list, tuple)):
        return [jsonable(v) for v in x]
    if isinstance(x, Path):
        return str(x)
    return x


def _age_s(at: object) -> float | None:
    """Seconds since a section's local ISO time `at`; None if it has none."""
    try:
        return max(0.0, time.time() - time.mktime(time.strptime(str(at), "%Y-%m-%dT%H:%M:%S")))
    except ValueError:
        return None


def imu_lean(doc: dict, history: list | None = None) -> dict | None:
    """How crooked the stored IMU sits (host/cal/imuid.py summary: the board's turns about the plate's axes against the CAD's frame with their sds, the
    base's level) and whether it still stands (`fresh`: host/cal/imuid.py freshness over the file's `history`; a later zero, turns, map, sign or geometry
    makes it stale); None with no `imu` section."""
    sec = doc.get(imucal.KEY)
    if not isinstance(sec, dict):
        return None
    from core.rig import rig_of  # lazy: the rig
    from host.sense import imumount as IM  # lazy: the CAD's frame

    out = imuid.summary(sec, IM.candidates(IM.plate_frame(rig=rig_of()))[IM.FRAME])
    out["fresh"] = imuid.freshness(history or [], _age_s(sec.get("at")))
    return out


def missing(doc: dict) -> list[dict]:
    """The calibration parts the file lacks: what the real machine's start needs (host/link/calmodel.py FIELDS), each with the bring-up step
    that makes it (the first step in order that PRODUCES it) and that step's title. [] when every part is present."""
    made_by: dict[str, str] = {}
    for s in STEPS:
        for part in PRODUCES.get(s.id, ()):
            made_by.setdefault(part, s.id)
    return [
        {"part": p, "step": made_by[p], "title": BY_ID[made_by[p]].title}
        for p in _calmodel.FIELDS
        if doc.get(p) is None
    ]


def status(kind: str | None = None) -> dict:
    """cal.status: the file's rev, the host keys a trim or re-zero moves, what is pending, how crooked the IMU sits (`imu`), and which required
    parts are absent (`missing`). What the absence does depends on the machine's kind: on the real machine it blocks the start (`blocks`); on the
    emulator the start uses an identity file, so it is information only (`info`), never a second problem. A read of the last whole write."""
    s = store()
    doc = s.read()
    hist = s.history()
    gone = missing(doc)
    real = kind == "real"
    return {
        "path": str(_calib.default_path()),
        "rev": doc.get("rev"),
        "legmap": doc.get("legmap"),
        "sign_keys": doc.get("sign"),
        "zero": doc.get("zero"),
        "zeros": doc.get("zeros"),
        "turns": doc.get("turns"),
        "current_ma": doc.get("current_ma"),
        "trim_pending": doc.get("trim_pending"),
        "pending": doc.get("pending"),
        "imu": imu_lean(doc, hist),
        "missing": gone,
        "blocks": ["real start refused (host/session/machsel.py gate): the file lacks the parts above"]
        if gone and real
        else [],
        "info": ["emu starts with no file (identity): the parts above are information, nothing is refused"]
        if gone and not real
        else [],
    }


APPLY_EMU = (
    "takes effect at the emulator's next session (a session reads the store when it opens): `sim reset` starts one"
)


def applied_view(file_rev: int | None, applied_rev: int | None, kind: str | None = "real") -> dict:
    """The live session's part of cal.status: the rev it applied (read when it opened) against the file's. A write after that leaves the file
    ahead, and only a new session applies it (APPLY_NEXT; on an emulator APPLY_EMU). `stale` says the file moved since the session opened: a trim the session applied
    live moves it too, so the restart is what `applies` names for every write, not a verdict on the legs."""
    stale = file_rev != applied_rev
    how = APPLY_EMU if kind == "emu" else APPLY_NEXT
    if applied_rev is None:
        how = f"applied_rev null: the session found no file when it opened; {how}"
    return {"applied_rev": applied_rev, "stale": stale, "applies": how if stale else None}


STAMPS = (
    "rev",
    "write",
    "host_writes",
)  # the store's own record of each write (a history row's rev, actor, reason and at say it)
SHORT = 160  # chars of JSON: a key whose old and new values fit is told in its history row, a longer one by `cal diff`


def _changed(a: dict, b: dict) -> dict:
    return {k: {"from": x, "to": y} for k, (x, y) in calhist.diff(a, b).items() if k not in STAMPS}


def _history_row(e: calhist.Entry, files: dict[int, calhist.Entry], key: str | None) -> dict:
    """One row of `history`: the write's own record and, with a rev before it, `changed` (and `long`, without a `key`)."""
    row = {"rev": e.rev, "at": e.at, "actor": e.actor, "reason": e.reason, "keys": list(e.keys)}
    if e.import_seq is not None or e.rev - 1 not in files:
        return row
    was, now = (json.loads(calhist.read_entry(files[r])) for r in (e.rev - 1, e.rev))
    changed = _changed(was, now)
    if key is not None:
        return row | {"changed": {k: v for k, v in changed.items() if k == key}}
    row["changed"] = {k: v for k, v in changed.items() if len(json.dumps(v)) <= SHORT}
    if long := sorted(set(changed) - set(row["changed"])):
        row["long"] = long
    return row


def history(limit: int = 50, key: str | None = None) -> list[dict]:
    """cal.history: the newest `limit` revs (at most 200), oldest first: rev, time, actor, reason, the keys it wrote, and `changed`: {key: {from, to}}
    against the rev before for the values that fit (SHORT); `long` names the changed keys whose values do not. With `key`: the newest `limit` revs
    that wrote it, `changed` holding that key alone, whole; the key's first write is marked `initial` (nothing before it was changed)."""
    if not 1 <= limit <= 200:
        raise ValueError("cal history: limit 1..200")
    every = store().history()
    files = {e.rev: e for e in every if e.import_seq is None}
    wrote = every if key is None else [e for e in every if key in e.keys]
    if key is not None and not wrote:
        raise ValueError(
            f"cal history: no rev wrote the key {key!r}: one of {', '.join(sorted({k for e in every for k in e.keys}))}"
        )
    rows = [_history_row(e, files, key) for e in wrote[-limit:]]
    if key is not None and len(wrote) <= limit and rows[0].get("changed", {}).get(key, {}).get("from") is None:
        rows[0]["initial"] = True
    return rows


def diff(a: int, b: int) -> dict:
    """cal.diff: {from: a, to: b, changed: {key: {from, to}}}, each key that differs between revs a and b."""
    s = store()
    try:
        was, now = s.snapshot(a), s.snapshot(b)
    except KeyError:
        raise ValueError(
            f"cal diff {a} {b}: not both are revs of this file, whose revs run from 0 to {s.rev()} (`cal history`)"
        ) from None
    return {"from": a, "to": b, "changed": _changed(was, now)}


def next_step(whole: bool = False) -> object:
    """cal.next: the bring-up's next step (host/cal/bringup_steps.next_info), or with `whole` the whole list (step_list: the page's
    runbook reads it). Over the file the host reads, as the bring-up reads it (its own view; the kind is the file's). A file that is not a
    bring-up calibration is a refusal."""
    doc = store().read() or {}
    f = CalFile(_calib.default_path(), kind=doc.get("kind", "real"))
    return step_list(f) if whole else next_info(f)


def job() -> object:
    """cal.job: the current calibration job (host/calrun/caljobs.py: its own module)."""
    from host.calrun import caljobs  # lazy: defers aiohttp/numba

    return caljobs.job_view()


def read(msg: dict, kind: str | None = None) -> object:
    """The cal.* reads (free, any page, the real machine, the emulator and the simulation: the same file). A refusal is raised. `kind`: the
    machine's kind (emu | real), what cal.status reads its missing parts against."""
    action = msg.get("action")
    if action == "status":
        return status(kind)
    if action == "next":
        return next_step(whole=msg.get("all") is True)
    if action == "history":
        return history(int(msg.get("limit", 50)), msg.get("key"))
    if action == "diff":
        return diff(int(msg["a"]), int(msg["b"]))
    if action == "job":
        return job()
    raise ValueError(f"cal: no action {action!r}")


def answer(live, page, msg: dict, data: object) -> None:
    """The reply of a cal (or calrun) verb, to its page: `type` and `action` as the verb's, `ok`, the `data`."""
    live._out(
        {
            "type": msg["type"],
            "action": msg.get("action"),
            "to": page,
            "id": msg.get("id"),
            "ok": True,
            "data": jsonable(data),
        }
    )


def answer_later(live, page, msg: dict, pending: Future) -> None:
    """`answer` of a verb whose work runs elsewhere (a tape read in the run-files child): the reply, or the refusal with why, once `pending`
    is done. The callback runs on the worker's reader thread and only sends."""

    def done(f: Future) -> None:
        try:
            data = f.result()
        except Exception as e:  # noqa: BLE001 the refusal's text is the reason the page is told (worded as the command loop words one)
            live.tell_refused(page, msg, str(e) if isinstance(e, ValueError) else f"{type(e).__name__}: {e}")
            return
        answer(live, page, msg, data)

    pending.add_done_callback(done)
