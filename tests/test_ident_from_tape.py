"""A Run written as a tape (host/tapes/tapeout.py write_run) and read back (host/tapes/runlog.py RunLog.from_tape) is the Run it was written from: the
same arrays as the npz it is the successor of (RunLog.save / RunLog.load), NaN and absent frames and HEALTH included."""

import hashlib

import numpy as np

from host.tapes import tape
from host.tapes.tapeout import write_run
from host.tapes.runlog import FIELDS, BUS_FIELDS, LEG_FIELDS, Health, RunLog

HDR = {"schema": tape.SCHEMA, "run_kind": "script", "machine": "emu"}


def make_run(health_present=True, truth=None) -> RunLog:
    rng = np.random.default_rng(7)
    n = 50
    t = 100.0 + np.linspace(0, 1, n)
    read_q = rng.normal(size=(n, 6))
    read_q[3, 2] = np.nan
    theta = rng.normal(size=n)
    theta[5] = np.nan
    if health_present:
        h = Health(
            True,
            np.array([100.2, 100.4]),
            {f: np.array([1, 2], np.uint32) for f in FIELDS + BUS_FIELDS},
            {f: np.arange(12, dtype=np.uint32).reshape(2, 6) for f in LEG_FIELDS},
        )
    else:
        h = Health.absent()
    return RunLog(
        t,
        rng.normal(size=(n, 6)),
        rng.normal(size=(n, 6)),
        rng.normal(size=(n, 6)),
        theta,
        read_q,
        np.array([100.1, 100.3, 100.5]),
        [np.array([[1.0, 2.0], [3.0, 4.0]]), None, np.array([[5.0, 6.0], [np.nan, np.nan]])],
        h,  # board corners at their ids, NaN unseen (a3ff067c)
        frame_truth_t=truth if truth is not None else np.zeros(0),
        meta={"a": 1},
        exact=True,
    )


def _same(a: RunLog, b: RunLog) -> None:
    for k in ("tick_t", "sent", "setpoint", "stamp", "theta", "read_q", "frame_t", "frame_truth_t"):
        assert np.array_equal(getattr(a, k), getattr(b, k), equal_nan=True), k
    assert len(a.frame_px) == len(b.frame_px)
    for p, q in zip(a.frame_px, b.frame_px, strict=True):
        assert (p is None and q is None) or np.array_equal(np.asarray(p, float), np.asarray(q, float), equal_nan=True)
    assert a.health.present == b.health.present
    assert np.array_equal(a.health.t, b.health.t) and set(a.health.core) == set(b.health.core)
    for f in a.health.core:
        assert np.array_equal(a.health.core[f], b.health.core[f])
    for f in a.health.leg:
        assert np.array_equal(a.health.leg[f], b.health.leg[f])


def test_run_roundtrips_like_npz(tmp_path):
    run = make_run(truth=np.array([100.05, 100.25, 100.45]))  # sim: the exposure times too
    p = write_run(tmp_path / "r.tape.mcap", HDR, run, trim=None, loop=None, ended="done")
    back = RunLog.from_tape(p)
    run.save(tmp_path / "r.npz")
    _same(back, RunLog.load(tmp_path / "r.npz"))
    _same(back, run)
    assert back.exact and back.meta["machine"] == "emu"


def test_health_absent_roundtrip(tmp_path):
    run = make_run(health_present=False)
    back = RunLog.from_tape(
        write_run(tmp_path / "h.tape.mcap", {**HDR, "health_present": False}, run, trim=None, loop=None, ended="done")
    )
    assert not back.health.present and len(back.health.t) == 0
    _same(back, run)


def test_npz_without_frame_truth_loads(tmp_path):
    run = make_run()
    run.save(tmp_path / "old.npz")
    d = dict(np.load(tmp_path / "old.npz"))
    d.pop("frame_truth_t")  # a file from before the exposure times were kept
    np.savez_compressed(tmp_path / "old2.npz", **d)
    assert RunLog.load(tmp_path / "old2.npz").frame_truth_t.size == 0


def test_make_writes_the_tape_and_the_document_from_the_same_run(tmp_path, monkeypatch):
    """realrecord.make: the tape (the record) and the hwc.run/1 document are written; the document is the export of that tape
    (tape_export.export: script_document of RunLog.from_tape, the run read back), so the derived file is the same run."""
    import json

    from hwc import run as hwcrun

    from host.served import realrecord
    from host.rules import robotjson
    from host.served import tape_export
    from core.rig import rig_of

    monkeypatch.setenv("SP2_STATE_DIR", str(tmp_path))
    rig = rig_of()
    n = 1000  # 5 s at 200 Hz
    t = 50.0 + np.arange(n) * 0.005
    home = np.zeros(6)
    rng = np.random.default_rng(3)
    run = RunLog(
        t,
        home + 0.01 * np.sin(t[:, None] * 2 + np.arange(6)),
        np.tile(np.array([0.0, 0.0, 1.0, 0, 0, 0]), (n, 1)),
        np.tile(np.arange(6) * 0.1, (n, 1)) + t[:, None],
        rng.normal(size=n) * 0.001,
        home + 0.01 * np.sin(t[:, None] * 2 + np.arange(6)),
        np.array([50.1, 50.3]),
        [None, np.array([[10.0, 20.0]])],
        Health.absent(),
        frame_truth_t=np.zeros(0),
        meta={},
        exact=True,
    )
    meta = {
        "script": "excite",
        "params": {},
        "machine": "emu",
        "rate": 200.0,
        "fw": 1,
        "cfg": 2,
        "ended": "done",
        "loop": {"ticks": n},
    }
    out = realrecord.make(run, None, "syn1", "synthetic", meta, str(tmp_path / "runs"))
    tp = tmp_path / "tapes" / "syn1.tape.mcap"
    samples = out["samples"]
    assert tp.exists() and isinstance(samples, int) and samples > 0
    doc = hwcrun.read(tmp_path / "runs" / "syn1.json", robotjson.robot_of(rig))
    assert doc["meta"]["tape"]["sha256"] == hashlib.sha256(tp.read_bytes()).hexdigest()
    again = tape_export.script_document(rig, RunLog.from_tape(tp), None, "syn1", "synthetic", doc["meta"])
    assert json.loads(json.dumps(again, default=np.ndarray.tolist)) == doc  # the whole document, as the page reads it
    assert json.loads((tmp_path / "runs" / "index.json").read_text())[0]["name"] == "syn1"


def test_the_host_frame_reads_add_the_tapes_trim(tmp_path):
    """The hub's crank angles are the reads plus its trim (host/session/host.py tick): RunLog.host_reads gives them from the tape's end trim,
    the frame the analyses (camtrack, imuana) compare with the hub's (12-05 follow-1205c: without it the camera read 3-11° off per leg, the trim)."""
    run = make_run()
    trim = np.radians([5.7, -3.2, -2.5, 10.9, 9.6, 3.4])
    back = RunLog.from_tape(write_run(tmp_path / "r.tape.mcap", HDR, run, trim=trim, loop=None, ended="done"))
    assert back.trim is not None and np.allclose(back.trim, trim)
    for leg in range(6):
        t, q = back.reads(leg)
        th, qh = back.host_reads(leg)
        assert np.array_equal(t, th, equal_nan=True) and np.allclose(qh, q + trim[leg], equal_nan=True)
    none = RunLog.from_tape(write_run(tmp_path / "n.tape.mcap", HDR, run, trim=None, loop=None, ended="done"))
    assert none.trim is None and np.array_equal(none.host_reads(0)[1], none.reads(0)[1], equal_nan=True)
