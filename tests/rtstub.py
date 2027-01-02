"""What an rtcore test needs of the daemon. rt_machine: RtMachine's own constructor on a placeholder device the test never opens (open() is
what starts sp2-daemon, so a test that drives the daemon opens its own machine, tests/test_rtclient_e2e.py; #1284). sp2_daemon_binary: the
daemon a test that does drive it runs (#1455). BuildingEnv: host/rtclient/env.py as a session's launch sees it in a test run, so a session that
launches the daemon gets a current one too (#1332). trip_jump_guard: the daemon's own guard trip, for a test of what follows one."""

import shutil
import subprocess
from collections.abc import Callable
from pathlib import Path
from typing import Any

import pytest

from core import paths
from host.base.clock import Clock
from host.base.eventlog import EventLog
from host.link.calmodel import IDENTITY, Calib
from host.rtclient import env as rtenv
from host.rtclient.conn import RtClient
from host.rtclient.daemonbin import Binary
from host.rtclient.machine import RtMachine
from tests import built


def sp2_daemon_binary() -> Path:
    """The daemon an rtcore test runs: the one the #1383 stamp check calls current for HEAD (host/rtclient/env.py binary(), the one reader of
    the stamp). When it is missing or its stamp names another key, deploy/build-rtcore.sh builds it (the script that owns the key and the
    stamp; it refuses a dirty rtcore/ tree, and says so). Still not current after that (a SP2_DAEMON_BIN naming an old build), the test fails
    with the record's reason: a stale daemon is never run (#1455), and a node with no Rust toolchain fails with the fix, not a skip (#1283).
    The rig the daemon will read (--rig) is judged first, with the model's freshness judge: a stale rig refuses with its line (#1473)."""
    built.rig_path()
    found = rtenv.binary()
    if found.present and found.stale is None:
        return found.path
    if not shutil.which("cargo") and not (Path.home() / ".cargo" / "bin" / "cargo").is_file():
        pytest.fail(
            f"the sp2-daemon for these tests is not current ({found.stale or f'missing: {found.path}'}) and there is no cargo on this node to "
            "build it (#1283). Fix: install rustup (https://rustup.rs), then rustup toolchain install <channel in rust-toolchain.toml> --profile minimal -c rustfmt -c clippy"
        )
    ran = subprocess.run(
        ["sh", str(paths.ROOT / "deploy" / "build-rtcore.sh")], cwd=paths.ROOT, capture_output=True, text=True
    )
    found = rtenv.binary()
    if ran.returncode != 0 or not found.present or found.stale is not None:
        pytest.fail(
            f"sh deploy/build-rtcore.sh left no current sp2-daemon for these tests (rc {ran.returncode}; the daemon is {found.path}, "
            f"{found.stale or 'missing'}): {ran.stderr.strip() or ran.stdout.strip()}"
        )
    return found.path


def trip_jump_guard(client: RtClient) -> None:
    """Trips the daemon's crank guard by a real trajectory: 0.1 s at the commanded pose (a start anywhere else is refused, "discontinuous
    start"), then a step of 10 mm in z (about 5 deg of crank in one spacing, against the guard's 2 deg a tick)."""
    held = client.latest_telemetry()
    assert held is not None, "the daemon has sent no telemetry"
    rest = list(held.pose)
    stepped = [*rest[:2], rest[2] + 10.0, *rest[3:]]
    client.load_trajectory(1, 1.0 / 400.0, [rest] * 40 + [stepped] * 20)
    client.rpc("start_trajectory", {"traj_id": 1})


def rt_machine(
    calib: Calib,
    *,
    clock: Clock | None = None,
    log: EventLog | None = None,
    binary: Path = Path("sp2-daemon"),
) -> RtMachine:
    """RtMachine(device, calib, record, clock=, log=) on the placeholder device (not run here).
    The daemon is named the way SP2_DAEMON_BIN names one (source env), so its record is the path given."""
    return RtMachine("/dev/null", calib, Binary("env", binary, present=binary.is_file()), clock=clock, log=log)


def daemon_binary() -> Binary:
    """The record of the current daemon an rtcore test drives (sp2_daemon_binary builds it if it must)."""
    return Binary("env", sp2_daemon_binary(), present=True)


class AuxRtMachine(RtMachine):
    """The rtcore machine with sp2-daemon stood in for at its RPC, for the AUX path (the ESP32-C3 behind the G474): each `aux` RPC's text
    goes to `answer`, which may feed the ESP's lines back (`link.feed`) or raise ValueError, the daemon's refusal as RtMachine's RPC
    raises it. `sent`: every RPC, (cmd, params), in order; any other RPC is refused."""

    def __init__(
        self, answer: Callable[[str], None], *, clock: Clock | None = None, log: EventLog | None = None
    ) -> None:
        super().__init__("/dev/null", IDENTITY, Binary("env", Path("sp2-daemon"), present=False), clock=clock, log=log)
        self.answer = answer
        self.sent: list[tuple[str, dict[str, Any] | None]] = []

    def _call_rpc(self, cmd: str, params: dict[str, Any] | None = None) -> str:
        self.sent.append((cmd, params))
        if cmd != "aux" or params is None:
            raise ValueError(f"{cmd}: not stood in for here (tests/rtstub.py AuxRtMachine)")
        self.answer(str(params["text"]))
        return ""


class BuildingEnv:
    """host/rtclient/env.py as host/session/machsel.py sees it in a test run (tests/conftest.py installs it): every name is the module's, read
    when asked (a test's monkeypatch of the module holds), except `binary`. A session that launches the daemon asks machsel's `binary` (only
    after `enabled` chose rtcore), and resolution alone never builds: a job copy has no rtcore/target and a node's cache may lack HEAD's key,
    so every session-path test failed `sp2-daemon binary not found` unless another test of the process had built it (#1332). Here a
    resolved daemon (the cache's or the checkout's) that is missing or stale is built by sp2_daemon_binary, with its refusals (no cargo, a
    stale rig); a current one is returned as resolved, and so is one SP2_DAEMON_BIN names: the caller chose it (a test that stands in
    RtMachine names a placeholder file, tests/test_real_raw_log_required.py). A run on the Python runner never asks, so it never builds."""

    def __getattr__(self, name: str) -> Any:
        return getattr(rtenv, name)

    @staticmethod
    def binary() -> Binary:
        found = rtenv.binary()
        if found.source == "env" or (found.present and found.stale is None):
            return found
        sp2_daemon_binary()
        return rtenv.binary()
