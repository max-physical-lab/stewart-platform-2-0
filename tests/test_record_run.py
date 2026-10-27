"""host/record.py writes hwc.run/1: the machine's 36 joints leg-major as q, the plate pose as base, this machine's per-sample
arrays under extra and the rest under meta; the file checks clean against the rig read as a robot document, and one recorded
before hwc.run/1 (joints, pose) is refused."""

from __future__ import annotations

import json
from pathlib import Path

import numpy as np
import pytest
from hwc import run as hwcrun
from hwc.project import ConfigError

from balance.plant import ASSETS
from host import robotjson
from host.record import run_doc, write_run

N = 3


def doc():
    rig = json.loads((ASSETS / "rig.json").read_text())
    q = np.arange(N * 36, dtype=float).reshape(N, 6, 6) / 100
    zeros = lambda w: [[0.0] * w for _ in range(N)]  # noqa: E731
    return rig, q, run_doc(rig, name="golf-flick", label="x", t=[0.0, 0.005, 0.01], pose=zeros(6), setpoint=zeros(6), q=q.tolist(),
                           setpoint_joints=q.tolist(), ball_pos=zeros(3), ball_quat=[[1.0, 0, 0, 0]] * N, truth=zeros(2),
                           est=[[None, None]] * N, meta={"frames": [], "metrics": {}})


def test_q_is_the_wire_order_and_the_file_checks_clean():
    rig, q, d = doc()
    robot = robotjson.robot_of(rig)
    assert hwcrun.check(d, robot) == []
    assert d["schema"] == "hwc.run/1" and d["scene"] == robotjson.SCENE and d["robot"] == robotjson.ID
    assert d["q"][1] == q[1].reshape(36).tolist()  # leg 0's six joints, then leg 1's: robot.json joints order
    assert d["base"][0] == {"pose": [0.0] * 6} and set(d["extra"]) == {"setpoint", "setpoint_joints", "ball_pos", "ball_quat", "truth", "est"}


def test_the_page_calls_the_robot_what_the_host_does():
    """The replay page refuses a run whose `robot` is not the id of the robot it drew (hwc/replay/run.js): the page's
    adapter of rig.json is told the host's id in web/shared/boot.js."""
    boot = (Path(__file__).resolve().parent.parent / "web" / "shared" / "boot.js").read_text()
    assert f"robotId: '{robotjson.ID}'" in boot


def test_write_run_checks_and_old_files_are_refused(tmp_path):
    rig, _, d = doc()
    write_run(tmp_path, d)
    assert hwcrun.read(tmp_path / "golf-flick.json", robotjson.robot_of(rig)) == d
    (tmp_path / "old.json").write_text(json.dumps({"name": "golf-flick", "t": [0.0], "joints": [], "pose": []}))
    with pytest.raises(ConfigError, match="record the run again"):
        hwcrun.read(tmp_path / "old.json", robotjson.robot_of(rig))
    d["q"][0] = d["q"][0][:-1]
    with pytest.raises(ConfigError, match="36 joints"):
        write_run(tmp_path, d)
