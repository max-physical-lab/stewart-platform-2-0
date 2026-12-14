"""The session recording: `{type: rec, action: start|end}` taps the served machine's host from `start` to `end`, whatever it does between (a Go, a
Stream, a script, a Balance trial, nothing), and keeps the session's event log beside the ticks (host/served/realrecord.py ServedRecording, the one
tap; its files are the one tape and the one hwc.run/1 export, kind `session`).

A script's or a trial's own `record` is the same tap for one run; the two never run at once (host/served/realmodes.py refuse_second_tap): the
session's tape holds the run. A session recording ends at `end`, at the length limit `MAX_S` (`ended: "limit"`) or when the machine's session ends under it (the device goes: `ended:
"closed"`, written with what it has; at a server's shutdown that is best effort: the process may end before the worker has written). Its files are made in
the certify worker as a script's are (realrecord.save_soon)."""

from __future__ import annotations

from host.session import leasing

from . import realrecord

MAX_S = 120.0  # s: the longest session recording. The tap keeps its rows in memory until the files are made; tests/test_session_rec.py derives it from the
# measured bytes a tick at the host rate (HOST_HZ × MAX_S × bytes < 150 MB), so a forgotten Stop does not grow without end.


def state(live, now: float) -> dict | None:
    """What a frame says of the recording: {name, kind, t} (s since it began), or None. A script's or trial's own recording is told too."""
    rec = live.recs.session_rec or live.recs.recording
    if rec is None:
        return None
    return {"name": rec.name, "kind": "session" if rec is live.recs.session_rec else "script", "t": round(now - rec.t0, 3)}


def verb(live, page, msg: dict) -> None:
    """The `rec` verb's handler: start (name?, label?) or end (named end, not stop: the page's gate treats a key that ends in `stop` as a Stop, never locked). Refused (ValueError) with the reason."""
    if msg.get("action") == "start":
        start(live, msg.get("name"), msg.get("label"), leasing.owner_meta(live, page))
    elif not finish(live, "ended"):  # (the verb table has these two rows)
        raise ValueError("rec end: no session recording is on")


def start(live, name: str | None, label: str | None, owner: dict | None = None) -> None:
    s = live.session
    if live.absent:
        raise ValueError("rec start: no device is plugged in: there is nothing to record")
    name = name or realrecord.stamp_name(str(live.spec), "session")
    label = label or f"{live.spec} machine: session"
    rec = realrecord.ServedRecording(name, label, {"kind": "session", "machine": str(live.spec), **(owner or {})})
    with live.swap, s.runner.lock:  # (the swap, as demote takes it: a demote between the read above and here is seen, not attached to)
        if live.absent or live.session is not s:
            raise ValueError("rec start: the device went away: nothing to record")
        if live.recs.session_rec is not None:
            raise ValueError(f"rec start: the session recording {live.recs.session_rec.name} is on")
        if live.recs.recording is not None:
            raise ValueError(f"rec start: the recording {live.recs.recording.name} of the run under way holds the tap: it ends with the run")
        rec.attach(s.host, s.machine, s.runner, log=s.log, camera=realrecord.camera_of(live))
        live.recs.session_rec = rec
    s.log.add("rec_start", name=name)  # (the tap sees it: the tape's first event)


def finish(live, ended: str) -> bool:
    """End the session recording (False: none was on): detached under the tick's lock, its files made in the certify worker; the pages are told
    when they are written (`recorded`, host/served/realrecord.py save_soon), which also refuses a recording with no sample period (fewer than two
    ticks: a machine whose loop did not run) as it does a script's or a trial's."""
    s = live.session
    failed: list[str] = []
    with s.runner.lock:
        rec, live.recs.session_rec = live.recs.session_rec, None  # (cleared first: a step that raises never leaves the recording on)
        if rec is None:
            return False
        for step in (lambda: s.log.add("rec_end", name=rec.name, ended=ended), rec.detach):
            try:  # (each step runs even when an earlier one raised: the recording is saved with what it holds)
                step()
            except Exception as e:  # noqa: BLE001 (said to the page below, not raised: the swap that calls finish goes on)
                failed.append(f"{type(e).__name__}: {e}")
    if failed:
        live._out({"type": "error", "message": f"record {rec.name}: ended with errors ({'; '.join(failed)}); its files hold what was recorded"})
    realrecord.save_soon(live, rec, ended)
    return True


def limit(live) -> None:
    """The watchdog's: a recording past MAX_S ends (`ended: "limit"`)."""
    rec = live.recs.session_rec
    if rec is not None and live.session.host.t - rec.t0 > MAX_S:
        finish(live, "limit")
