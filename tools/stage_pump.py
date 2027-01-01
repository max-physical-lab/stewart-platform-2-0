"""What a stage's runner does to the processes and pipes around it (tools/stages.py runs the stages; this is its process side): fds 0-2 valid before
the log opens, the pumps that carry a job's streams to the log and to our own fd, the wait for them once the job's group is dead, and the reaping of
the stage groups a runner killed with SIGKILL left running (its status still says `running`)."""

from __future__ import annotations

import json
import os
import subprocess
import threading
from pathlib import Path

from hwc.ops.proc import group_alive, kill_group, leader_start
from jobreg import _now  # beside this file: tools/ is not a package
from stage_status import _write_status


def std_fds_valid() -> None:
    """Fds 0-2 valid before the log is opened: a closed one is pointed at /dev/null. Otherwise the log, the lowest free fd, becomes fd 1 or 2,
    and each chunk reaches it twice (through the pump, and again through the stream itself)."""
    dev = None
    for n in (0, 1, 2):
        try:
            os.fstat(n)
        except OSError:
            dev = os.open(os.devnull, os.O_RDWR) if dev is None else dev
            os.dup2(dev, n)
    if dev is not None and dev > 2:
        os.close(dev)


def drain(pumps: list, lock: threading.Lock, log_errors: list[str], join_s: float) -> None:
    """After the stage's group is dead, wait for its pumps. One still reading after join_s seconds is held open by a detached process (a setsid'd
    descendant kept the pipe): the log cannot take the rest of that stream, so the log is marked incomplete (the stage fails) and no later chunk is
    written to it. The stream is still read and passed on, so the job never blocks."""
    for pump in pumps:
        pump.join(join_s)
    if any(pump.is_alive() for pump in pumps):
        with lock:  # (the pumps check log_errors under this lock before each write: nothing reaches the log after this)
            log_errors.append(
                "output pipe still held open by a detached process: the log has no output after this point"
            )


def same_open_file(a: int, b: int) -> bool:
    """Whether fds a and b are one open file or pipe (the caller merged them)."""
    try:
        return os.path.samestat(os.fstat(a), os.fstat(b))
    except OSError:
        return False


def pump_stream(src, fd: int, fh, counted: list, lock: threading.Lock, log_errors: list[str]) -> None:
    """One of the job's streams, to the log and to our own fd (1 or 2) as the bytes come. A log write that fails is recorded once and
    the log takes no more bytes, but the stream is still read and passed on, so the job never blocks on a full pipe."""
    while chunk := src.read1(65536):
        with lock:
            counted[0] += len(chunk)
            if not log_errors:
                try:
                    fh.write(chunk)
                    fh.flush()
                except (
                    OSError,
                    ValueError,
                ) as e:  # (a full disk or a quota: the stage fails with this, and the job still runs to its end)
                    log_errors.append(f"writing the log: {e}")
        try:
            os.write(fd, chunk)
        except OSError:  # (the reader of our stdout went away: the log still has it all)
            pass


def kill(proc: subprocess.Popen) -> None:
    kill_group(proc.pid, proc)


def alive(pid) -> bool:
    if not isinstance(pid, int):
        return False
    try:
        os.kill(pid, 0)
    except ProcessLookupError:
        return False
    except PermissionError:  # (another user's process: it exists)
        pass
    return True


def reap_orphans(out: Path) -> list[str]:
    """Kill the stage groups that a dead runner left running (its status still says `running`), and mark those stages `reaped`. A
    group is killed only when its leader is the recorded process (same pid and start time); a group whose leader is gone is left alone
    (the pid may be reused). Returns one line per record it touched."""
    msgs = []
    for f in sorted(out.glob("**/status.json")) if out.is_dir() else []:
        try:
            d = json.loads(f.read_text())
        except (OSError, ValueError):
            continue
        if alive(d.get("pid")):  # (a live runner owns its stages)
            continue
        changed = False
        for s in d.get("stages", []):
            pgid = s.get("pgid")
            if s.get("state") != "running" or not pgid:
                continue
            if not group_alive(pgid):
                note = "already gone"
            elif s.get("leader_started") and leader_start(pgid) == s["leader_started"]:
                kill_group(pgid)
                note = "killed"
            else:
                msgs.append(f"{f}: stage {s.get('n')} group {pgid} left alone: its leader is not the recorded process")
                continue
            s.update(state="reaped", ended=_now())
            changed = True
            msgs.append(f"{f}: stage {s.get('n')} of the dead runner {d.get('pid')} reaped ({note}): {s.get('cmd')}")
        if changed:
            d.update(state="interrupted", ended=_now())
            _write_status(f, d)
    return msgs
