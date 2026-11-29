"""X41b (tools/lanewatch.sh): while the legs are energized (state enabling/on/stopped, or a drive on), a run is under way, or the daemon does not
answer (unsafe: it may be stalling), every lane job tree is demoted (taskpolicy -b -p, descendants included: -p on a parent does not reach its
running children, measured on macOS 25); back to normal (-B) once neither holds. The unreachable edge is logged once each way. Nothing is stopped,
held or signalled: the job keeps running. The status comes from a fake legs daemon; taskpolicy is a fake that logs its calls."""

from __future__ import annotations

import json
import os
import socket
import stat
import subprocess
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
WATCH = ROOT / "tools" / "lanewatch.sh"
ENDPOINTS = ROOT / "deploy" / "endpoints.json"
OFF = {"state": "off", "drives": ["off"] * 6, "fault": "", "run": {"phase": "done"}}


class Legs:
    def __init__(self, status: dict | None):
        self.status = status
        legs = self

        class H(BaseHTTPRequestHandler):
            def do_GET(self):  # noqa: N802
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
    """A lane job's tree: a shell whose command line holds /tmp/sp2-run- (as lane jobs do), and a child sleep."""
    run = f"/tmp/sp2-run-test-{os.getpid()}-{time.monotonic_ns()}"
    p = subprocess.Popen(["sh", "-c", "sleep 120 & wait", run])
    time.sleep(0.3)
    child = subprocess.run(["pgrep", "-P", str(p.pid)], capture_output=True, text=True).stdout.split()
    return p, [int(c) for c in child]


def _env(tmp: Path, url: str, ticks: int) -> dict:
    return {**os.environ, "SP2_LEGS_STATUS_URL": url, "SP2_LANEWATCH_PERIOD": "0.1", "SP2_LANEWATCH_TICKS": str(ticks),
            "SP2_LANEWATCH_TASKPOLICY": str(tmp / "taskpolicy"), "SP2_LANEWATCH_DIR": str(tmp / "watch"), "FAKE_TP_LOG": str(tmp / "tp.log")}


def _calls(tmp: Path) -> str:
    log = tmp / "tp.log"
    return log.read_text() if log.exists() else ""


def _log(tmp: Path) -> str:
    log = tmp / "watch" / "lanewatch.log"
    return log.read_text() if log.exists() else ""


def _watch_while(tmp: Path, status: dict | None, change_at: float | None = None, after: dict | None = None):
    """One watcher run: the status is `status`, and from `change_at` s on it is `after` (the watcher's state is per run)."""
    _fake_taskpolicy(tmp)
    legs = Legs(status)
    w = subprocess.Popen(["sh", str(WATCH)], env=_env(tmp, legs.url, 30))
    try:
        if change_at is not None:
            time.sleep(change_at)
            legs.status = after
        assert w.wait(timeout=30) == 0
        return _calls(tmp)
    finally:
        legs.close()


def test_a_driving_legs_demote_the_job_tree_including_its_child_and_release_it_when_safe(tmp_path):
    job, children = _job(tmp_path)
    try:
        on = {"state": "on", "drives": ["on"] * 6, "fault": "", "run": {"phase": "running"}}
        calls = _watch_while(tmp_path, on, change_at=0.8, after=OFF)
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
    for status in ({"state": "stopped", "drives": ["off"] * 6, "run": {"phase": "done"}},
                   {"state": "off", "drives": ["off", "on", "off", "off", "off", "off"], "run": {"phase": "done"}}):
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
    """Down mid-run (demoted, logged once), back on the same port and off (released, the answering edge logged once)."""
    _fake_taskpolicy(tmp_path)
    job, _ = _job(tmp_path)
    s = socket.socket()
    s.bind(("127.0.0.1", 0))
    port = s.getsockname()[1]
    s.close()
    legs = Legs(OFF)
    legs.server.shutdown()  # start with nothing answering: the first tick is the down edge
    legs.server.server_close()
    try:
        w = subprocess.Popen(["sh", str(WATCH)], env=_env(tmp_path, f"http://127.0.0.1:{port}/api/status", 30))
        time.sleep(0.8)  # down: demoted
        srv = ThreadingHTTPServer(("127.0.0.1", port), legs._handler)
        threading.Thread(target=srv.serve_forever, daemon=True).start()
        time.sleep(0.8)  # back, off: released (the server stays up until the watcher is done: a second down edge would be logged)
        assert w.wait(timeout=30) == 0
        srv.shutdown()
        srv.server_close()
        log = _log(tmp_path)
        assert log.count("daemon unreachable") == 1 and log.count("daemon answering again") == 1, log
        calls = _calls(tmp_path)
        assert f"-b -p {job.pid}" in calls and f"-B -p {job.pid}" in calls, calls
        assert calls.index(f"-b -p {job.pid}") < calls.index(f"-B -p {job.pid}")
        assert job.poll() is None
    finally:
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
    """Its code: no STOP, no hard kill, no python, no jq, no machine address (the address comes from deploy/endpoints.json)."""
    code = [line for line in WATCH.read_text().splitlines() if line.strip() and not line.lstrip().startswith("#")]
    text = "\n".join(code)
    assert "STOP" not in text and "kill -9" not in text and "kill -TERM" not in text and "kill -INT" not in text
    assert "python" not in text and "jq" not in text and "100.118" not in WATCH.read_text()
    assert "felix" in ENDPOINTS.read_text()


def _endpoints(tmp: Path, legsd_live: bool) -> Path:
    """A one-line-per-service table (the real file's shape) with legsd live or retired, the real hub on 8731."""
    live = ', "live": true' if legsd_live else ""
    f = tmp / ("ep-live.json" if legsd_live else "ep-retired.json")
    f.write_text("\n".join([
        '{"schema": "sp2.endpoints/1", "hosts": {"felix": {"ip": "100.118.39.104", "ssh": "x"}},',
        ' "services": {',
        '  "real": {"host": "felix", "port": 8731, "bind": "tailnet", "label": "com.stewart2.real"},',
        f'  "legsd": {{"host": "felix", "port": 8740, "bind": "tailnet", "retire": "P1.8"{live}}}',
        ' }}',
    ]))
    return f


def test_the_status_source_is_legsd_while_the_table_marks_it_live_and_the_real_hub_after(tmp_path):
    def url(ep: Path) -> str:
        r = subprocess.run(["sh", str(WATCH), "--print-url"], env={**os.environ, "SP2_ENDPOINTS": str(ep)},
                           capture_output=True, text=True, timeout=20)
        assert r.returncode == 0, r.stderr
        return r.stdout.strip()
    assert url(_endpoints(tmp_path, True)) == "http://100.118.39.104:8740/api/status"
    assert url(_endpoints(tmp_path, False)) == "http://100.118.39.104:8731/api/deploy"
    real = subprocess.run(["sh", str(WATCH), "--print-url"], env={**os.environ, "SP2_LANEWATCH_SOURCE": "real"},
                          capture_output=True, text=True, timeout=20)
    assert real.stdout.strip() == "http://100.118.39.104:8731/api/deploy"  # an override, without touching the table


def _shape(tmp: Path, name: str, body: dict) -> str:
    f = tmp / f"{name}.json"
    f.write_text(json.dumps(body))
    return f"file://{f}"


def test_both_status_shapes_decide_the_same_way(tmp_path):
    """legsd's /api/status (state and drives at the top, a run) and the real hub's /api/deploy (its power block, no run) are read alike:
    energized is unsafe, off is safe, and an answer with no state (no session yet) is unsafe."""
    _fake_taskpolicy(tmp_path)
    cases = {
        "legsd-off": (OFF, False),
        "legsd-on": ({"state": "on", "drives": ["on"] * 6, "fault": "", "run": {"phase": "running"}}, True),
        "real-off": ({"sha": "abc", "power": {"state": "off", "drives": ["off"] * 6}}, False),
        "real-on": ({"sha": "abc", "power": {"state": "on", "drives": ["on", "off", "off", "off", "off", "off"]}}, True),
        "real-no-session": ({"sha": "abc", "uptime_s": 3.0}, True),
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
