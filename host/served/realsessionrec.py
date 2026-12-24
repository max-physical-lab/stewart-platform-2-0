"""The session recording: `{type: rec, action: start|end}` taps the served machine's host from `start` to `end`, whatever it does between (a Go, a
Stream, a script, a Balance trial, nothing), and keeps the session's event log beside the ticks (host/served/realrecord.py ServedRecording, the one
tap; its files are the one tape and the one hwc.run/1 export, kind `session`).

A script's or a trial's own `record` is the same tap for one run; the two never run at once (host/served/realmodes.py refuse_second_tap): the
session's tape holds the run. A session recording ends at `end`, at the length limit `MAX_S` (`ended: "limit"`) or when the machine's session ends under it (the device goes: `ended:
"closed"`, written with what it has; at a server's shutdown that is best effort: the process may end before the worker has written). Its files are made in
the certify worker as a script's are (runfiles.save_soon).

The automatic one (#1004) keeps the stretches in which the machine moves (host/served/autorecord.py: from 2 s before to 2 s after). It is on
or off by a person's choice (`rec auto --on|--no-on`, kept over a restart; `default_on` until one is made). While it is on, the drives hold powered
(`on`, `fault`, `stopped`, and the `enabling`/`clearing` between them: a fault holds the pose powered too, #1696) and nothing else records, the
watchdog (`watch`) keeps the tap on (meta `auto`), so that the lead-in is there when the motion comes; the frame says so (`state`) only once it
moved. A stretch ends after STILL_S without motion (`ended: "still"`), at MAX_S (`"limit"`: the next one attaches under the same lock, no tick
between), when the drives leave that hold or the switch goes off (`"off"`), and when it gives the tap to an explicit recording, a session's, a
script's or a trial's, as that attaches (`"yielded"`, saved once the lock is let go: `handover`); it waits again when that one is over. A
stretch with no motion is dropped, not written. Neither the tap nor the export child costs the REAL tick (#1004: late ticks 1.02 % recording,
0.52 % saving, 1.08 % neither, 3.52 M ticks)."""

from __future__ import annotations

from collections.abc import Callable
import contextlib
from functools import partial
import time

from host.session import leasing

from . import realrecord, recimu, runfiles
from .autorecord import Motion

MAX_S = 120.0  # s: the longest session recording. The tap keeps its rows in memory until the files are made; tests/test_session_rec.py derives it from the
# measured bytes a tick at the host rate (HOST_HZ × MAX_S × bytes < 150 MB), so a forgotten Stop does not grow without end.
AUTO_MACHINES = (
    "real",
)  # the machines whose automatic recording is on until someone chooses: the bench's (the emulator's runs are made again at will)
AUTO, OFF, STILL = "auto", "off", "still"
RETRY_S = MAX_S  # s: an automatic recording that could not attach is tried again after this (told each time, not each watchdog pass)


def auto(rec) -> bool:
    """`rec` is the automatic recording (no one asked for it: it gives the tap to any that is asked for)."""
    return rec is not None and bool(rec.meta.get(AUTO))


def default_on(kind: str) -> bool:
    return kind in AUTO_MACHINES


def state(live, now: float) -> dict | None:
    """What a frame says of the recording: {name, kind, t} (s since it began), or None; kind session, auto or script (a script's or trial's own).
    An automatic one that waits for motion records nothing yet: None."""
    rec = live.recs.session_rec or live.recs.recording
    if rec is None:
        return None
    if auto(rec):
        span = rec.motion.span()
        return None if span is None else {"name": rec.name, "kind": AUTO, "t": round(now - max(span[0], rec.t0), 3)}
    kind = "script" if rec is not live.recs.session_rec else "session"
    return {"name": rec.name, "kind": kind, "t": round(now - rec.t0, 3)}


def verb(live, page, msg: dict) -> None:
    """The `rec` verb's handler: start (name?, label?), end (named end, not stop: the page's gate treats a key that ends in `stop` as a Stop, never
    locked) or auto (on). Refused (ValueError) with the reason."""
    if msg.get("action") == AUTO:
        live.recs.auto.set(msg["on"])  # (`watch` ends or begins it; a recording someone asked for goes on)
        live.session.log.add("rec_auto", on=msg["on"])
    elif msg.get("action") == "start":
        start(live, msg.get("name"), msg.get("label"), leasing.owner_meta(live, page))
    elif auto(live.recs.session_rec):
        raise ValueError(
            f"rec end: no session recording is on (the automatic one, {live.recs.session_rec.name}, is ended by `rec auto --no-on`)"
        )
    elif not finish(live, "ended", refuse_internal=True):  # (the verb table has these two rows)
        raise ValueError("rec end: no session recording is on")


def start(live, name: str | None, label: str | None, owner: dict | None = None) -> None:
    s = live.session
    if live.absent:
        raise ValueError("rec start: no device is plugged in: there is nothing to record")
    name = name or _free_name(live, "session")
    label = label or f"{live.spec} machine: session"
    meta = {"kind": "session", "machine": str(live.spec), **(owner or {})}
    rec = realrecord.ServedRecording(name, label, meta, taken=live.recs.names())
    rec.await_kind = "rec_start"  # the tape begins at the marker logged after the attach (#557)
    # (the swap, as demote takes it: a demote between the read above and here is seen, not attached to)
    with handover(live, s) as given, live.swap, s.runner.lock:
        if live.absent or live.session is not s:
            raise ValueError("rec start: the device went away: nothing to record")
        if live.recs.session_rec is not None and not auto(live.recs.session_rec):
            raise ValueError(f"rec start: the session recording {live.recs.session_rec.name} is on")
        if live.recs.recording is not None:
            raise ValueError(
                f"rec start: the recording {live.recs.recording.name} of the run under way holds the tap: it ends with the run"
            )
        yield_auto(live, rec, given)
        rec.attach(s.host, s.machine, s.runner, log=s.log, camera=realrecord.camera_of(live), ball=s.ball)
        live.recs.session_rec = rec
    s.log.add("rec_start", name=name)  # (the tap sees it: the tape's first event)


def finish(live, ended: str, *, refuse_internal: bool = False) -> bool:
    """End the session recording (False: none was on): detached under the tick's lock, its files made in the certify worker; the pages are told
    when they are written (`recorded`, host/served/runfiles.py save_soon), which also refuses a recording with no sample period (fewer than two
    ticks: a machine whose loop did not run) as it does a script's or a trial's."""
    with live.session.runner.lock:
        rec = live.recs.session_rec
        if refuse_internal and rec is not None and rec.meta.get("homing_capture"):
            raise ValueError("rec end: homing capture ends itself")
        taken = _take(live, ended)
    if taken is None:
        return False
    _save(live, *taken)
    return True


def _take(live, ended: str, to=None) -> tuple | None:
    """Under the tick's lock: the session recording off the tap (None: none was on), which `to` takes over. Returns what `_save` needs, after
    the lock."""
    s = live.session
    rec, live.recs.session_rec = (
        live.recs.session_rec,
        None,
    )  # (cleared first: a step that raises never leaves the recording on)
    if rec is None:
        return None
    failed: list[str] = []
    for step in (lambda: s.log.add("rec_end", name=rec.name, ended=ended), lambda: rec.detach(to)):
        try:  # (each step runs even when an earlier one raised: the recording is saved with what it holds)
            step()
        except Exception as e:  # noqa: BLE001 (said to the page below, not raised: the swap that calls finish goes on)
            failed.append(f"{type(e).__name__}: {e}")
    return rec, ended, failed


def _save(live, rec, ended: str, failed: list[str]) -> None:
    if auto(rec) and rec.motion.span() is None:
        return
    if failed:
        outcome = (
            "homing capture was not saved" if rec.meta.get("homing_capture") else "its files hold what was recorded"
        )
        live._out(
            {
                "type": "error",
                "message": f"record {rec.name}: ended with errors ({'; '.join(failed)}); {outcome}",
            }
        )
    if not rec.meta.get("homing_capture"):
        runfiles.save_soon(live, rec, ended)


@contextlib.contextmanager
def handover(live, s):
    """Around the tick's lock (of the session `s`) of an install: what it ends inside the lock (`yield_auto`: the automatic recording; realhold.make_way:
    the run under way) comes off the tap there and leaves its save in `given`, made here once the lock is let go (also when the install then failed:
    the rows it holds are kept). A save that fails is said, not raised: what was installed stands and drives, and the next save is made."""
    given: list[Callable[[], None]] = []
    try:
        with recimu.pinned(
            s.machine
        ):  # (the ESP's IMU stream: the one that leaves keeps it on for the next, host/served/recimu.py)
            yield given
    except BaseException:
        with s.runner.lock:
            if given and live.recs.session_rec is None and live.recs.recording is None:
                s.runner.set_recording(None, None)  # (the one that took the ticks over never came to attach)
        raise
    finally:
        for save in given:
            try:
                save()
            except Exception as e:  # noqa: BLE001 (said, not raised: the docstring)
                live._out({"type": "error", "message": f"what ran before was not saved whole: {type(e).__name__}: {e}"})


def yield_auto(live, rec, given: list) -> None:
    """Under the tick's lock, just before the explicit recording `rec` attaches: the automatic one comes off the tap (one tap; `given`, from
    `handover`, saves it). Nothing when `rec` is None or no automatic recording is on."""
    if (
        rec is not None
        and auto(live.recs.session_rec)
        and (taken := _take(live, runfiles.AUTO_YIELDED, rec)) is not None
    ):
        given.append(partial(_save, live, *taken))


def watch(live) -> None:
    """The watchdog's: the automatic recording attaches while it is on, the drives hold powered (`powered`) and nothing records; a new one
    follows a stretch that is over or MAX_S long; it ends when the drives leave that hold or the switch goes off. Any other session recording
    past MAX_S ends (`ended: "limit"`)."""
    rec = live.recs.session_rec
    powered_now = live.recs.auto.on and powered(live)
    if auto(rec) and powered_now:
        st = live.session.machine.status()
        rec.motion.see(live.session.host.t, st.q, st.state)
    if rec is not None and not auto(rec):
        if live.session.host.t - rec.t0 > MAX_S:
            finish(live, "limit")
    elif rec is not None and not powered_now:
        finish(live, OFF)
    elif (
        powered_now
        and live.recs.recording is None
        and (rec is None or rec.motion.over(live.session.host.t) or live.session.host.t - rec.t0 > MAX_S)
    ):
        _try_roll(live, rec)


def _try_roll(live, last) -> None:
    """`roll_auto` for the watchdog: `last` is None, or the stretch that is over. One that could not attach waits RETRY_S."""
    if last is None and time.monotonic() < live.recs.auto_retry_t:
        return
    try:
        roll_auto(live, last)
    except Exception as e:  # noqa: BLE001 a recording that fails never holds the machine (the watchdog's own failure would): told once per RETRY_S
        live.recs.auto_retry_t = time.monotonic() + RETRY_S
        live._out(
            {
                "type": "error",
                "message": f"automatic recording: {type(e).__name__}: {e}; tried again in {RETRY_S:g} s",
            }
        )


def powered(live) -> bool:
    """The drives hold powered (#1004, #1696): `on` (enabled, holding), `fault` (the other legs hold
    at the fault pose) and `stopped` (braked and holding) are the powered holds (host/safety/boardstate.py), and `enabling`/`clearing`
    between them (out of a fault to `on`/`stopped`, up from `off`) belong to the hold: a clear waits FW_CLEAR_WAIT (~1.4 s, many
    watchdog passes at 20 Hz), so leaving them out would end the tape mid-clear. A machine that is not powered moves
    only by hand and is not watched."""
    return not live.absent and live.session.machine.status().state in ("on", "fault", "stopped", "enabling", "clearing")


def roll_auto(live, last) -> None:
    """The next automatic stretch: started, or rolled on from `last` (ended under the same lock, so no tick falls between them)."""
    s = live.session
    name = _free_name(live, AUTO)
    rec = realrecord.ServedRecording(
        name, f"{live.spec} machine: powered", {"kind": "session", "machine": str(live.spec), AUTO: True}
    )
    rec.motion = Motion()
    with handover(live, s) as given, live.swap, s.runner.lock:
        if live.absent or live.session is not s or live.recs.session_rec is not last or live.recs.recording is not None:
            return  # (a recording began, or the device went, since the look above: the next pass looks again)
        if (
            last is not None
            and (taken := _take(live, STILL if last.motion.over(s.host.t) else "limit", rec)) is not None
        ):
            given.append(partial(_save, live, *taken))
        rec.attach(s.host, s.machine, s.runner, log=s.log, camera=realrecord.camera_of(live), ball=s.ball)
        live.recs.session_rec = rec
    s.log.add("rec_start", name=name, auto=True)


def _free_name(live, what: str) -> str:
    """A stamped name no recording has (the stamp is to the second: a segment that follows a short explicit one can fall in the same second)."""
    base = realrecord.stamp_name(str(live.spec), what)
    taken = live.recs.names()
    name, k = base, 1
    while name in taken or realrecord.doc_path(name).exists():
        k += 1
        name = f"{base}-{k}"
    return name
