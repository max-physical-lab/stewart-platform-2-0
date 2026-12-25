"""A hub on the emulated machine as a process of its own, for the move-job acceptance tests (tests/test_move_job_emu.py,
tests/test_move_job_control_emu.py): started, stopped and killed as a deployed hub is, on a state directory that outlives it, with the
dispatch tap (tests/daemontap.py) between it and its daemon.

Its hands are the public ones only: `python -m host.client` for every command and lookup, `host.client.api.Client` pages that hold the lease
and move, the frames an observing page reads, the journal file the move-job contract names (`<state>/jobs.jsonl`) and the tap's record of
the trajectories the daemon was told to start. Nothing of the host's own state is read.

Waits are bounded on the hub's link clock (the frames' `t`, the emulator's time: #1848), with a wall cap that is a hang guard only
(tests/realws.py `loaded`)."""

from __future__ import annotations

import json
import os
import signal
import socket
import subprocess
import sys
import threading
import time
from collections.abc import Callable
from pathlib import Path

import numpy as np

from host.client.api import START, Client
from host.client.digest import digest
from tests.deploy_harness import MODES_HOLD
from tests.emufix import SCALE
from tests.realws import loaded
from tests.waiting import Budget

ROOT = Path(__file__).resolve().parents[1]
JOURNAL = "jobs.jsonl"  # the move-job contract's journal, in the hub's state directory
STARTS = (
    "start_trajectory",
    "start_recovery",
)  # the daemon commands that start a trajectory (tests/daemontap.py TRACKED)
TRANSIENT = ("booting", "enabling", "clearing", "releasing", "stopping")  # power states that end by themselves
STEPS = 8  # `next` commands a bring-up may take
CLI_S = 120.0  # host.client --timeout: s to connect and for a command to take effect
SLOW = 0.03  # share of the fastest move: a Move that stays under way for many link seconds (stopped or killed part way)
UNDER_WAY = 0.05  # a Move's progress (frame host.move.progress) that shows it installed and running


def free_port() -> int:
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        return s.getsockname()[1]


def healthy(d: dict) -> bool:
    """A status digest of a machine on with nothing wrong (tests/test_fault_matrix_emu.py's rule)."""
    return d["power"] == "on" and not d["fault"] and not d.get("lost") and not d.get("held")


def seen(d: dict) -> dict:
    return {k: d[k] for k in ("t", "power", "drives", "fault", "next", "lost", "held", "waiting", "busy") if d.get(k)}


def same(pose, want, tol: float = 1e-6) -> bool:
    try:
        return bool(np.allclose(np.asarray(pose, float), np.asarray(want, float), atol=tol))
    except (TypeError, ValueError):
        return False


def under_way(f: dict) -> bool:
    """A frame of a Move installed and running, well before its end."""
    m = f["host"]["move"]
    return m is not None and UNDER_WAY <= m["progress"] < 0.9


def real_daemon() -> Path:
    """The current daemon for this checkout, built when missing or stale (tests/rtstub.py): the one the tap runs behind it."""
    from tests.rtstub import sp2_daemon_binary  # (setup only: which binary to launch)

    return sp2_daemon_binary()


def _kill_group(pgid: int) -> None:
    """SIGKILL to every process of the group; nothing when none is left to kill (macOS says PermissionError for dead ones not reaped yet)."""
    try:
        os.killpg(pgid, signal.SIGKILL)
    except (ProcessLookupError, PermissionError):
        pass


class Hub:
    """One hub at a time on `root/state`; `start` again after `stop` or `kill` is its restart. `observer` is a page of the current hub that
    never claims (the frames every wait reads)."""

    def __init__(self, root: Path) -> None:
        self.root, self.state, self.tap = root, root / "state", root / "dispatch.jsonl"
        self.state.mkdir(parents=True, exist_ok=True)
        self.launcher = root / "sp2-daemon-tap"
        self.launcher.write_text(f"#!/bin/sh\nexec '{sys.executable}' -I '{ROOT / 'tests' / 'daemontap.py'}' \"$@\"\n")
        self.launcher.chmod(0o755)
        self.daemon = real_daemon()
        self.proc: subprocess.Popen | None = None
        self.observer: Client | None = None
        self.port = 0
        self.lives = 0

    @property
    def url(self) -> str:
        return f"http://127.0.0.1:{self.port}"

    def env(self) -> dict[str, str]:
        return {
            **os.environ,
            "SP2_STATE_DIR": str(self.state),
            "SP2_CALIBRATION": str(self.state / "calibration.json"),
            "SP2_ROUTINES_DIR": str(self.state / "routines"),
            "SP2_DAEMON_BIN": str(self.launcher),
            "SP2_ACC_DAEMON": str(self.daemon),
            "SP2_ACC_TAP": str(self.tap),
        }

    def start(self) -> None:
        """`python -m host.server` on the emulated machine (cold, its supply on), in a process group of its own; returns once a page has its
        hello and the machine's first frame. As root it runs without root's right to pass a file's mode (MODES_HOLD)."""
        assert self.proc is None, "a hub is already up"
        self.port, self.lives = free_port(), self.lives + 1
        argv = [sys.executable, "-m", "host.server", str(self.port), "--machine", "emu", "--scale", f"{SCALE:g}"]
        argv += ["--powered", "--log", str(self.state / "link.jsonl")]
        with (self.root / f"hub-{self.lives}.err").open("w") as err:
            self.proc = subprocess.Popen(
                [*MODES_HOLD, *argv],
                cwd=ROOT,
                env=self.env(),
                stdin=subprocess.DEVNULL,
                stdout=subprocess.DEVNULL,
                stderr=err,
                start_new_session=True,
            )
        self.observer = self.page()
        self.observer.frame(timeout=loaded(120))

    def page(self, who: str | None = None) -> Client:
        """A new page of the current hub (its hello in hand), asked again while the hub is not listening yet."""
        budget = Budget(loaded(300))
        while True:
            assert self.proc is not None and self.proc.poll() is None, f"the hub exited ({self.why()})"
            try:
                return Client(self.url, loaded(240), who=who)
            except (OSError, TimeoutError) as e:
                assert not budget.out(), f"no page of the hub at {self.url}: {e!r} ({self.why()})"
                time.sleep(0.5)

    def why(self) -> str:
        """The hub's last stderr lines (its own words for a failure)."""
        try:
            lines = (self.root / f"hub-{self.lives}.err").read_text().splitlines()
        except OSError:
            return "no stderr"
        return " | ".join(lines[-6:])

    def reconnect(self) -> None:
        """The observing page closed and a new one opened (a reconnecting client)."""
        self._drop_observer()
        self.observer = self.page()

    def _drop_observer(self) -> None:
        if self.observer is not None:
            self.observer.close()
            self.observer = None

    def stop(self) -> None:
        """The hub ended as a deploy ends it (TERM: its own close), then whatever of its group is left."""
        assert self.proc is not None
        self._drop_observer()
        self.proc.send_signal(signal.SIGTERM)
        try:
            self.proc.wait(loaded(120))
        finally:
            self._reap()

    def kill(self) -> None:
        """The hub's whole process group killed at once (SIGKILL: host, emulator, daemon and tap, no close of any)."""
        assert self.proc is not None
        _kill_group(self.proc.pid)
        self.proc.wait(loaded(60))
        self._drop_observer()
        self._reap()

    def _reap(self) -> None:
        assert self.proc is not None
        _kill_group(self.proc.pid)
        if self.proc.poll() is None:
            self.proc.wait(loaded(60))
        self.proc = None

    def close(self) -> None:
        if self.proc is not None:
            self.kill()

    # ---- what the hub says ----
    def digest(self, f: dict) -> dict:
        assert self.observer is not None
        return digest(f, self.observer.hello())

    def frame(self) -> dict:
        assert self.observer is not None
        return self.observer.frame(fresh=True, timeout=loaded(30))

    def watch(self, pred: Callable[[dict], bool], link_s: float, what: str) -> dict:
        """The first frame for which `pred(frame)` holds within `link_s` of the hub's link time; AssertionError naming the last one."""
        assert self.observer is not None
        t0, box = self.observer.frame(timeout=loaded(30))["t"], {}

        def look(f: dict) -> bool:
            box["last"] = f
            if pred(f):
                box["hit"] = f
                return True
            return f["t"] - t0 > link_s

        self.observer.wait_for(look, loaded(link_s / SCALE * 4 + 120))
        assert "hit" in box, (
            f"{what}: not within {link_s:g} link s; last {seen(self.digest(box.get('last') or self.frame()))}"
        )
        return box["hit"]

    def home(self) -> list[float]:
        assert self.observer is not None
        return [float(x) for x in self.observer.hello()["home"]]

    def above_home(self, mm: float) -> list[float]:
        p = self.home()
        p[2] += mm
        return p

    # ---- the client on the command line ----
    def cli(self, *words: str, who: str | None = None) -> dict:
        """`python -m host.client --hub emu:<port> [--who W] WORDS --full`: its one document, with its exit code as `rc` (a hub that takes
        no `--full` on this command is asked without it)."""
        head = [sys.executable, "-m", "host.client", "--hub", f"emu:{self.port}", "--timeout", f"{CLI_S:g}"]
        head += ["--who", who] if who else []
        doc = self._run([*head, *words, "--full"])
        if not doc["ok"] and doc["error"]["code"] == "usage" and "--full" in doc["error"]["message"]:
            doc = self._run([*head, *words])
        return doc

    def _run(self, argv: list[str]) -> dict:
        p = subprocess.run(argv, cwd=ROOT, capture_output=True, text=True, timeout=loaded(CLI_S * 4 + 120))
        lines = p.stdout.strip().splitlines()
        assert lines, f"{argv[5:]}: no document (rc {p.returncode}): {p.stderr[-1500:]}"
        return {**json.loads(lines[-1]), "rc": p.returncode}

    def bring_on(self) -> None:
        """A fresh hub's machine on: the first command of `next` until it is on with nothing wrong (the cold agent of
        tests/test_fault_matrix_emu.py), then its idle park put off for the test's length (`park --after`: nothing moves)."""
        ran: list[str] = []
        for _ in range(STEPS):
            f = self.watch(
                lambda f: healthy(d := self.digest(f)) or (bool(d["next"]) and d["power"] not in TRANSIENT),
                120.0,
                f"the machine settling (ran {ran})",
            )
            d = self.digest(f)
            if healthy(d):
                break
            cmd = d["next"][0].removesuffix(" (once off)").removesuffix(" (once at rest)")
            doc = self.cli(*cmd.split())
            ran.append(cmd if doc["ok"] else f"{cmd} -> {doc['error']}")
        else:
            raise AssertionError(f"the machine did not come on by `next`: ran {ran}")
        doc = self.cli("park", "--after", "86400")
        assert doc["ok"], doc

    # ---- the tap and the journal ----
    def taps(self) -> list[dict]:
        try:
            text = self.tap.read_text()
        except FileNotFoundError:
            return []
        return [json.loads(line) for line in text.splitlines() if line.endswith("}")]

    def started(self) -> list[dict]:
        """Every trajectory start the daemon was sent, across every life of the hub (tests/daemontap.py)."""
        return [r for r in self.taps() if r["cmd"] in STARTS]

    def sent_targets(self) -> list[list[float]]:
        """The last pose of every trajectory the daemon was given whole, in order. Each came in pieces: a Stop sent meanwhile waits for one (#2042)."""
        loads = [r for r in self.taps() if r["cmd"] == "load_trajectory"]
        assert all(r["n"] <= 300 for r in loads), [(r["traj_id"], r["n"]) for r in loads]
        return [r["last"] for r in loads if r["first"] + r["n"] == r["of"]]

    def journal(self) -> list[dict]:
        """The rows of `<state>/jobs.jsonl` as a reader finds them (a torn last line left out); [] when there is no file."""
        try:
            lines = (self.state / JOURNAL).read_text().splitlines()
        except FileNotFoundError:
            return []
        rows = []
        for line in lines:
            try:
                rows.append(json.loads(line))
            except ValueError:
                continue
        return rows


def page(hub: Hub, who: str) -> Client:
    """A page named `who` that holds the lease."""
    c = hub.page(who)
    c.claim(loaded(15))
    return c


def go(c: Client, target, speed: float | None = None) -> tuple[dict, dict, dict | None]:
    """A move by page `c` to its end: (its `planned`, the client's arrival {outcome, pose, ...}, the frames' `moved` after it)."""
    t_cmd = c.frame()["t"]
    plan = c.move(target, speed, timeout=loaded(START))
    end = c.finish_move(plan, target, loaded(120), t_cmd)
    return plan, end, c.frame(fresh=True)["host"].get("moved")


def during(hub: Hub, words: tuple[str, ...], who: str) -> tuple[dict, list[dict]]:
    """`hub.cli(*words)` run while the observer keeps every frame's lease block: (its document, the lease blocks seen meanwhile)."""
    box: dict = {}
    blocks: list[dict] = []
    worker = threading.Thread(target=lambda: box.update(doc=hub.cli(*words, who=who)))
    worker.start()
    assert hub.observer is not None
    hub.observer.wait_for(
        lambda f: blocks.append(dict(f.get("lease") or {})) is None and not worker.is_alive(), loaded(900)
    )
    worker.join()
    return box["doc"], blocks


def records(doc: dict) -> list[dict]:
    """The records of a `job --list` document (its result, or the one list of records in it), newest first as the contract says."""
    assert doc["ok"], f"`job --list` failed: {doc.get('error')}"
    result = doc.get("result")
    if isinstance(result, list):
        return result
    lists = [v for v in (result or {}).values() if isinstance(v, list) and all(isinstance(r, dict) for r in v)]
    assert len(lists) == 1, f"`job --list` gave no one list of records: {result}"
    return lists[0]


def record(doc: dict) -> dict:
    """The record of a `job <id>` document (its result, or the one record in it)."""
    assert doc["ok"], f"`job <id>` failed: {doc.get('error')}"
    result = doc.get("result")
    assert isinstance(result, dict), f"`job <id>` gave no record: {doc}"
    if "status" in result:
        return result
    inner = [v for v in result.values() if isinstance(v, dict) and "status" in v]
    assert len(inner) == 1, f"`job <id>` gave no one record: {result}"
    return inner[0]


def verdict(rec: dict) -> tuple[str | None, bool]:
    """(outcome, stopped) of a record: its `outcome` as a word with `stopped` beside it, or as the moved-like block that holds both."""
    out = rec.get("outcome")
    if isinstance(out, dict):
        return out.get("outcome"), bool(out.get("stopped", False))
    return out, bool(rec.get("stopped", False))


def names(by: object, c: Client) -> bool:
    """Whether a record's `by` names page `c`: its `who`, or its page id, as the value or inside it."""
    marks = {str(m) for m in (c.who, c.you) if m is not None}
    if isinstance(by, dict):
        return any(names(v, c) for v in by.values())
    if isinstance(by, (list, tuple)):
        return any(names(v, c) for v in by)
    return not isinstance(by, bool) and isinstance(by, (str, int)) and str(by) in marks


def events(rec: dict) -> list[str]:
    return [r.get("event") for r in rec.get("evidence") or []]
