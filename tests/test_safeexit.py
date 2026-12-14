"""tools/safeexit.sh (SC8, #1110): a REAL bench script that sources it hands the end state to the hub's idle park exactly once, on every way
out (normal end, `exit N`, SIGTERM), and keeps the script's own exit code.

A fake `uv` on PATH stands in for the client: it appends its working dir, PYTHONPATH and arguments to a log. Nothing reaches a hub."""

import os
import signal
import subprocess
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
SAFEEXIT = ROOT / "tools" / "safeexit.sh"
PARK = "run --frozen --no-sync python -m host.client --hub real park --after 20 --full"


def fake_env(tmp: Path) -> tuple[dict, Path]:
    bindir, log = tmp / "bin", tmp / "uv.log"
    bindir.mkdir()
    uv = bindir / "uv"
    uv.write_text(f'#!/bin/sh\necho "$PWD|$PYTHONPATH|$*" >> "{log}"\necho parked\n')
    uv.chmod(0o755)
    return {**os.environ, "PATH": f"{bindir}:{os.environ['PATH']}"}, log


def script(body: str) -> list[str]:
    return ["bash", "-c", f'. "{SAFEEXIT}"\n{body}']


def parks(log: Path) -> list[str]:
    return log.read_text().splitlines() if log.exists() else []


def check_one_park(log: Path) -> None:
    lines = parks(log)
    assert len(lines) == 1, lines
    cwd, pythonpath, args = lines[0].split("|")
    assert Path(cwd).resolve() == ROOT  # the client of the release the file lives in
    assert pythonpath == cwd
    assert args == PARK


def test_normal_exit_parks_once(tmp_path):
    env, log = fake_env(tmp_path)
    r = subprocess.run(script("echo work"), env=env, capture_output=True, text=True, timeout=30)
    assert r.returncode == 0, r.stderr
    check_one_park(log)
    assert "parked" in r.stderr  # (the reply is logged on stderr, never read)


def test_exit_code_kept(tmp_path):
    env, log = fake_env(tmp_path)
    r = subprocess.run(script("echo work\nexit 7\necho never"), env=env, capture_output=True, text=True, timeout=30)
    assert r.returncode == 7, r.stderr
    assert "never" not in r.stdout
    check_one_park(log)


def test_failing_command_under_errexit(tmp_path):
    env, log = fake_env(tmp_path)
    r = subprocess.run(script("set -e\nfalse\necho never"), env=env, capture_output=True, text=True, timeout=30)
    assert r.returncode == 1, r.stderr
    assert "never" not in r.stdout
    check_one_park(log)


def test_sigterm_parks_once(tmp_path):
    env, log = fake_env(tmp_path)
    ready = tmp_path / "ready"
    p = subprocess.Popen(script(f'touch "{ready}"\nwhile :; do sleep 0.1; done'), env=env, stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True)
    try:
        deadline = time.monotonic() + 20
        while not ready.exists():
            assert time.monotonic() < deadline, "script never started"
            time.sleep(0.05)
        p.send_signal(signal.SIGTERM)
        out, err = p.communicate(timeout=20)
    finally:
        p.kill()
    assert p.returncode == 128 + signal.SIGTERM, err
    check_one_park(log)
