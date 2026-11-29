"""X41b (tools/lanewatch.sh): while the legs are unsafe, every lane job tree is demoted (taskpolicy -b -p, descendants included: `-p` on a parent
does not reach its running children, measured on macOS 25); back to normal (-B) once safe. An unreachable daemon is unsafe. The status is read
from a fake legs daemon; `taskpolicy` is a fake that logs its calls. Nothing is stopped or signalled."""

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


def _watch(tmp: Path, url: str, ticks: int) -> str:
    env = {**os.environ, "SP2_LEGS_STATUS_URL": url, "SP2_LANEWATCH_PERIOD": "0.1", "SP2_LANEWATCH_TICKS": str(ticks),
           "SP2_LANEWATCH_TASKPOLICY": str(tmp / "taskpolicy"), "SP2_LANEWATCH_DIR": str(tmp / "watch"), "FAKE_TP_LOG": str(tmp / "tp.log")}
    subprocess.run(["sh", str(WATCH)], env=env, timeout=60, check=True)
    log = tmp / "tp.log"
    return log.read_text() if log.exists() else ""


def test_a_driving_legs_demote_the_job_tree_including_its_child_and_release_it_when_safe(tmp_path):
    """One watcher run: driving at first, then released (the release is seen inside the same run: the watcher's own state is per run)."""
    _fake_taskpolicy(tmp_path)
    job, children = _job(tmp_path)
    env = {**os.environ, "SP2_LANEWATCH_PERIOD": "0.1", "SP2_LANEWATCH_TICKS": "30", "SP2_LANEWATCH_TASKPOLICY": str(tmp_path / "taskpolicy"),
           "SP2_LANEWATCH_DIR": str(tmp_path / "watch"), "FAKE_TP_LOG": str(tmp_path / "tp.log")}
    legs = Legs({"state": "on", "drives": ["on"] * 6, "fault": "", "run": {"phase": "running"}})
    try:
        env["SP2_LEGS_STATUS_URL"] = legs.url
        w = subprocess.Popen(["sh", str(WATCH)], env=env)
        time.sleep(0.8)  # driving: demoted on the first ticks
        legs.status = {"state": "off", "drives": ["off"] * 6, "fault": "", "run": {"phase": "done"}}  # released
        assert w.wait(timeout=30) == 0
        calls = (tmp_path / "tp.log").read_text()
        assert f"-b -p {job.pid}" in calls, calls
        for c in children:
            assert f"-b -p {c}" in calls, calls  # the descendant too: -p on the parent does not reach it
        assert f"-B -p {job.pid}" in calls, calls  # and back to normal once safe, in the same run
        assert calls.index(f"-b -p {job.pid}") < calls.index(f"-B -p {job.pid}")
    finally:
        legs.close()
        job.kill()
        job.wait()


def test_an_unreachable_daemon_counts_as_unsafe(tmp_path):
    _fake_taskpolicy(tmp_path)
    job, _ = _job(tmp_path)
    try:
        s = socket.socket()
        s.bind(("127.0.0.1", 0))
        port = s.getsockname()[1]
        s.close()
        calls = _watch(tmp_path, f"http://127.0.0.1:{port}/api/status", 2)
        assert f"-b -p {job.pid}" in calls, calls
    finally:
        job.kill()
        job.wait()


def test_an_idle_felix_with_the_legs_off_leaves_the_jobs_alone(tmp_path):
    _fake_taskpolicy(tmp_path)
    job, _ = _job(tmp_path)
    try:
        legs = Legs({"state": "off", "drives": ["off"] * 6, "fault": "", "run": {"phase": "done"}})
        calls = _watch(tmp_path, legs.url, 3)
        assert calls == "", calls  # safe from the start: nothing to restore, nothing demoted
        legs.close()
    finally:
        job.kill()
        job.wait()


def test_the_status_fields_are_read_without_python_or_jq(tmp_path):
    """The watchdog's own path is dependency-free: state and run.phase come from grep/sed on the flat JSON (no python, no jq)."""
    code = [line for line in WATCH.read_text().splitlines() if line.strip() and not line.lstrip().startswith("#")]
    assert not any("python" in line or "jq" in line for line in code)
