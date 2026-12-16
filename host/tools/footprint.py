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

The limits are the user's (12-11), and they are for the two hubs' trees TOGETHER: idle under BUDGET_MB, heavy use under HEAVY_MB; there is no
per-hub share (a SIM hub idles near 570 MB with its emulator and a REAL one near 390, so half of each limit is no one's number). The watch
reads each sibling hub's own tree from its GET /api/deploy (`footprint.total_mb`, read only, one call per sample; a sibling that does not
answer is left out and named) and judges the sum: over HEAVY_MB is logged as `footprint_over_ceiling` (once per crossing, again every
REPEAT_S while it stays crossed), a combined floor over BUDGET_MB as `footprint_over_idle` (the floor is the idle number: a lazy worker's
transient never lowers it). Nothing exits or restarts on either (plan stateless-riding-goose, tier A item 8)."""

from __future__ import annotations

import ctypes
import collections
import json
import logging
import sys
import threading
import time
import urllib.request
from collections.abc import Callable
from typing import Any

import psutil

from host import jsonlog
from host.base import worker

MB = 1024 * 1024
BUDGET_MB = (
    1000.0  # MB: the SIM and REAL hubs' process trees together idle (the user, 12-11: "閒置1GB以下"; camd not included)
)
HEAVY_MB = 1500.0  # MB: the two trees together under heavy use (the user, 12-11: "高度使用1.5GB以下"): a recorded run, a compile, an inspect, the judge
PEER_TIMEOUT_S = (
    1.0  # s: a sibling hub that does not answer its /api/deploy within this is left out of the sum (and named)
)
PERIOD_S = 10.0  # s between the watch's samples (the soak test's rate; a sample is a few ms)
REPEAT_S = 600.0  # s: a tree that stays over the ceiling is said again this often
WINDOW_S = 1800.0  # s: the floor is the lowest total over this long (a lazy worker's transient never lowers it, a leak only raises it)
GROWTH_MB = 100.0  # MB: the floor rising this far above the lowest floor seen is growth (a leak ends up above the ceiling in hours; this says so in one window)
REARM = 0.9  # a tree is "back under" below this fraction of the ceiling (one that hovers at it does not say it every sample)

RUSAGE_INFO_V2 = 2  # the macOS SDK resource header
_LOG = logging.getLogger(__name__)


class RusageInfoV2(ctypes.Structure):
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
    info = RusageInfoV2()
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
    """The tree of `root` (this process) now: {processes: [{pid, role, mb}], total_mb, at}. A process that ended between the listing and its
    read is left out. The limits are the two hubs' together (the Watch's), so a tree alone is not "over"."""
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
    return {"processes": rows, "total_mb": total, "at": time.time()}


def peer_total(origin: str, timeout: float = PEER_TIMEOUT_S) -> float | None:
    """A sibling hub's own tree in MB, read from its GET /api/deploy (`footprint.total_mb`); None when it does not answer or says nothing."""
    try:
        with urllib.request.urlopen(origin + "/api/deploy", timeout=timeout) as r:
            return float(json.load(r)["footprint"]["total_mb"])
    except (
        OSError,
        ValueError,
        KeyError,
        TypeError,
    ):  # (urllib's errors are OSErrors; a body that is not the hub's JSON is a ValueError)
        return None


def peers_of(
    origins: dict[str, str], read: Callable[[str], float | None] = peer_total
) -> Callable[[], dict[str, float | None]]:
    """The Watch's `peers`: each sibling hub's name -> its tree's MB now (None: it did not answer)."""
    return lambda: {name: read(origin) for name, origin in origins.items()}


class Watch:
    """A thread sampling the tree every PERIOD_S (`last` is the newest) and the sibling hubs' (`peers`), and saying so (jsonlog events
    `footprint_over_ceiling`, `footprint_over_idle`, `footprint_growth`) when the two hubs together cross a limit or this tree grows."""

    def __init__(
        self,
        period_s: float = PERIOD_S,
        ceiling_mb: float = HEAVY_MB,
        repeat_s: float = REPEAT_S,
        take: Callable[[], dict] = sample,
        window_s: float = WINDOW_S,
        growth_mb: float = GROWTH_MB,
        peers: Callable[[], dict[str, float | None]] = dict,
        idle_mb: float = BUDGET_MB,
    ):
        self.period_s = period_s
        self.ceiling_mb = ceiling_mb
        self.repeat_s = repeat_s
        self.take = take
        self.window_s = window_s
        self.growth_mb = growth_mb
        self.peers = peers
        self.idle_mb = idle_mb
        self.last: dict | None = None
        self._first = threading.Lock()  # one asker takes the sample before the thread's first
        self.together_mb: float | None = None  # this tree and the answering siblings' now
        self.over_since: float | None = (
            None  # monotonic: when the two went over the ceiling and it was last said (None: they are under)
        )
        self.idle_at: float | None = (
            None  # monotonic: when the combined floor over the idle limit was last said (None: it is not)
        )
        self._recent: collections.deque[tuple[float, float, float]] = (
            collections.deque()
        )  # (monotonic, this tree, together) over the last WINDOW_S
        self._since = 0.0  # monotonic of the first sample: a floor is judged only over a full window
        self.baseline: float | None = None  # the lowest floor seen (this tree)
        self._grown_at: float | None = None  # monotonic: when growth was last said (None: not growing)
        self._stop = threading.Event()
        self._thread = threading.Thread(target=self._run, name="footprint", daemon=True)

    def latest(self) -> dict:
        """The tree as last sampled (at most period_s old while the thread runs); before its first sample, one taken now, by one asker."""
        with self._first:
            if self.last is None:
                self.last = self.take()
            return self.last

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
                jsonlog.event(
                    _LOG, logging.WARNING, "footprint_not_sampled", f"footprint: not sampled ({type(e).__name__}: {e})"
                )
            self._stop.wait(self.period_s)

    def step(self, now: float | None = None) -> dict:
        """One sample, judged against the limits (`now`: monotonic, for a test)."""
        s = self.last = self.take()
        now = time.monotonic() if now is None else now
        total = s["total_mb"]
        theirs = self.peers()
        together = self.together_mb = total + sum(v for v in theirs.values() if v is not None)
        who = ", ".join(
            [
                f"this hub {total:.0f}",
                *(f"{n} {v:.0f}" if v is not None else f"{n} not read" for n, v in theirs.items()),
            ]
        )
        if together >= self.ceiling_mb:
            if self.over_since is None or now - self.over_since >= self.repeat_s:
                self.over_since = now
                top = sorted(s["processes"], key=lambda r: -r["mb"])
                jsonlog.event(
                    _LOG,
                    logging.WARNING,
                    "footprint_over_ceiling",
                    f"footprint: the hubs' process trees hold {together:.0f} MB together ({who}), over their ceiling of {self.ceiling_mb:.0f} MB "
                    f"(this hub: {', '.join(f'{r["role"]} {r["mb"]:.0f}' for r in top[:5])})",
                    total_mb=total,
                    together_mb=together,
                    peers=theirs,
                    ceiling_mb=self.ceiling_mb,
                    processes=s["processes"],
                )
        elif together < REARM * self.ceiling_mb:
            self.over_since = None
        self._judge_window(now, total, together, who, s)
        return s

    def _judge_window(self, now: float, total: float, together: float, who: str, s: dict) -> None:
        if not self._recent:
            self._since = now
        self._recent.append((now, total, together))
        while self._recent[0][0] < now - self.window_s:
            self._recent.popleft()
        if now - self._since < self.window_s:
            return  # (not a full window yet: the start-up climb is neither growth nor idle)
        top = sorted(s["processes"], key=lambda r: -r["mb"])
        floor = min(t for _, t, _ in self._recent)
        self.baseline = floor if self.baseline is None else min(self.baseline, floor)
        if floor - self.baseline < self.growth_mb:
            self._grown_at = None
        elif self._grown_at is None or now - self._grown_at >= self.repeat_s:
            self._grown_at = now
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
        idle = min(g for _, _, g in self._recent)
        if idle <= self.idle_mb:
            self.idle_at = None
        elif self.idle_at is None or now - self.idle_at >= self.repeat_s:
            self.idle_at = now
            jsonlog.event(
                _LOG,
                logging.WARNING,
                "footprint_over_idle",
                f"footprint: the hubs' lowest memory together over {self.window_s / 60:.0f} min is {idle:.0f} MB, over the idle limit of {self.idle_mb:.0f} MB "
                f"(now: {who})",
                idle_mb=idle,
                limit_mb=self.idle_mb,
                processes=s["processes"],
            )
