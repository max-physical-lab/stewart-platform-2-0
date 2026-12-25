"""The Move jobs' journal: every Go host/served/realmove.py installs is a job with an id, and its rows are kept in <state>/jobs.jsonl (the hub's
state directory, core/paths.py), so a Move one client started can be looked up by another, across a hub restart (the `job` verb: read only).

A job's id is `<boot>-<n>`: `boot` names this hub process, a new one at each start (the kernel's boot id, host/session/holding.boot_id, outlives
a hub restart, so it cannot tell the restarts apart); `n` counts the jobs this process gave. Rows, one JSON object a line (host/cal/calhist.py
append_log: an append and an fsync, a torn last line repaired): {job, boot, git (the commit this hub runs), kind: "move", t (wall s), by (page,
role, who), target (the pose), digest (sha256 of the asked parameters), event, park (a park's only)}, where event is
  - intent: on disk before the Go is installed (`intent`); one that is not saved within INTENT_WAIT_S refuses the Go (JobRefused);
  - refused (+reason): refused before its install;
  - outcome (+outcome, stopped, why, pose, tol, run_t): how it ended, host/served/realmove.py `ended`'s verdict; `tol`: the mm and deg from the
    target that `pose` was judged by (a park's mm hold on each axis); `why`: what ended it, a command, a fault or the daemon's word (left out
    when its time was up; a park's is its own `power release`); `judged: watchdog` when the Go was
    replaced without the hold's verdict and the watchdog read it at its next pass (host/served/realhold.py ended_unjudged).
The writes run on one thread (`_WRITER`), in the order they were asked, the file's read on another (`_READER`): none under the runner's lock or
on a Stop's thread, a caller that waits waits a bounded time, and a lookup never delays an intent. A row the disk refused is tried again with the
next one, and the hub's orderly end waits for them all (`close`, bounded). A row not on disk (not yet, or refused by it) is still this process's
evidence: a lookup shows it with `unsaved` (why). Two more kinds ride the same file and thread: a calibration's end (`kind: "calibration"`,
`result`, `by`) and a power command (`kind: "power"`, `action`, `by`, `answer`); neither is a job, and `recent` lists the power rows beside
the jobs.

A lookup (`record`, `recent`) is the file's rows of earlier boots, read once (one hub writes the file, so they never change after this process
starts), and this process's own; nothing here installs, resends or plans a Go."""

from __future__ import annotations

import json
import logging
import queue
import secrets
import threading
import time
from collections import deque
from collections.abc import Callable
from dataclasses import dataclass, field
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from core import paths
from host import jsonlog
from host.base.buildid import BUILD
from host.base.refused import JOURNAL_LATE, Refused, is_int
from host.base.rigdata import PARK_TOL
from host.base.tracking import MOVE_TOL_DEG, MOVE_TOL_MM
from host.cal import calhist
from host.session import leasing

FILE = "jobs.jsonl"
# s an intent may take to be on disk before its Go is refused: append + fsync measured 0.06 ms median, 0.22 ms worst of 300 (felix, 12-24);
# past this the disk is in trouble, and the command thread (a Release waits behind it) is not held longer
INTENT_WAIT_S = 1.0
CLOSE_WAIT_S = 2.0  # s the hub's orderly end waits for the rows to be on disk (a working disk: ms, as above)
READ_WAIT_S = 2.0  # s a lookup waits for the file's read before it answers with this process's rows alone (and says so); the client waits 10
LIST_N = 10  # the jobs `job` and `job --list` give when they name no number
SAME_TARGET = "some of these have the same target, so the target does not say which one is yours: its id does (`job` in the move's answer)"
_LOG = logging.getLogger("host.served.jobs")


class JobRefused(Refused):
    """A Go refused after it was given its job id: the refusal names the job (`job`), beside the code it was refused with, if any."""

    def __init__(self, why: str, job: str, code: str | None = None):
        super().__init__(why, code=code, job=job)


class _Task:
    """One disk access on the journal's thread: `result` once `done`, or `error` (why it failed)."""

    def __init__(self, fn: Callable[[], Any]):
        self.fn, self.done = fn, threading.Event()
        self.result: Any = None
        self.error: str | None = None

    def wait(self, s: float) -> str | None:
        """None: done; else why not (not done within `s` s, or its error)."""
        if not self.done.wait(s):
            return f"not done within {s:g} s"
        return self.error

    def pending(self) -> str | None:
        """None: done; else why not yet or not at all (never waits)."""
        return self.error if self.done.is_set() else "not written yet"


class _Disk:
    """A thread the journals of this process run one kind of disk access on, in order, started at the first."""

    def __init__(self, name: str) -> None:
        self._name = name
        self._q: queue.SimpleQueue[_Task] = queue.SimpleQueue()
        self._lock = threading.Lock()
        self._thread: threading.Thread | None = None

    def submit(self, fn: Callable[[], Any]) -> _Task:
        task = _Task(fn)
        with self._lock:
            if self._thread is None:
                self._thread = threading.Thread(target=self._run, name=self._name, daemon=True)
                self._thread.start()
        self._q.put(task)
        return task

    def _run(self) -> None:
        while True:
            task = self._q.get()
            try:
                task.result = task.fn()
            except Exception as e:  # noqa: BLE001 what fails one access fails only it: its caller is told (its error), the thread goes on
                task.error = f"{type(e).__name__}: {e}"
                jsonlog.event(_LOG, logging.WARNING, "job_journal_io_failed", f"job journal: {task.error}")
            task.done.set()


_WRITER, _READER = _Disk("job-journal-write"), _Disk("job-journal-read")


@dataclass
class _Row:
    """One of this process's rows, the write it was handed to, and whether that or a later one put it on disk."""

    row: dict
    write: _Task
    saved: bool = False

    def shown(self) -> dict:
        return self.row if self.saved else {**self.row, "unsaved": self.write.pending()}


@dataclass
class _Open:
    """A job with no end yet: its Go, its intent row, and the session it was installed on (None: not installed yet)."""

    go: Any
    intent: dict
    session: Any = field(default=None)


def new_boot() -> str:
    """This process's name in the ids: the start's wall second (hex, so the boots sort by time) and 24 random bits."""
    return f"{int(time.time()):08x}{secrets.token_hex(3)}"


def by(live, page) -> dict:
    """Who asked for a job: the page, its role and the name it claimed under; the hub's own (the idle park's, no page): role `host`."""
    if page is None:
        return {"page": None, "role": "host"}
    name = leasing.who(live, page)
    return {"page": page, "role": leasing.role(live, page), **({"who": name} if name else {})}


def params_digest(**params: Any) -> str:
    return calhist.digest(json.dumps(params, sort_keys=True).encode())


def _now() -> float:
    return round(time.time(), 3)


def _iso(t: float | None) -> str | None:
    return None if t is None else datetime.fromtimestamp(t, timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


class Journal:
    """One hub's journal (RealLive.jobs): the ids it gives, the jobs still open, this process's rows, and the lookups. `path`: its file
    (None: <state>/jobs.jsonl, read when first needed)."""

    def __init__(self, path: Path | None = None):
        self._path = path
        self._lock = (
            threading.Lock()
        )  # (held for memory only, never across a disk access: `ended` takes it under the runner's lock)
        self._boot: str | None = None
        self._n = 0
        self._mine: list[_Row] = []
        # those not on disk yet, oldest first (taken off by the writer's thread alone)
        self._unsaved: deque[_Row] = deque()
        self._open: dict[str, _Open] = {}
        self._read: _Task | None = None  # the file's read (again at the next lookup when it failed)
        self._cal_cache: tuple = (None, None)  # ((rows, boot), the last calibration row at that count): rows only grow

    @property
    def path(self) -> Path:
        if self._path is None:
            self._path = paths.state_dir() / FILE
        return self._path

    def _append_locked(self, row: dict) -> _Task:
        r = _Row(row, _WRITER.submit(self._save))
        self._mine.append(r)
        self._unsaved.append(r)
        return r.write

    def _save(self) -> None:
        """(the writer's thread) Every row not on disk yet, in order, so one an earlier write could not save goes first; raises at the first the
        disk refuses."""
        while True:
            with self._lock:
                r = self._unsaved[0] if self._unsaved else None
            if r is None:
                return
            calhist.append_log(self.path, r.row)
            with self._lock:
                self._unsaved.popleft().saved = True

    def intent(self, go, by: dict, target: list[float], digest: str, park: bool) -> str:
        """`go`'s job (its id set on it as `go.job`), its intent on disk. JobRefused when the intent is not saved within INTENT_WAIT_S (`journal_late`), or not at all (`journal_unsaved`): the
        job is then refused (`refused`) and the Go must not be installed."""
        path = self.path
        with self._lock:
            if self._boot is None:
                self._boot = new_boot()
            self._n += 1
            job = f"{self._boot}-{self._n}"
            row = {
                "job": job,
                "boot": self._boot,
                "git": BUILD,
                "kind": "move",
                "t": _now(),
                "by": by,
                "target": target,
                "digest": digest,
            }
            row = {**row, "event": "intent", **({"park": True} if park else {})}
            write = self._append_locked(row)
            self._open[job] = _Open(go, row)
            go.job = job
        if (why := write.wait(INTENT_WAIT_S)) is None:
            return job
        # (no error: the disk has not answered yet, and may a moment later; one that refused the row needs a person)
        code, then = (
            (JOURNAL_LATE, "The disk did not answer in time: give the move again")
            if write.error is None
            else (
                "journal_unsaved",
                "Free its disk or make the file writable, then give the move again (no restart); a hold does not park by itself until then",
            )
        )
        reason = (
            f"{code}: not run: the job journal {path} could not save the intent ({why}): nothing was sent. {then}. "
            "Stop and Release work"
        )
        self.refused(go, reason)
        raise JobRefused(reason, job, code=code)

    def calibration(self, result: dict, by: dict) -> None:
        """How a calibration ended (`result`: {ok, code, at, why}, host/served/recalibrate.py), handed to the writer like a job's end: no disk
        access here, so it never holds back whoever ended it. `status` reads the last one back (`last_calibration`), across a restart."""
        with self._lock:
            if self._boot is None:
                self._boot = new_boot()
            self._append_locked(
                {
                    "boot": self._boot,
                    "git": BUILD,
                    "kind": "calibration",
                    "t": _now(),
                    "by": by,
                    "result": result,
                }
            )

    def last_calibration(self) -> dict | None:
        """The newest calibration row, or None (never one): the file's of earlier boots and this process's, in the order they were written."""
        rows, _unread, boot = self._rows()
        if self._cal_cache[0] == (len(rows), boot):
            return self._cal_cache[1]
        last = next((r for r in reversed(rows) if r.get("kind") == "calibration"), None)
        self._cal_cache = ((len(rows), boot), last)
        return last

    def power(self, action: str, by: dict, answer: str, leg: int | None = None) -> None:
        """One power command of `action` (enable, release, clear, reboot: host/served/realsession.py `send_power`) and the board's answer
        (`ok`, its refusal's words, or `already off` when the rules had nothing to send), handed to the writer like a job's end: no disk
        access here, so a Release never waits for it. `job --list` shows these rows (`recent`'s `power`)."""
        with self._lock:
            if self._boot is None:
                self._boot = new_boot()
            self._append_locked(
                {
                    "boot": self._boot,
                    "git": BUILD,
                    "kind": "power",
                    "t": _now(),
                    "action": action,
                    **({"leg": leg} if leg is not None else {}),
                    "by": by,
                    "answer": answer,
                }
            )

    def placed(self, go, session) -> None:
        """`go` is installed on `session` (RealLive.drive, under the runner's lock: no disk access): a Go's job's end is from now the hold's or the
        watchdog's to journal (`ended`). Nothing for a mode with no job."""
        with self._lock:
            if (o := self._open.get(go.job)) is not None:
                o.session = session

    def _close_locked(self, go, event: dict) -> None:
        if (o := self._open.pop(go.job, None)) is None:
            return  # (closed already: a job ends once)
        base = {k: v for k, v in o.intent.items() if k not in ("t", "event")}
        self._append_locked({**base, "t": _now(), **event})

    def refused(self, go, reason: str) -> None:
        """`go` was refused before its install (nothing when its job has ended already)."""
        with self._lock:
            self._close_locked(go, {"event": "refused", "reason": reason})

    def ended(
        self, go, verdict: dict, *, stopped: bool, pose: list[float] | None = None, judged: str | None = None
    ) -> None:
        """How `go` ended (realmove.ended's verdict: outcome, t, why), handed to the writer: no disk access, so it may run under the runner's lock
        (realhold.locked). Nothing when its job has ended already."""
        event = {
            "event": "outcome",
            "outcome": verdict["outcome"],
            "stopped": stopped,
            **({"why": verdict["why"]} if verdict.get("why") else {}),
            **({"pose": pose, "tol": PARK_TOL if go.park else (MOVE_TOL_MM, MOVE_TOL_DEG)} if pose is not None else {}),
            **({"run_t": verdict["t"]} if "t" in verdict else {}),
            **({"judged": judged} if judged else {}),
        }
        with self._lock:
            self._close_locked(go, event)

    def close(self, why: str) -> str | None:
        """The hub ends in order (`why`; its session is closed: nothing moves or reads the plate any more). Every job still open ends now: `refused`
        when its Go was never installed, else with what ended the Go already, or `why`. Then the rows are waited for, at most CLOSE_WAIT_S. None:
        all are on disk; else why not. Never under the runner's lock."""
        with self._lock:
            for o in list(self._open.values()):
                if o.session is None:
                    self._close_locked(o.go, {"event": "refused", "reason": f"not run: {why}"})
                    continue
                end = {"outcome": "stale", "why": o.go.cut or f"{why}: where the plate stopped is not known"}
                if o.go.dropped is not None:
                    end = {"outcome": "dropped", "why": o.go.dropped}
                self._close_locked(o.go, {"event": "outcome", "stopped": False, **end})
        return _WRITER.submit(self._save).wait(CLOSE_WAIT_S)

    def placed_open(self) -> list[_Open]:
        """The installed jobs with no end yet (the watchdog's pass looks at each: realhold.ended_unjudged)."""
        with self._lock:
            return [o for o in self._open.values() if o.session is not None]

    def _rows(self) -> tuple[list[dict], str | None, str | None]:
        """(every row: the file's of earlier boots, then this process's; why the file was not read, None: it was; this process's boot)."""
        path = self.path
        with self._lock:
            if self._read is None or (self._read.done.is_set() and self._read.error is not None):
                self._read = _READER.submit(lambda: calhist.read_log(path))
            read = self._read
        why = read.wait(READ_WAIT_S)
        with self._lock:
            boot, own = self._boot, [r.shown() for r in self._mine]
        disk = read.result if why is None and isinstance(read.result, list) else []
        return [r for r in disk if r.get("boot") != boot] + own, why, boot

    def _coverage(self, by_job: dict[str, list[dict]], unread: str | None, boot: str | None) -> dict:
        first = next(iter(by_job.values()), [{}])[0]
        return {
            "file": str(self.path),
            "jobs": len(by_job),
            "since": _iso(first.get("t")),
            "boot": boot,
            **({"unread": unread} if unread is not None else {}),
        }

    def record(self, job: str) -> dict:
        """The job's record; ValueError `not_found` when no row names it, with how far back the journal goes and, when the earlier hub runs' rows
        were not read, that they were not and why (the job may be one of theirs)."""
        rows, unread, boot = self._rows()
        by_job = _grouped(rows)
        if job not in by_job:
            c = self._coverage(by_job, unread, boot)
            held = f"{c['jobs']} jobs since {c['since']}" if by_job else "no job"
            blind = (
                "" if unread is None else f"; the rows of earlier hub runs were not read ({unread}): it may be there"
            )
            raise ValueError(f"not_found: no job {job!r} in the job journal {c['file']}, which holds {held}{blind}")
        return {**_record(job, by_job[job], boot), **({"journal": {"unread": unread}} if unread is not None else {})}

    def recent(self, n: int) -> dict:
        """The newest `n` jobs' records, newest first, the journal's coverage, and a `note` when a target is not enough to tell them apart.
        `power`: the newest `n` power rows (enable, release, clear, reboot), newest first, as `job --list` shows them."""
        rows, unread, boot = self._rows()
        by_job = _grouped(rows)
        jobs = [_record(j, by_job[j], boot) for j in list(by_job)[-n:][::-1]]
        alike = len({str(r["target"]) for r in jobs}) < len(jobs)
        power = [r for r in reversed(rows) if r.get("kind") == "power"][:n]
        return {
            "jobs": jobs,
            "power": power,
            "journal": self._coverage(by_job, unread, boot),
            **({"note": SAME_TARGET} if alike else {}),
        }


def _grouped(rows: list[dict]) -> dict[str, list[dict]]:
    """job -> its rows, in the order the jobs began. A row the file holds twice counts once: a write that failed after its line went in (its fsync)
    is made again."""
    out: dict[str, list[dict]] = {}
    for r in rows:
        if isinstance(job := r.get("job"), str) and r not in (mine := out.setdefault(job, [])):
            mine.append(r)
    return out


def _record(job: str, rows: list[dict], boot: str | None) -> dict:
    """{job, status, outcome?, stopped?, reason?, by, t, target, evidence}. status: ended (an outcome row), not_sent (a refused row), running (an
    intent of this process's, with neither: the hold or the watchdog's next pass writes its end), unknown (an intent of an earlier boot with
    neither: it may have been sent, and what it did is not known; nothing later fills it in but a row of this very job)."""
    first = rows[0]
    end = next((r for r in rows if r.get("event") == "outcome"), None)
    refusal = next((r for r in rows if r.get("event") == "refused"), None)
    if end is not None:
        said: dict = {"status": "ended", "outcome": end.get("outcome"), "stopped": bool(end.get("stopped"))}
    elif refusal is not None:
        said = {"status": "not_sent", "reason": refusal.get("reason")}
    else:
        said = {"status": "running" if boot is not None and first.get("boot") == boot else "unknown"}
    return {
        "job": job,
        **said,
        "by": first.get("by"),
        "t": first.get("t"),
        "target": first.get("target"),
        "evidence": rows,
    }


def verb(live, page, msg: dict) -> None:
    """`job JOB`: that job's record; `job` or `job --list [N]`: the newest N (LIST_N) and the journal's coverage. A read: any state, no lease,
    nothing driven."""
    job, n = msg.get("job"), msg.get("list")
    if job is not None and n is not None:
        raise ValueError("job: a job id or --list N, not both")
    if job is not None:
        if not isinstance(job, str):
            raise ValueError(f"job: an id is a string (`<boot>-<n>`, as a move's reply gives it), not {job!r}")
        data = live.jobs.record(job)
    else:
        if n is not None and not is_int(n):
            raise ValueError(f"job: --list takes a whole number, not {n!r}")
        data = live.jobs.recent(LIST_N if n is None else n)
    live._out({"type": "job", "to": page, "id": msg.get("id"), "ok": True, "data": data})
