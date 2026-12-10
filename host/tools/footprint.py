"""The memory a hub's process tree holds: `phys_footprint` per pid, the number macOS itself judges a process by (Activity Monitor's "Memory",
`footprint`, jetsam), and the total. Served in GET /api/deploy as `footprint` (host/tools/deployinfo.py), watched against a ceiling.

Why this number and not psutil's: `memory_full_info().uss` on macOS counts the private resident pages only; phys_footprint also counts what
the kernel compressed and swapped out and the dirty pages malloc freed but did not return ("MALLOC_* (empty)", ~320 MB of the plant's, plan
stateless-riding-goose), which is exactly what grows in a hub that sat for hours and what felix ran out of on 12-06 (#398). `rss` shrinks
when pages are compressed, so it understates both. phys_footprint is `ri_phys_footprint` of `proc_pid_rusage(RUSAGE_INFO_V2)`: one libproc call
per pid, no `task_for_pid` (the same user's processes answer; vmmap and `footprint` shell out and take a second or more, never in the
served path). Elsewhere (the library supports Linux for tests and CI) the number is psutil's `uss`, the closest the kernel gives.

The tree is this process and its descendants (psutil's `children(recursive=True)`): the workers (host/base/worker.py names theirs), the
emulator, a calibration job. camd is a service of its own, not in it. A role names each pid: "hub", "worker <factory>", "emulator", else the
program's name; a command line is read only to tell the emulator from the rest and is never served.

Growth: the lowest total over the last WINDOW_S (the "floor") is kept, and the lowest floor seen so far is the baseline; a floor GROWTH_MB above
it is logged as `footprint_growth` (again every REPEAT_S while it holds), long before the ceiling would be reached.

The ceiling (CEILING_MB) is logged when crossed, once per crossing and again every REPEAT_S while it stays crossed; nothing exits or
restarts on it yet (the budget is still being met: plan stateless-riding-goose, tier A item 8)."""

from __future__ import annotations

import ctypes
import collections
import logging
import sys
import threading
import time
from typing import Any

import psutil

from host import jsonlog
from host.base import worker

MB = 1024 * 1024
BUDGET_MB = 1000.0  # MB: the SIM and REAL hubs' process trees together at rest (the user, 12-07: "under 1 GB steady", camd not included)
HUBS = 2
HUB_BUDGET_MB = BUDGET_MB / HUBS  # MB: one hub's share; equal, since both hubs run the same program and the SIM hub's emulator is the only part only one has
# What may be held above the steady share for a while without being a fault: the lazy workers (host/base/worker.py idle=) alive at once, at their
# measured footprints (inspect: the child ~295 MB, oscar 12-10, and ~475 MB felix 12-07; the vision judge ~148 MB, 12-07 felix), each ended
# after its idle bound. The larger inspect figure is kept: a ceiling above the measured one, not a tight budget.
TRANSIENT_MB = 475.0 + 148.0
CEILING_MB = HUB_BUDGET_MB + TRANSIENT_MB  # MB: a tree above this is not steady plus its transients: a leak, or a worker that does not end (about 1.1 GB)
PERIOD_S = 10.0  # s between the watch's samples (the soak test's rate; a sample is a few ms)
REPEAT_S = 600.0  # s: a tree that stays over the ceiling is said again this often
WINDOW_S = 1800.0  # s: the floor is the lowest total over this long (a lazy worker's transient never lowers it, a leak only raises it)
GROWTH_MB = 100.0  # MB: the floor rising this far above the lowest floor seen is growth (a leak ends up above the ceiling in hours; this says so in one window)
REARM = 0.9  # a tree is "back under" below this fraction of the ceiling (one that hovers at it does not say it every sample)

RUSAGE_INFO_V2 = 2  # the macOS SDK resource header
_LOG = logging.getLogger(__name__)


class _RusageInfoV2(ctypes.Structure):
    """struct rusage_info_v2 (the macOS SDK resource header)."""

    _fields_ = [("ri_uuid", ctypes.c_uint8 * 16)] + [
        (name, ctypes.c_uint64)
        for name in (
            "ri_user_time",
            "ri_system_time",
            "ri_pkg_idle_wkups",
            "ri_interrupt_wkups",
            "ri_pageins",
            "ri_wired_size",
            "ri_resident_size",
            "ri_phys_footprint",
            "ri_proc_start_abstime",
            "ri_proc_exit_abstime",
            "ri_child_user_time",
            "ri_child_system_time",
            "ri_child_pkg_idle_wkups",
            "ri_child_interrupt_wkups",
            "ri_child_pageins",
            "ri_child_elapsed_abstime",
            "ri_diskio_bytesread",
            "ri_diskio_byteswritten",
        )
    ]


_libproc: Any = None


def _rusage(pid: int) -> int | None:
    """phys_footprint of `pid` in bytes (macOS); None when the process is gone or not ours to read."""
    global _libproc
    if _libproc is None:
        _libproc = ctypes.CDLL("/usr/lib/libproc.dylib", use_errno=True)
        _libproc.proc_pid_rusage.argtypes = [ctypes.c_int, ctypes.c_int, ctypes.c_void_p]
        _libproc.proc_pid_rusage.restype = ctypes.c_int
    info = _RusageInfoV2()
    if _libproc.proc_pid_rusage(pid, RUSAGE_INFO_V2, ctypes.byref(info)) != 0:
        return None
    return int(info.ri_phys_footprint)


def footprint_bytes(p: psutil.Process) -> int | None:
    """The process's memory as the system judges it: phys_footprint on macOS, psutil's uss elsewhere; None: it ended, or is not readable."""
    try:
        if sys.platform == "darwin":
            return _rusage(p.pid)
        return int(p.memory_full_info().uss)
    except (psutil.Error, OSError):
        return None


def _role(p: psutil.Process, named: dict[int, str]) -> str:
    if p.pid in named:
        return f"worker {named[p.pid]}"
    try:
        # (matched here and never served: a command line may carry a path or a token)
        cmd = p.cmdline()
        if "host.emu.emulator" in cmd:
            return "emulator"
        if any(a.startswith("multiprocessing.resource_tracker") or "resource_tracker" in a for a in cmd):
            return "resource_tracker"  # (the multiprocessing module's own child, ~10 MB, once a spawn worker has been made)
        if any("multiprocessing.spawn" in a for a in cmd):
            return "spawned child"  # (a spawn process no Worker names: the wall gate's, host/safety/wallgate.py)
        return p.name()
    except (psutil.Error, OSError):
        return "gone"


def sample(root: psutil.Process | None = None) -> dict:
    """The tree of `root` (this process) now: {processes: [{pid, role, mb}], total_mb, budget_mb, ceiling_mb, over, at}. A process that ended
    between the listing and its read is left out."""
    me = root or psutil.Process()
    named = worker.children()
    rows = []
    try:
        tree = [me, *me.children(recursive=True)]
    except psutil.Error:
        tree = [me]
    for p in tree:
        b = footprint_bytes(p)
        if b is not None:
            rows.append({"pid": p.pid, "role": "hub" if p.pid == me.pid else _role(p, named), "mb": round(b / MB, 1)})
    total = round(sum(r["mb"] for r in rows), 1)
    return {"processes": rows, "total_mb": total, "budget_mb": HUB_BUDGET_MB, "ceiling_mb": CEILING_MB, "over": total > CEILING_MB, "at": time.time()}


class Watch:
    """A thread sampling the tree every PERIOD_S (`last` is the newest) and saying so (jsonlog event `footprint_over_ceiling`) when it crosses the ceiling."""

    def __init__(
        self,
        period_s: float = PERIOD_S,
        ceiling_mb: float = CEILING_MB,
        repeat_s: float = REPEAT_S,
        take=sample,
        window_s: float = WINDOW_S,
        growth_mb: float = GROWTH_MB,
    ):
        self.period_s, self.ceiling_mb, self.repeat_s, self.take = period_s, ceiling_mb, repeat_s, take
        self.window_s, self.growth_mb = window_s, growth_mb
        self.last: dict | None = None
        self._over_since: float | None = None  # monotonic: when the tree went over and was last said (None: it is under)
        self._recent: collections.deque[tuple[float, float]] = collections.deque()  # (monotonic, total_mb) over the last WINDOW_S
        self._since = 0.0  # monotonic of the first sample: a floor is judged only over a full window
        self.baseline: float | None = None  # the lowest floor seen
        self._grown_at: float | None = None  # monotonic: when growth was last said (None: not growing)
        self._stop = threading.Event()
        self._thread = threading.Thread(target=self._run, name="footprint", daemon=True)

    def start(self) -> None:
        self._thread.start()

    def stop(self) -> None:
        self._stop.set()
        self._thread.join(5)

    def _run(self) -> None:
        while not self._stop.is_set():
            try:
                self.step()
            except Exception as e:  # noqa: BLE001 a watch that cannot sample is said once per period, never a reason for the hub to stop
                jsonlog.event(_LOG, logging.WARNING, "footprint_not_sampled", f"footprint: not sampled ({type(e).__name__}: {e})")
            self._stop.wait(self.period_s)

    def step(self, now: float | None = None) -> dict:
        """One sample, judged against the ceiling (`now`: monotonic, for a test)."""
        s = self.last = self.take()
        now = time.monotonic() if now is None else now
        total = s["total_mb"]
        if total >= self.ceiling_mb:
            if self._over_since is None or now - self._over_since >= self.repeat_s:
                self._over_since = now
                top = sorted(s["processes"], key=lambda r: -r["mb"])
                jsonlog.event(
                    _LOG,
                    logging.WARNING,
                    "footprint_over_ceiling",
                    f"footprint: the hub's process tree holds {total:.0f} MB, over its ceiling of {self.ceiling_mb:.0f} MB "
                    f"({', '.join(f'{r["role"]} {r["mb"]:.0f}' for r in top[:5])})",
                    total_mb=total,
                    ceiling_mb=self.ceiling_mb,
                    processes=s["processes"],
                )
        elif total < REARM * self.ceiling_mb:
            self._over_since = None
        self._judge_growth(now, total, s)
        return s

    def _judge_growth(self, now: float, total: float, s: dict) -> None:
        if not self._recent:
            self._since = now
        self._recent.append((now, total))
        while self._recent[0][0] < now - self.window_s:
            self._recent.popleft()
        if now - self._since < self.window_s:
            return  # (not a full window yet: the start-up climb is not growth)
        floor = min(t for _, t in self._recent)
        self.baseline = floor if self.baseline is None else min(self.baseline, floor)
        if floor - self.baseline < self.growth_mb:
            self._grown_at = None
        elif self._grown_at is None or now - self._grown_at >= self.repeat_s:
            self._grown_at = now
            top = sorted(s["processes"], key=lambda r: -r["mb"])
            jsonlog.event(
                _LOG,
                logging.WARNING,
                "footprint_growth",
                f"footprint: the hub's lowest memory over {self.window_s / 60:.0f} min is {floor:.0f} MB, {floor - self.baseline:.0f} MB above the lowest seen "
                f"({self.baseline:.0f} MB): it is growing ({', '.join(f'{r["role"]} {r["mb"]:.0f}' for r in top[:5])})",
                floor_mb=floor,
                baseline_mb=self.baseline,
                processes=s["processes"],
            )
