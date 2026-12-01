"""deploy/install.sh lanewatch (the watchdog as a felix service): install retires an ad hoc watchdog named by its pid file and loads the
service, status reports it, --uninstall restores the lane jobs the watchdog left demoted. Shims, as tests/test_deploy_scripts.py: nothing is
loaded into launchd. Split from test_deploy_scripts.py (the 300-line rule)."""

import os
import plistlib
import subprocess
import threading
from pathlib import Path

from tests.lane_harness import run_marker

ROOT = Path(__file__).resolve().parent.parent
DEPLOY = ROOT / "deploy"


def shims(tmp: Path, **scripts: str) -> dict:
    """PATH with these commands first (each a sh script body); every call is appended to tmp/calls."""
    b = tmp / "bin"
    b.mkdir(exist_ok=True)
    for name, body in scripts.items():
        f = b / name
        f.write_text(f'#!/bin/sh\necho "{name} $*" >> {tmp}/calls\n{body}\n')
        f.chmod(0o755)
    return {**os.environ, "PATH": f"{b}:{os.environ['PATH']}"}


def _lanewatch_env(tmp: Path) -> dict:
    loaded = tmp / "loaded"
    lc = f'case "$1" in print) [ -e {loaded} ] ;; bootstrap) : > {loaded} ;; bootout) rm -f {loaded} ;; esac'
    return {**shims(tmp, launchctl=lc), "HOME": str(tmp), "SP2_STATE_DIR": str(tmp / "s")}


def _run_install(env: dict, *args: str) -> subprocess.CompletedProcess:
    return subprocess.run(["sh", str(DEPLOY / "install.sh"), "lanewatch", *args], env=env, capture_output=True, text=True, timeout=60)


def _adhoc(tmp: Path, argv: list[str]) -> subprocess.Popen:
    """A stand-in for an ad hoc watchdog: a shell whose command line is argv (the pid file names it)."""
    (tmp / "tmp/sp2").mkdir(parents=True, exist_ok=True)
    p = subprocess.Popen(["sh", "-c", "sleep 120; :", *argv])  # two commands: the shell stays, and its command line keeps argv
    (tmp / "tmp/sp2/lanewatch.pid").write_text(str(p.pid))
    threading.Thread(target=p.wait, daemon=True).start()  # reaped once it dies: in production launchd reaps the ad hoc one
    return p


def test_install_lanewatch_retires_the_ad_hoc_watchdog_and_loads_the_service(tmp_path):
    env = _lanewatch_env(tmp_path)
    adhoc = _adhoc(tmp_path, ["lanewatch.sh"])  # its command line names lanewatch.sh, as the ad hoc one's does
    try:
        r = _run_install(env, "status")
        assert r.returncode == 0 and "installed: no" in r.stdout and "loaded: no" in r.stdout, r.stdout
        r = _run_install(env)
        assert r.returncode == 0, r.stdout + r.stderr
        assert "is retired" in r.stdout
        assert adhoc.wait(timeout=15) is not None  # the ad hoc one is gone
        dest = tmp_path / "Library/LaunchAgents/com.stewart2.lanewatch.plist"
        p = plistlib.loads(dest.read_bytes())
        assert p["Label"] == "com.stewart2.lanewatch"
        assert p["ProgramArguments"][1] == f"{tmp_path}/deploy/real/tools/lanewatch.sh"
        assert p["EnvironmentVariables"]["SP2_LANEWATCH_DIR"] == f"{tmp_path}/tmp/sp2"
        assert (tmp_path / "tmp/sp2").is_dir()
        r = _run_install(env, "status")
        assert "installed:" in r.stdout and "loaded: yes" in r.stdout, r.stdout
        assert "bootstrap" in (tmp_path / "calls").read_text()
    finally:
        adhoc.kill()
        adhoc.wait()


def test_install_lanewatch_never_kills_a_pid_that_is_not_a_lanewatch(tmp_path):
    """The pid file can outlive its process and the pid be reused: a process whose command line does not name lanewatch.sh is left alone."""
    env = _lanewatch_env(tmp_path)
    other = _adhoc(tmp_path, ["unrelated-job"])
    try:
        r = _run_install(env)
        assert r.returncode == 0, r.stdout + r.stderr
        assert "is retired" not in r.stdout
        assert other.poll() is None  # still running
    finally:
        other.kill()
        other.wait()


def test_uninstall_lanewatch_restores_the_lane_jobs_it_leaves_demoted(tmp_path):
    """After the watchdog is unloaded, every lane job tree goes back to normal QoS (taskpolicy -B -p): nothing is left throttled."""
    env = _lanewatch_env(tmp_path)
    tp = tmp_path / "taskpolicy"
    tp.write_text('#!/bin/sh\necho "$@" >>"$FAKE_TP_LOG"\n')
    tp.chmod(0o755)
    env = {**env, "SP2_LANEWATCH_TASKPOLICY": str(tp), "FAKE_TP_LOG": str(tmp_path / "tp.log")}
    job = subprocess.Popen(["sh", "-c", "sleep 120; :", f"{run_marker()}uninstall-{os.getpid()}-{id(tp)}"])
    threading.Thread(target=job.wait, daemon=True).start()
    try:
        assert _run_install(env).returncode == 0
        r = _run_install(env, "--uninstall")
        assert r.returncode == 0, r.stdout + r.stderr
        calls = (tmp_path / "tp.log").read_text()
        assert f"-B -p {job.pid}" in calls, calls
        assert job.poll() is None  # restored, not stopped
        assert not (tmp_path / "Library/LaunchAgents/com.stewart2.lanewatch.plist").exists()
    finally:
        job.kill()

