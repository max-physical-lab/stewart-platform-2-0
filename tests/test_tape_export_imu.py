"""#480: a tape's plate IMU rides in its document as `meta.streams.imu` (host/served/tape_export.py imu_streams), on the document's own time, so
the replay page can draw it. A REAL tape and a SIM tape export the same shape; the samples outside the document's span are dropped; a tape
with no aux lines has no `streams` key (the page draws no strip)."""

import json
from pathlib import Path

import numpy as np
import pytest

from host.served import tape_export
from host.sense import imumount as IM
from host.tapes import tape
from host.tapes.runlog import Health, RunLog
from host.tapes.tapeout import SCRIPT_CHANNELS, write_run

START = 10.0  # s: the first tick, and the document's t starts there
HZ = 200  # the tick rate and the plate IMU's rate


def _tape(path: Path, machine: str, secs: float, aux: bool, monkeypatch) -> Path:
    """A script tape of `secs` at 200 Hz from START, with the plate IMU at rest (1 g on z) as aux lines at the same rate; two more lines lie
    outside the run (before the first tick, after the last) and must not be kept."""
    monkeypatch.setattr(tape, "calibration_identity", lambda: {"calibration_sha": "cafe"})
    n = int(secs * HZ)
    t = START + np.arange(n) / HZ
    z = np.zeros((n, 6))
    run = RunLog(t, z, z, z + t[:, None], np.zeros(n), z, np.zeros(0), [], health=Health.absent())
    events = []
    if aux:
        cfg = IM.RESET  # the ranges a tape begins in (no `imu cfg` answer heard): ±2 g, ±250 dps
        az = round(1.0 / cfg.g_per_count)  # 1 g on z at rest; the other counts zero
        text = "imu 0 0 {} 0 0 0 2345 {:07d}"
        lines = [(START - 0.5, "imu 0 0 0 0 0 0 2345 0000001"), (START + secs + 1.0, "imu 0 0 0 0 0 0 2345 0000002")]
        lines += [(START + k / HZ, text.format(az, k % 100000)) for k in range(n)]
        events = [{"t": t_, "kind": "aux", "seq": seq, "text": x} for seq, (t_, x) in enumerate(lines, 1)]
    hdr = tape.header(
        "script",
        channels=SCRIPT_CHANNELS,
        machine=machine,
        scale=None,
        hz=float(HZ),
        fw=None,
        cfg=None,
        calibration_sha="cafe",
        name="imu",
        label="imu",
        meta={"kind": "script", "machine": machine},
    )
    return write_run(path, hdr, run, trim=None, loop=None, ended="done", events=events)


def _doc(p: Path, out: Path) -> dict:
    return json.loads(Path(tape_export.export(p, out)["path"]).read_text())


@pytest.mark.parametrize("machine", ["real:/dev/x", "emu"])
def test_a_real_and_a_sim_tape_export_the_same_streams_imu_shape(tmp_path, monkeypatch, machine):
    doc = _doc(_tape(tmp_path / "a.tape.mcap", machine, 2.0, True, monkeypatch), tmp_path / "runs")
    imu = doc["meta"]["streams"]["imu"]
    assert set(imu) - {"range_assumed"} == {
        "t",
        "f",
        "w",
    }  # (a tape with no range answer says so, #490: the shape is the same)
    assert len(imu["t"]) == len(imu["f"]) == len(imu["w"]) == int(2.0 * HZ)
    assert all(len(r) == 3 for r in imu["f"]) and all(len(r) == 3 for r in imu["w"])
    assert np.all(np.diff(imu["t"]) > 0)
    assert imu["t"][0] == 0.0 and imu["t"][-1] <= doc["t"][-1]  # on the document's own time, inside its span
    assert np.abs(np.array(imu["f"]) - [0.0, 0.0, 1.0]).max() < 0.01  # at rest: 1 g on z, read at the ranges in force


def test_a_tape_without_aux_lines_has_no_streams_key(tmp_path, monkeypatch):
    doc = _doc(_tape(tmp_path / "b.tape.mcap", "real:/dev/x", 1.0, False, monkeypatch), tmp_path / "runs")
    assert "streams" not in doc["meta"]
