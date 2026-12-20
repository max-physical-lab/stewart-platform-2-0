"""The live diagnostic uses paired samples and emits a per-motion coverage result."""

from types import SimpleNamespace

import numpy as np
import pytest

from host.calrun import motionprobe
from host.machine.espaux import GyroArrival
from host.rtclient.protocol import FLAG_LINK_UP, Telemetry
from tests.livestub import live_stub, resting_machine, session_stub


def telemetry(t: float, moving: bool, frozen_reads: bool = False) -> Telemetry:
    return Telemetry(
        t_s=t,
        state="on",
        board_state="on",
        mode_kind="Trajectory" if moving else "Hold",
        qok=0x3F,
        flags=FLAG_LINK_UP,
        drives=("on",) * 6,
        pose=(0.0,) * 6,
        q_cmd=(0.0,) * 6,
        q_read=(0.0,) * 6,
        theta_s=0.0,
        jitter_p50_ms=0.0,
        jitter_p99_ms=0.0,
        jitter_max_ms=0.0,
        ticks=int(t * 800),
        overruns=0,
        trips=0,
        cfg=1,
        t_read=(1.0 if frozen_reads else t,) * 6,
        board_now_s=t,
        board_off_s=0.0,
        link_s=t,
        relabels=(0,) * 6,
    )


@pytest.mark.parametrize("frozen_reads", [False, True])
def test_dynamic_diagnostic_requires_fresh_reads_and_preserves_calibration(monkeypatch, tmp_path, frozen_reads):
    calibration = tmp_path / "calibration.json"
    calibration.write_text("{}")
    doc = {
        "imu": {
            "A": np.eye(3).tolist(),
            "accel": {"k": [1, 1, 1], "bias_g": [0, 0, 0]},
            "level_rad": [0, 0],
            "gyro": {"k": [1, 1, 1]},
        }
    }
    monkeypatch.setattr(
        motionprobe, "store", lambda _session: SimpleNamespace(path=calibration, read=lambda: doc, history=list)
    )
    log = []
    session = session_stub(
        machine=resting_machine(host_time=lambda t: t),
        log=SimpleNamespace(add=lambda event, **row: log.append((event, row))),
    )
    probe = motionprobe.MotionProbe(live_stub(session=session))
    for tick in range(201):
        t = 1.0 + tick * 0.005
        moving = 0.56 <= t - 1.0 < 0.96
        if tick % 4 == 0:
            probe.consume(session, t, t, telemetry(t, moving, frozen_reads))
        rate = np.array([0.1 + (0.12 if moving else 0.0), 0.0, 0.0])
        probe.consume(session, t, t, GyroArrival(t, t, rate))

    assert calibration.read_text() == "{}"
    if frozen_reads:
        assert not any(row["samples"] for _, row in log)
        return
    event, result = log[-1]
    assert event == "imu_motion_probe"
    assert result["samples"] >= 60
    assert 2.0 < result["peak_deg"] < 4.0
    assert result["unavailable"] is None
    assert result["reference"] == "command"
