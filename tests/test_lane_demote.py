"""tools/lanewatch.sh: while the legs are energized (the hub's `energized`, the one predicate: host/tools/deployinfo.py), a run is under way, or the daemon does not
answer (unsafe: it may be stalling), every lane job tree is demoted (taskpolicy -b -p, descendants included: -p on a parent does not reach its
running children, measured on macOS 25); back to normal (-B) once neither holds. The unreachable edge is logged once each way. Nothing is stopped
or held: the job keeps running (--continue-stopped's one-time SIGCONT is the only signal, and is not on this path). The status comes from a fake legs daemon; taskpolicy is a fake that logs its calls."""

from __future__ import annotations

import json
import os
import re
import socket
import stat
import subprocess
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

from tests.lane_harness import run_marker
from tests.waiting import wait_until

ROOT = Path(__file__).resolve().parent.parent
WATCH = ROOT / "tools" / "lanewatch.sh"
ENDPOINTS = ROOT / "deploy" / "ops.json"
OFF = {"state": "off", "drives": ["off"] * 6, "energized": False, "fault": "", "run": {"phase": "done"}}


class Legs:
    def __init__(self, status: dict | None):
        self.status = status
        self.reads = 0
        legs = self

        class H(BaseHTTPRequestHandler):
            def do_GET(self):
                legs.reads += 1
                body = json.dumps(legs.status).encode()
                self.send_response(200)
                self.send_header("Content-Type", "application/json")
                self.send_header("Content-Length", str(len(body)))
                self.end_headers()
                self.wfile.write(body)

            def log_message(self, *a):
                pass

        self._handler = H
        self.server = ThreadingHTTPServer(("127.0.0.1", 0), H)
        self.url = f"http://127.0.0.1:{self.server.server_address[1]}/api/status"
        threading.Thread(target=self.server.serve_forever, daemon=True).start()

    def close(self):
        self.server.shutdown()
        self.server.server_close()


def _fake_taskpolicy(tmp: Path) -> Path:
    tp = tmp / "taskpolicy"
    tp.write_text('#!/bin/sh\necho "$@" >>"$FAKE_TP_LOG"\n')
    tp.chmod(tp.stat().st_mode | stat.S_IXUSR)
    return tp


def _job(tmp: Path):
    """A lane job's tree: a shell whose command line holds the run marker (as lane jobs do), and a child sleep."""
    run = f"{run_marker()}test-{os.getpid()}-{time.monotonic_ns()}"
    p = subprocess.Popen(["sh", "-c", "sleep 120 & wait", run])
    children: list[int] = []

    def forked() -> bool:  # the job's child sleep: forked once the shell is up
        children[:] = [int(c) for c in subprocess.run(["pgrep", "-P", str(p.pid)], capture_output=True, text=True).stdout.split()]
        return bool(children)

    wait_until(forked, 10, "the job's child sleep")
    return p, children


def _env(tmp: Path, url: str, ticks: int) -> dict:
    return {
        **os.environ,
        "SP2_LEGS_STATUS_URL": url,
        "SP2_LANEWATCH_PERIOD": "0.1",
        "SP2_LANEWATCH_TICKS": str(ticks),
        "SP2_LANEWATCH_TASKPOLICY": str(tmp / "taskpolicy"),
        "SP2_LANEWATCH_DIR": str(tmp / "watch"),
        "FAKE_TP_LOG": str(tmp / "tp.log"),
        "SP2_LANEWATCH_MATCH": f"{run_marker()}test-{os.getpid()}-",
    }  # this test's jobs (_job), not the machine's real lanes


def _calls(tmp: Path) -> str:
    log = tmp / "tp.log"
    return log.read_text() if log.exists() else ""


def _log(tmp: Path) -> str:
    log = tmp / "watch" / "lanewatch.log"
    return log.read_text() if log.exists() else ""


def _watch_while(tmp: Path, status: dict | None, demoted_pid: int | None = None, after: dict | None = None):
    """One watcher run: the status is `status`, and once the watcher has demoted `demoted_pid` (seen in its taskpolicy calls,
    not on a clock: a slow watcher start must not lose the demotion) it becomes `after` (the watcher's state is per run)."""
    _fake_taskpolicy(tmp)
    legs = Legs(status)
    w = subprocess.Popen(["sh", str(WATCH)], env=_env(tmp, legs.url, 30))
    try:
        if after is not None:
            wait_until(lambda: f"-b -p {demoted_pid}" in _calls(tmp), 20, f"the watcher to demote pid {demoted_pid}")
            legs.status = after
        assert w.wait(timeout=30) == 0
        return _calls(tmp)
    finally:
        legs.close()


def test_a_driving_legs_demote_the_job_tree_including_its_child_and_release_it_when_safe(tmp_path):
    job, children = _job(tmp_path)
    try:
        on = {"state": "on", "drives": ["on"] * 6, "energized": True, "fault": "", "run": {"phase": "running"}}
        calls = _watch_while(tmp_path, on, demoted_pid=job.pid, after=OFF)
        assert f"-b -p {job.pid}" in calls, calls
        for c in children:
            assert f"-b -p {c}" in calls, calls  # the descendant too: -p on the parent does not reach it
        assert f"-B -p {job.pid}" in calls, calls  # back to normal once off, in the same run
        assert calls.index(f"-b -p {job.pid}") < calls.index(f"-B -p {job.pid}")
        assert job.poll() is None  # the job was never stopped
    finally:
        job.kill()
        job.wait()


def test_stopped_legs_and_an_enabled_drive_both_demote(tmp_path):
    for status in (
        {"state": "stopped", "drives": ["off"] * 6, "energized": True, "run": {"phase": "done"}},
        {"state": "off", "drives": ["off", "on", "off", "off", "off", "off"], "energized": True, "run": {"phase": "done"}},
        {"state": "fault", "drives": ["off", "tripped", "off", "off", "off", "off"], "energized": True, "run": {"phase": "done"}},
    ):
        job, _ = _job(tmp_path)
        try:
            calls = _watch_while(tmp_path, status)
            assert f"-b -p {job.pid}" in calls, (status, calls)
        finally:
            job.kill()
            job.wait()
            (tmp_path / "tp.log").unlink(missing_ok=True)


def test_an_unreachable_daemon_is_unsafe_and_logged_once_per_edge(tmp_path):
    """Demote, never stop: an unreachable daemon may be stalling, so its jobs are demoted; the edge is logged once, not every tick."""
    _fake_taskpolicy(tmp_path)
    job, children = _job(tmp_path)
    try:
        s = socket.socket()
        s.bind(("127.0.0.1", 0))
        port = s.getsockname()[1]
        s.close()
        w = subprocess.run(["sh", str(WATCH)], env=_env(tmp_path, f"http://127.0.0.1:{port}/api/status", 6), timeout=60)
        assert w.returncode == 0
        calls = _calls(tmp_path)
        assert f"-b -p {job.pid}" in calls, calls
        for c in children:
            assert f"-b -p {c}" in calls, calls
        assert _log(tmp_path).count("daemon unreachable") == 1, _log(tmp_path)  # once for the down edge, not per tick
        assert job.poll() is None  # demoted, not stopped
    finally:
        job.kill()
        job.wait()


def test_a_daemon_that_goes_down_and_comes_back_logs_each_edge_once_and_releases_the_jobs(tmp_path):
    """Down mid-run (demoted, logged once), back on the same port and off (released, the answering edge logged once).
    Each step waits for the watcher's observable state (its log, its taskpolicy calls), never for a clock. The watcher runs
    until the test stops it, so its tick budget never ends the run before the server comes up."""
    _fake_taskpolicy(tmp_path)
    job, _ = _job(tmp_path)
    s = socket.socket()
    s.bind(("127.0.0.1", 0))
    port = s.getsockname()[1]
    s.close()
    legs = Legs(OFF)
    legs.server.shutdown()  # start with nothing answering: the first tick is the down edge
    legs.server.server_close()
    srv = None
    w = subprocess.Popen(["sh", str(WATCH)], env=_env(tmp_path, f"http://127.0.0.1:{port}/api/status", 1000))
    try:
        wait_until(lambda: "daemon unreachable" in _log(tmp_path), 20, "the down edge logged")
        wait_until(lambda: f"-b -p {job.pid}" in _calls(tmp_path), 20, "the job demoted while down")
        srv = ThreadingHTTPServer(("127.0.0.1", port), legs._handler)
        threading.Thread(target=srv.serve_forever, daemon=True).start()
        wait_until(lambda: "daemon answering again" in _log(tmp_path), 20, "the up edge logged")
        wait_until(lambda: f"-B -p {job.pid}" in _calls(tmp_path), 20, "the job released once off")
        log = _log(tmp_path)  # the server stays up until the watcher is stopped: a second down edge would be logged
        assert log.count("daemon unreachable") == 1 and log.count("daemon answering again") == 1, log
        calls = _calls(tmp_path)
        assert calls.index(f"-b -p {job.pid}") < calls.index(f"-B -p {job.pid}")
        assert job.poll() is None
    finally:
        w.terminate()
        w.wait(timeout=10)
        if srv is not None:
            srv.shutdown()
            srv.server_close()
        job.kill()
        job.wait()


def test_a_read_with_no_answer_logs_where_its_second_went_and_the_return_counts_the_reads_that_missed(tmp_path):
    """#807: a failed read left only "unreachable", so nothing said whether its second went on the way to the hub or waiting on it; and the time
    from that line to "answering again" held the watcher's own demotion pass, read as the hub's silence. Here the hub takes the first two reads
    and answers neither within curl's second: connected, no first byte."""
    _fake_taskpolicy(tmp_path)
    reads: list[int] = []

    class Held(BaseHTTPRequestHandler):
        def do_GET(self):
            reads.append(1)
            if len(reads) <= 2:
                time.sleep(2.0)  # past curl's 1 s, then the connection closes with nothing sent
                return
            body = json.dumps(OFF).encode()
            self.send_response(200)
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)

        def log_message(self, *a):
            pass

    srv = ThreadingHTTPServer(("127.0.0.1", 0), Held)
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    try:
        w = subprocess.run(["sh", str(WATCH)], env=_env(tmp_path, f"http://127.0.0.1:{srv.server_address[1]}/api/status", 3), timeout=60)
        assert w.returncode == 0
    finally:
        srv.shutdown()
        srv.server_close()
    log = _log(tmp_path)
    clocks = re.search(r"curl exit 28: connect ([\d.]+)s, first byte ([\d.]+)s, total ([\d.]+)s", log)
    assert clocks, log
    connect, first_byte, total = (float(v) for v in clocks.groups())
    assert 0 < connect < 0.9 and first_byte == 0 and total >= 0.9, log
    assert "daemon answering again (reads without an answer: 2)" in log, log


def test_the_down_line_carries_a_control_connect_to_another_port_of_the_same_address(tmp_path):
    """#807: 7 of the 11 reads that timed out never connected within the second, and the hub's own record shows nothing for them: the path to the address, or
    the hub's accept? The down line reads a control at once, the connect time to another service of the same address (sshd, here a listener of the test)."""
    _fake_taskpolicy(tmp_path)
    ctl = socket.socket()
    ctl.bind(("127.0.0.1", 0))
    ctl.listen(4)
    cport = ctl.getsockname()[1]
    dead = socket.socket()  # (a port nothing listens on: the hub's)
    dead.bind(("127.0.0.1", 0))
    port = dead.getsockname()[1]
    dead.close()
    env = {**_env(tmp_path, f"http://127.0.0.1:{port}/api/status", 1), "SP2_LANEWATCH_CONTROL": str(cport)}
    try:
        assert subprocess.run(["sh", str(WATCH)], env=env, timeout=60, check=False).returncode == 0
    finally:
        ctl.close()
    got = re.search(rf"control 127\.0\.0\.1:{cport} connect ([\d.]+)s", _log(tmp_path))
    assert got and float(got.group(1)) > 0, _log(tmp_path)


def test_the_hub_is_read_while_a_demotion_pass_is_under_way(tmp_path):
    """#911: a pass over the lane jobs takes 8-13 s on a loaded Mac, and run between reads it left the hub unread that long, so the log showed
    the pass as the hub's silence. Here taskpolicy holds the first pass until the test lets go; the reads go on meanwhile."""
    tp = _fake_taskpolicy(tmp_path)
    hold = tmp_path / "hold"
    hold.write_text("")
    tp.write_text(f'#!/bin/sh\necho "$@" >>"$FAKE_TP_LOG"\nwhile [ -e "{hold}" ]; do sleep 0.05; done\n')
    job, _ = _job(tmp_path)
    legs = Legs({**OFF, "energized": True})
    w = subprocess.Popen(["sh", str(WATCH)], env=_env(tmp_path, legs.url, 1000))
    try:
        wait_until(lambda: "-b -p " in _calls(tmp_path), 20, "the first pass to reach taskpolicy")
        at = legs.reads
        wait_until(lambda: legs.reads >= at + 5, 10, "five more reads while the pass is held")
        assert _calls(tmp_path).count("-b -p ") == 1, _calls(tmp_path)  # still inside that one pass, and no second one beside it
        legs.status = OFF
        hold.unlink()
        wait_until(lambda: f"-B -p {job.pid}" in _calls(tmp_path), 20, "the job released once off")
    finally:
        hold.unlink(missing_ok=True)
        w.terminate()
        w.wait(timeout=10)
        legs.close()
        job.kill()
        job.wait()


def test_off_legs_leave_the_jobs_alone(tmp_path):
    job, _ = _job(tmp_path)
    try:
        calls = _watch_while(tmp_path, OFF)
        assert calls == "", calls  # safe from the start: nothing demoted, nothing to restore
    finally:
        job.kill()
        job.wait()


def test_the_watchdog_never_stops_holds_or_signals_a_job_and_reads_no_python_or_address(tmp_path):
    """Its code: no STOP, no hard kill, no python, no machine address (the address comes from deploy/ops.json). jq is allowed: it reads
    the hub's status JSON (the header says why), and it is the one JSON reader the deploy scripts use."""
    code = [line for line in WATCH.read_text().splitlines() if line.strip() and not line.lstrip().startswith("#")]
    text = "\n".join(code)
    assert "STOP" not in text and "kill -9" not in text and "kill -TERM" not in text and "kill -INT" not in text
    assert "python" not in text and "100.118" not in WATCH.read_text()
    assert "felix" in ENDPOINTS.read_text()


def test_the_status_source_is_the_real_hub(tmp_path):
    """The URL comes from the table's real hub (/api/deploy); a stale legsd row, even marked live, is not read (legsd is retired)."""
    ep = tmp_path / "ep.json"
    ep.write_text(
        "\n".join(
            [
                '{"schema": "hwc.ops/1", "hosts": {"felix": {"ip": "100.118.39.104", "ssh": "x"}},',
                ' "services": {',
                '  "real": {"host": "felix", "port": 8731, "bind": "tailnet", "label": "com.stewart2.real"},',
                '  "legsd": {"host": "felix", "port": 8749, "bind": "tailnet", "live": true}',
                " }}",
            ]
        )
    )
    r = subprocess.run(["sh", str(WATCH), "--print-url"], env={**os.environ, "SP2_ENDPOINTS": str(ep)}, capture_output=True, text=True, timeout=20)
    assert r.returncode == 0, r.stderr
    assert r.stdout.strip() == "http://100.118.39.104:8731/api/deploy"


def _shape(tmp: Path, name: str, body: dict) -> str:
    f = tmp / f"{name}.json"
    f.write_text(json.dumps(body))
    return f"file://{f}"


def test_the_hub_energized_key_decides_and_nothing_else(tmp_path):
    """The one predicate is served as /api/deploy's `energized`; the watchdog reads that key and no other: a fault with a tripped drive is
    energized (demoted), off is safe, and an answer whose `energized` is absent or not a bool (no session yet) is unsafe."""
    cases = {
        "hub-off": ({"sha": "abc", "energized": False, "power": {"state": "off", "drives": ["off"] * 6}}, False),
        "hub-on": ({"sha": "abc", "energized": True, "power": {"state": "on", "drives": ["on", "off", "off", "off", "off", "off"]}}, True),
        "hub-fault-tripped": ({"sha": "abc", "energized": True, "power": {"state": "fault", "drives": ["off", "tripped", "off", "off", "off", "off"]}}, True),
        "hub-no-session": ({"sha": "abc", "uptime_s": 3.0}, True),
        "hub-not-a-bool": ({"sha": "abc", "energized": "false"}, True),
    }
    for name, (body, unsafe) in cases.items():
        d = tmp_path / name
        d.mkdir()
        _fake_taskpolicy(d)
        w = subprocess.run(["sh", str(WATCH)], env=_env(d, _shape(tmp_path, name, body), 1), capture_output=True, text=True, timeout=30)
        assert w.returncode == 0, (name, w.stderr)
        log = _log(d)
        assert ("lane processes demoted to background QoS (status:" in log) == unsafe, (name, log)


def test_a_restart_after_a_demotion_releases_the_jobs_it_finds_demoted(tmp_path):
    """The marker a demoting instance leaves: the next instance starts demoted, and its first safe tick restores the jobs."""
    _fake_taskpolicy(tmp_path)
    job, children = _job(tmp_path)
    try:
        (tmp_path / "watch").mkdir()
        (tmp_path / "watch" / "lanewatch.demoted").write_text("")
        calls = _watch_while(tmp_path, OFF)
        assert f"-B -p {job.pid}" in calls, calls
        for c in children:
            assert f"-B -p {c}" in calls, calls
        assert not (tmp_path / "watch" / "lanewatch.demoted").exists()
        assert job.poll() is None
    finally:
        job.kill()
        job.wait()
