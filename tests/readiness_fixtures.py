"""The readiness tests' stand-ins: an empty state tree, a session (what modegate.snapshot reads) and a real machine's live."""

from types import SimpleNamespace
from typing import Any

import pytest

from host.served import readypush
from tests.livestub import runner_stub, session_stub


@pytest.fixture(autouse=True)
def state_tree(tmp_path, monkeypatch):
    """An empty state tree: no calibration, no ladder evidence."""
    monkeypatch.setenv("SP2_STATE_DIR", str(tmp_path))
    monkeypatch.delenv("SP2_CALIBRATION", raising=False)


def readiness_session(
    power: str = "on", lost: str | None = None, camera: dict | None = None, sensor: Any = None, built: bool = False
) -> SimpleNamespace:
    """A session stand-in: what modegate.snapshot reads (its status, host, runner, ball, built twin: `built`, its planner there)."""
    host = SimpleNamespace(lost=lost, lost_camera=camera, mode=None)
    return session_stub(
        host=host,
        runner=runner_stub(sensor=sensor),
        ball="golf",
        _twin=(object(),) if built else None,
        status=lambda: SimpleNamespace(state=power),
        machine=SimpleNamespace(
            zeros_unverified=None, zeros_injected=None, lost=None, motor_supply=lambda: "on"
        ),  # (the zeros refusal Enable reads: none, the zeros trusted)
    )


def readiness_live(session: Any, stage_max: str | None = "S1") -> Any:
    """A real machine's live (the attributes modegate.snapshot and ReadyPush read)."""
    return SimpleNamespace(
        spec=SimpleNamespace(kind="real"),
        rig_kind="platform",
        stage_max=stage_max,
        session=session,
        ready=readypush.ReadyPush(),
    )
