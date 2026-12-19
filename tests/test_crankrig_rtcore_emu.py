"""max-physical-lab/stewart-platform-2-0#1427: a crank-level rig on sp2-daemon's runner. The daemon plays no crank stream (RtMachine.send,
max-physical-lab/stewart-platform-2-0#1490), so the runner ticks only the platform's Host. Attaching the crank rig's Engine to it is refused by
name, in the caller's thread. Until this fix the attach went through, the runner's thread read the platform Host's fields on the Engine
(`_mirror_host`: `host.ticks`), died, and told the drives to stop. The runner and the platform Host it ticks are left as they were."""

from __future__ import annotations

from pathlib import Path

import pytest

from host.cranklevel.rigengine import Engine
from host.rtclient.machine import RtMachine
from host.served.realsession import Session
from host.served.rtrun import RtRunner
from host.session import machsel
from tests.emufix import SCALE, powered
from tests.rtstub import sp2_daemon_binary


def test_a_crank_rig_on_the_daemon_runner_is_refused_by_name_and_the_runner_lives_on(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("SP2_RTCORE", "1")
    monkeypatch.setenv("SP2_STATE_DIR", str(tmp_path / "state"))
    monkeypatch.setenv("SP2_CALIBRATION", str(tmp_path / "cal.json"))
    sp2_daemon_binary()
    s = Session.open(machsel.parse("emu"), scale=SCALE, emu=powered({"booted": True, "seed": 3}), prepare=False)
    try:
        runner = s.runner
        assert isinstance(s.machine, RtMachine) and isinstance(runner, RtRunner)
        host = runner.host
        s.clock.sleep(1.0)
        refused: str | None = None
        try:
            Engine(s, runs_dir=str(tmp_path), machine="emu")
        except NotImplementedError as e:
            refused = str(e)
        s.clock.sleep(1.0)  # (telemetry keeps coming: a runner ticking the Engine dies on its next frame)
        assert runner.failed is None and not s.log.events("host_died"), runner.failed
        assert refused is not None and "crank stream" in refused, refused
        assert runner.host is host and runner.thread is not None and runner.thread.is_alive()
    finally:
        s.close()
