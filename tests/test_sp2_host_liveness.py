"""deploy/sp2-host.sh (#375): a hub that stops answering is stopped, and a stop launchd asks for ends even when the hub cannot take TERM.
12-05: the REAL hub wedged at 100% CPU for 9 min unseen; launchd's TERM did not stop it, launchd killed only the wrapper, and the next hub
died on bind. The shims: uv is the hub (WEDGED ignores TERM, as a starved python did), curl its probe."""

import signal
import subprocess
import time

from tests.deploy_harness import shims
from tests.test_deploy_scripts import DEPLOY

UP = "echo 'inet 100.118.39.104 netmask 0xffffffff'"
WEDGED = "trap '' TERM; sleep 60"  # (the hub's python, which never runs its TERM handler)
POLITE = "trap 'exit 143' TERM; sleep 60 & wait"  # (a hub that stops on TERM)
ANSWERS_ONCE = 'n=$(cat "$(dirname "$0")/../probes" 2>/dev/null || echo 0); echo $((n + 1)) > "$(dirname "$0")/../probes"; [ "$n" -eq 0 ]'
KNOBS = "SP2_WAIT_S=1\nSP2_PROBE_S=1\nSP2_PROBE_FAILS=2\nSP2_STOP_GRACE_S=1\n"


def _env(tmp, uv, curl):
    state = tmp / "state"
    (state / "env").mkdir(parents=True)
    (state / "env" / "sim.env").write_text(
        "SP2_MACHINE=emu\n" + KNOBS
    )  # (the knobs go in the env file: sp2-host.sh drops the caller's SP2_*)
    return {
        **shims(tmp, ifconfig=UP, uv=uv, curl=curl, gh="exit 1"),
        "SP2_STATE_DIR": str(state),
        "CRASH_REPO": "none/none",
    }


def _wait_hub_running(tmp, p, deadline_s=60.0):
    """Block until the wrapper's child is running: <state>/crashes/sim.run holds `pid=` for the child and, once it runs, `pid=` for its own child (the
    shim's `sleep`, which the wedged shim starts after `trap '' TERM`). A TERM sent earlier (a fixed sleep, #447) lands before the wrapper's trap or the
    shim's, on a loaded machine, and the stop is then 143 or -15, not the KILL (137) these tests assert."""
    run = tmp / "state" / "crashes" / "sim.run"
    end = time.monotonic() + deadline_s
    while time.monotonic() < end:
        if p.poll() is not None:
            raise AssertionError(f"the wrapper ended before its hub ran (status {p.returncode}): {p.stderr.read()}")
        if run.exists() and run.read_text().count("pid=") >= 2:
            return
        time.sleep(0.05)
    raise AssertionError(
        f"the wrapper's hub was not running after {deadline_s} s: {run.read_text() if run.exists() else 'no run file'}"
    )


def test_a_hub_that_stops_answering_is_killed_and_filed_as_a_crash(tmp_path):
    t0 = time.monotonic()
    r = subprocess.run(
        ["sh", str(DEPLOY / "sp2-host.sh"), "sim"],
        env=_env(tmp_path, WEDGED, ANSWERS_ONCE),
        capture_output=True,
        text=True,
        timeout=40,
    )
    assert r.returncode == 70, r.stderr
    assert "has not answered /api/deploy for 2 s" in r.stderr and time.monotonic() - t0 < 20
    assert any((tmp_path / "state" / "crashes").glob("sim.crashes"))  # (crashreport counted it)


def test_a_hub_that_never_answered_is_not_probed_to_death(tmp_path):
    """(a hub still warming has not answered yet: only a hub that has answered and then stops is stopped)"""
    p = subprocess.Popen(
        ["sh", str(DEPLOY / "sp2-host.sh"), "sim"],
        env=_env(tmp_path, POLITE, "exit 7"),
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        text=True,
    )
    time.sleep(5)
    assert p.poll() is None
    p.send_signal(signal.SIGTERM)
    assert p.wait(timeout=10) == 143  # (a stop launchd asked for, taken by the hub: no crash)


def test_launchds_stop_ends_a_hub_that_cannot_take_term(tmp_path):
    p = subprocess.Popen(
        ["sh", str(DEPLOY / "sp2-host.sh"), "sim"],
        env=_env(tmp_path, WEDGED, "exit 7"),
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        text=True,
    )
    _wait_hub_running(tmp_path, p)
    t0 = time.monotonic()
    p.send_signal(signal.SIGTERM)
    assert p.wait(timeout=15) == 137 and time.monotonic() - t0 < 10  # (KILLed after the grace: 128 + 9)
    assert (
        subprocess.run(["pgrep", "-f", f"{tmp_path}/bin/uv"], capture_output=True).returncode == 1
    )  # (nothing of it left)


def test_a_kill_after_the_grace_is_filed_and_a_bad_knob_is_refused(tmp_path):
    p = subprocess.Popen(
        ["sh", str(DEPLOY / "sp2-host.sh"), "sim"],
        env=_env(tmp_path, WEDGED, "exit 7"),
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        text=True,
    )
    _wait_hub_running(tmp_path, p)
    p.send_signal(signal.SIGTERM)
    assert p.wait(timeout=15) == 137
    assert (
        tmp_path / "state" / "crashes" / "sim.crashes"
    ).exists()  # (a hub that needed KILL is a wedge: counted, filed)
    bad = tmp_path / "bad"
    bad.mkdir()
    env = _env(bad, POLITE, "exit 7")
    (bad / "state" / "env" / "sim.env").write_text("SP2_MACHINE=emu\nSP2_WAIT_S=1\nSP2_PROBE_S=0\n")
    r = subprocess.run(["sh", str(DEPLOY / "sp2-host.sh"), "sim"], env=env, capture_output=True, text=True, timeout=30)
    assert r.returncode == 78 and "every=0 is not a whole number" in r.stderr
