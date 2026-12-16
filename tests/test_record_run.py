"""host/served/tape_export.py run_doc builds hwc.run/1: the machine's 36 joints leg-major as q, the plate pose as base, this machine's per-sample
arrays under extra and the rest under meta; the file checks clean against the rig read as a robot document, and one recorded
before hwc.run/1 (joints, pose) is refused."""

from __future__ import annotations

import asyncio
import json
from pathlib import Path

import numpy as np
import pytest
from aiohttp.test_utils import TestClient, TestServer
from hwc import run as hwcrun
from hwc.project import ConfigError

from plant.plant import ASSETS
from evals import record as record_mod
from host.rules import robotjson
from host.served.tape_export import run_doc, write_doc
from host.server import make_app

N = 3


def doc():
    rig = json.loads((ASSETS / "rig.json").read_text())
    q = np.arange(N * 36, dtype=float).reshape(N, 6, 6) / 100
    zeros = lambda w: [[0.0] * w for _ in range(N)]
    return (
        rig,
        q,
        run_doc(
            rig,
            name="golf-flick",
            label="x",
            t=[0.0, 0.005, 0.01],
            pose=zeros(6),
            setpoint=zeros(6),
            q=q.tolist(),
            setpoint_joints=q.tolist(),
            ball_pos=zeros(3),
            ball_quat=[[1.0, 0, 0, 0]] * N,
            truth=zeros(2),
            est=[[None, None]] * N,
            meta={"frames": [], "metrics": {}},
        ),
    )


def test_a_run_carries_the_settle_band_its_replay_draws():
    from hw.drop import judge_table

    _, _, d = doc()
    assert d["meta"]["settle_mm"] == judge_table()["settle"]  # the replay's band (run.meta.settle_mm)
    rig, q, _ = doc()
    own = run_doc(
        rig,
        name="x",
        label="x",
        t=[0.0],
        pose=[[0.0] * 6],
        setpoint=[[0.0] * 6],
        q=q[:1].tolist(),
        setpoint_joints=q[:1].tolist(),
        meta={"settle_mm": 2.0},
    )
    assert own["meta"]["settle_mm"] == 2.0  # a caller's own band wins


def test_q_is_the_wire_order_and_the_file_checks_clean():
    rig, q, d = doc()
    robot = robotjson.robot_of(rig)
    assert hwcrun.check(d, robot) == []
    assert d["schema"] == "hwc.run/1" and d["scene"] == robotjson.SCENE and d["robot"] == robotjson.ID
    assert d["q"][1].tolist() == q[1].reshape(36).tolist()  # leg 0's six joints, then leg 1's: robot JSON joints order
    assert d["base"][0] == {"pose": [0.0] * 6} and set(d["extra"]) == {
        "setpoint",
        "setpoint_joints",
        "ball_pos",
        "ball_quat",
        "truth",
        "est",
    }


def test_the_page_is_told_the_robot_by_the_host():
    """The replay page refuses a run whose `robot` is not the id of the robot it drew and warns on another robot_hash
    (hwc/web/replay/run.js): both are the host's, GET /api/robot (host/server.py), the same a run and the hello carry; web/shared/boot.js
    asks for them and names no robot itself."""
    rig, _, d = doc()

    async def go():
        async with TestClient(TestServer(make_app())) as c:
            r = await c.get("/api/robot")
            return r.status, await r.json()

    status, got = asyncio.run(go())
    assert status == 200 and got == {"id": d["robot"], "robot_hash": d["robot_hash"]} and got["id"] == robotjson.ID
    boot = (Path(__file__).resolve().parent.parent / "web" / "shared" / "boot.js").read_text()
    assert "api/robot" in boot and robotjson.ID not in boot


def test_write_doc_checks_and_old_files_are_refused(tmp_path):
    rig, _, d = doc()
    write_doc(tmp_path, d)
    assert hwcrun.read(tmp_path / "golf-flick.json", robotjson.robot_of(rig)) == json.loads(
        json.dumps(d, default=np.ndarray.tolist)
    )
    (tmp_path / "old.json").write_text(json.dumps({"name": "golf-flick", "t": [0.0], "joints": [], "pose": []}))
    with pytest.raises(ConfigError, match="record the run again"):
        hwcrun.read(tmp_path / "old.json", robotjson.robot_of(rig))
    d["q"] = d["q"][:, :-1]
    with pytest.raises(ConfigError, match="36 joints"):
        write_doc(tmp_path, d)


def test_meta_has_no_nan_but_q_base_and_extra_stay_strict(tmp_path):
    """A metric without a value (a rally's per_hit estimate age: NaN before the filter had an estimate) is null in meta; a NaN in
    what is drawn is a run that diverged, and is refused."""
    rig, q, d = doc()
    nan = float("nan")
    metrics = {"per_hit": [{"est": {"age": nan, "vn": 1.0}}], "inf": float("inf")}
    d2 = run_doc(
        rig,
        name="x",
        label="x",
        t=d["t"],
        pose=[b["pose"] for b in d["base"]],
        setpoint=d["extra"]["setpoint"],
        q=q.tolist(),
        setpoint_joints=q.tolist(),
        ball_pos=d["extra"]["ball_pos"],
        ball_quat=d["extra"]["ball_quat"],
        truth=d["extra"]["truth"],
        est=d["extra"]["est"],
        meta={"frames": [], "metrics": metrics},
    )
    assert d2["meta"]["metrics"] == {"per_hit": [{"est": {"age": None, "vn": 1.0}}], "inf": None}
    write_doc(tmp_path, d2)  # strict json (no NaN) and checks clean
    d2["q"][1][0] = nan
    with pytest.raises(ConfigError, match="NaN"):
        write_doc(tmp_path, d2)


def test_a_run_that_cannot_be_recorded_does_not_stop_the_others(tmp_path, monkeypatch, capsys):
    """tape_export.write_doc writes the index of the runs that succeeded and names the bad one."""
    _, _, good = doc()
    good["meta"]["metrics"] = {"settle": 0.5}
    docs = {"good": good, "bad": {**good, "name": "bad-run", "q": [[float("nan")] * 36] * N}}

    def fake(_ball, name):
        if name == "boom":
            raise RuntimeError("the setpoint does not close")
        return docs[name]

    monkeypatch.setattr(record_mod, "record", fake)
    failed = record_mod.record_all([["golf", "bad"], ["golf", "boom"], ["golf", "good"]], tmp_path)
    assert failed == ["golf-bad", "golf-boom"]
    err = capsys.readouterr().err
    assert "golf-bad: NOT recorded" in err and "NaN" in err and "does not close" in err
    assert [e["name"] for e in json.loads((tmp_path / "index.json").read_text())] == ["golf-flick"]
    assert not (tmp_path / "bad-run.json").exists()


def test_a_stale_manifest_is_not_read_by_the_catalogue(tmp_path, monkeypatch):
    """#493: a manifest is written after its document (tape_export.export): one whose `doc.bytes` is not the document's size is an earlier
    export's, and the catalogue reads what the document says (a legacy line), not the stale manifest's label."""
    from host.served import runbundle

    monkeypatch.setenv("SP2_STATE_DIR", str(tmp_path / "state"))
    runs, tapes = tmp_path / "state" / "runs", tmp_path / "state" / "tapes"
    runs.mkdir(parents=True)
    tapes.mkdir(parents=True)
    rig, _, d = doc()
    robot = robotjson.robot_of(rig)
    hwcrun.write(runs / "x.json", {**d, "name": "x", "label": "first"}, robot)
    tape_path = tapes / "x.tape.jsonl.gz"
    tape_path.write_bytes(b"x")
    runbundle.write_manifest(tape_path, runs / "x.json", {**d, "name": "x", "label": "first"}, None)
    hwcrun.write(
        runs / "x.json", {**d, "name": "x", "label": "a second, longer label"}, robot
    )  # a later export wrote the document, not its manifest
    (got,) = [e for e in runbundle.listing() if e["name"] == "x"]
    assert got.get("legacy") is True and got["label"] == "x"


def _runs_with_an_earlier_run(tmp_path, monkeypatch):
    """A runs folder with one earlier run (its manifest beside its tape, the export's), and the current `doc()` to save next."""
    from host.served import runbundle

    monkeypatch.setenv("SP2_STATE_DIR", str(tmp_path / "state"))
    runs, tapes = tmp_path / "state" / "runs", tmp_path / "state" / "tapes"
    runs.mkdir(parents=True)
    tapes.mkdir(parents=True)
    rig, _, d = doc()
    old = {**d, "name": "old-run", "label": "earlier", "meta": {**d["meta"], "kind": "session"}}
    write_doc(runs, old, rig)
    (tapes / "old-run.tape.jsonl.gz").write_bytes(b"x")
    runbundle.write_manifest(tapes / "old-run.tape.jsonl.gz", runs / "old-run.json", old, None)
    return runs, rig, {**d, "meta": {**d["meta"], "kind": "script"}}


def test_the_index_a_save_writes_is_the_one_a_parse_of_every_document_gives(tmp_path, monkeypatch):
    """#493: write_doc takes the new run's label and kind from the document it wrote and the others' from their manifests; the bytes are those
    a parse of every document gives (hwc.run.write_index with no `known`)."""
    runs, rig, new = _runs_with_an_earlier_run(tmp_path, monkeypatch)
    write_doc(runs, new, rig)
    saved = (runs / "index.json").read_bytes()
    assert json.loads(saved) == [
        {"name": "golf-flick", "label": "x", "kind": "script"},
        {"name": "old-run", "label": "earlier", "kind": "session"},
    ]
    hwcrun.write_index(runs)
    assert (runs / "index.json").read_bytes() == saved


def test_a_save_parses_no_document_whose_record_it_has(tmp_path, monkeypatch):
    """#493: the save's index does not parse a document it has a record of (the one it wrote, and the others with a current manifest): before,
    every run document was parsed on each save (7.2 s for 34 documents, the audit)."""
    runs, rig, new = _runs_with_an_earlier_run(tmp_path, monkeypatch)

    real = json.loads

    def parsed(text, *a, **k):
        if "sp2.bundle/1" not in (
            text if isinstance(text, str) else bytes(text).decode()
        ):  # (a manifest is read; a run document is not)
            raise AssertionError(f"parsed a document: {text[:200]!r}")
        return real(text, *a, **k)

    monkeypatch.setattr(json, "loads", parsed)  # (hwc.run reads a run file only through json.loads)
    write_doc(runs, new, rig)  # (without the change: the index parses both documents, and this raises)


def test_a_stale_manifest_is_not_read_by_the_index(tmp_path, monkeypatch):
    """#493: the index takes a run's line from its manifest only when the manifest is the document's (runbundle.manifest_fields): a document
    rewritten after its manifest is read, so its own label is listed."""
    from host.served import runbundle, tape_export

    monkeypatch.setenv("SP2_STATE_DIR", str(tmp_path / "state"))
    runs, tapes = tmp_path / "state" / "runs", tmp_path / "state" / "tapes"
    runs.mkdir(parents=True)
    tapes.mkdir(parents=True)
    rig, _, d = doc()
    robot = robotjson.robot_of(rig)
    hwcrun.write(runs / "x.json", {**d, "name": "x", "label": "first"}, robot)
    tape_path = tapes / "x.tape.jsonl.gz"
    tape_path.write_bytes(b"x")
    runbundle.write_manifest(tape_path, runs / "x.json", {**d, "name": "x", "label": "first"}, None)
    hwcrun.write(runs / "x.json", {**d, "name": "x", "label": "a second, longer label"}, robot)
    tape_export.reindex(runs)
    (entry,) = json.loads((runs / "index.json").read_text())
    assert entry["label"] == "a second, longer label"
