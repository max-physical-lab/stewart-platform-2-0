"""tools/safeexit.sh (SC8, #1110): a REAL bench script that sources it hands the end state to the hub's idle park exactly once, on every way
out (normal end, `exit N`, SIGTERM), and keeps the script's own exit code; a second signal while the park is sent does not cut it short, and a
park the hub did not confirm is said and not swallowed (#1153).

A fake `uv` on PATH stands in for the client: it appends its working dir, PYTHONPATH and arguments to a log. Nothing reaches a hub."""

import os
import signal
import subprocess
import time
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parent.parent
SAFEEXIT = ROOT / "tools" / "safeexit.sh"
PARK = "run --frozen --no-sync python -m host.client --hub real --timeout 10 park --after 20 --full"


def fake_env(tmp: Path, rc: int = 0, delay: float = 0.0, reply: str = "parked") -> tuple[dict, Path]:
    """A `uv` that takes `delay` s to send the park (it says when it starts, on `<log>.sending`), logs it whole, prints `reply`, then exits `rc`."""
    bindir, log = tmp / "bin", tmp / "uv.log"
    bindir.mkdir()
    uv = bindir / "uv"
    uv.write_text(
        f'#!/bin/sh\ntouch "{log}.sending"\nsleep {delay}\necho "$PWD|$PYTHONPATH|$*" >> "{log}"\necho \'{reply}\'\nexit {rc}\n'
    )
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
    p = subprocess.Popen(
        script(f'touch "{ready}"\nwhile :; do sleep 0.1; done'),
        env=env,
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        text=True,
    )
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


def _started(p: subprocess.Popen, mark: Path) -> None:
    deadline = time.monotonic() + 20
    while not mark.exists():
        assert p.poll() is None and time.monotonic() < deadline, "never got there"
        time.sleep(0.02)


@pytest.mark.parametrize("second", [signal.SIGINT, signal.SIGTERM])
def test_a_second_signal_does_not_cut_the_park_short(tmp_path, second):
    """Ctrl-C reaches the whole foreground process group: the script and the client it is running. Both ignore it while the park is sent."""
    env, log = fake_env(tmp_path, delay=1.0)
    ready = tmp_path / "ready"
    p = subprocess.Popen(
        script(f'touch "{ready}"\nwhile :; do sleep 0.1; done'),
        env=env,
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        text=True,
        start_new_session=True,
    )
    try:
        _started(p, ready)
        os.killpg(p.pid, signal.SIGTERM)
        _started(p, Path(f"{log}.sending"))
        os.killpg(p.pid, second)
        _, err = p.communicate(timeout=20)
    finally:
        p.kill()
    assert p.returncode == 128 + signal.SIGTERM, err
    check_one_park(log)


@pytest.mark.parametrize(
    ("body", "rc", "client", "want"),
    [("true", 0, 4, 4), ("exit 7", 7, 3, 7), ("true", 0, 2, 2)],
    ids=["no hub: 0 -> 4", "timeout: 7 kept", "refused: 0 -> 2"],
)
def test_a_park_the_hub_did_not_confirm_is_said_and_not_swallowed(tmp_path, body, rc, client, want):
    env, log = fake_env(tmp_path, rc=client)
    r = subprocess.run(script(body), env=env, capture_output=True, text=True, timeout=30)
    assert r.returncode == want, r.stderr
    assert f"did not confirm `park --after 20` (client exit {client}" in r.stderr
    check_one_park(log)


@pytest.mark.parametrize(("body", "want"), [("true", 2), ("exit 7", 7)], ids=["0 -> 2", "7 kept"])
def test_a_hold_the_idle_park_will_not_park_is_said_and_not_swallowed(tmp_path, body, want):
    """#1171: the hub accepts `park --after 20` (client exit 0) but says the hold will not park by itself (a pin): before, the script exited 0 and
    the machine stayed powered and holding unseen."""
    why = '{"ok": true, "verb": "park", "result": {"park": {"why_not": "held after a Stop"}}}'
    env, log = fake_env(tmp_path, reply=why)
    r = subprocess.run(script(body), env=env, capture_output=True, text=True, timeout=30)
    assert r.returncode == want, r.stderr
    assert "will not park this hold" in r.stderr and "held after a Stop" in r.stderr
    check_one_park(log)
