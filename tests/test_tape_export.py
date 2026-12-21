"""host/served/tape_export.py: a tape becomes an hwc.run/1 document. A tape/0 legs run (built here from the real
legs fixture, with the encoder reads it lacks: r_deg = the inverse of the crank map) exports and checks clean; a script recording's
export is the document its own recording wrote; an unknown run_kind is refused with the list. G-E1 (the crank mapping against the
tape's own theta_read) is zero on a tape whose reads were made by that mapping; the felix tape/0 files give 0.0 deg (in the commit)."""

import gzip
import hashlib
import json
from pathlib import Path
from types import SimpleNamespace
from typing import Any, cast

import numpy as np
import pytest

from host.tapes import lineio, tape
from host.served import runbundle, tape_export
from host.tapes.tapeout import SCRIPT_CHANNELS, write_run
from host.base.rigdata import to_crank

# a script tape written before the header's `meta` (its run keys at the top level, as the tape writer had them)
LEGACY_HEADER = {
    "schema": tape.SCHEMA,
    "run_kind": "script",
    "channels": SCRIPT_CHANNELS,
    "machine": "emu",
    "scale": None,
    "hz": 200.0,
    "fw": 1,
    "cfg": 2,
    "git": "abc1234",
    "calibration_sha": "cafe",
    "rig": "rig-x",
    "name": "old1",
    "label": "old run",
    "script": "excite",
    "params": {"secs": 5.0},
    "ended": "done",
    "script_t0": 52.5,
}

FIX = Path(__file__).resolve().parent / "fixtures" / "legs_realrun.jsonl.gz"


def legs_tape0(path: Path) -> Path:
    """The real legs fixture (a tape/0 file) with each tick's encoder read added: r_deg = to_crank(theta_read) − zero (the map inverted)."""
    lines = [json.loads(x) for x in gzip.open(FIX, "rt") if x.strip()]
    zero = np.array(lines[0]["zero_deg"], float)
    out = []
    for d in lines:
        if d["kind"] == "tick":
            th = np.array(d["theta_read"], float)
            r = [float(v) for v in (to_crank("crank", th) - zero)]
            d = {**d, "r_deg": r, "c_deg": r}
        out.append(d)
    path.write_text("".join(json.dumps(x) + "\n" for x in out))
    return path


def test_legs_tape0_exports_valid_doc(tmp_path):
    src = legs_tape0(tmp_path / "legs.jsonl")
    res = tape_export.export(src, tmp_path / "runs")
    assert res["kind"] == "legs-run" and res["problems"] == [] and res["samples"] > 2000
    doc = json.loads(Path(res["path"]).read_text())
    assert doc["meta"]["drawn"] == "verified crank mapping" and doc["meta"]["crank_check_deg"] == pytest.approx(
        0.0, abs=1e-9
    )
    assert doc["meta"]["kind"] == "tape-legs" and doc["meta"]["tape"]["schema"] == tape.LEGACY
    assert len(doc["extra"]["theta_read"]) == res["samples"] and np.asarray(doc["extra"]["err"]).shape[1] == 6


def test_g_e1_flags_an_unverified_mapping(tmp_path):
    src = legs_tape0(tmp_path / "legs.jsonl")
    lines = [json.loads(x) for x in open(src)]
    for d in lines:
        if d["kind"] == "tick":
            d["r_deg"] = [x + 0.5 for x in d["r_deg"]]  # a mapping that is off by half a degree
    bad = tmp_path / "bad.jsonl"
    bad.write_text("".join(json.dumps(x) + "\n" for x in lines))
    res = tape_export.export(bad, tmp_path / "runs")
    doc = json.loads(Path(res["path"]).read_text())
    assert doc["meta"]["drawn"] == "unverified crank mapping" and doc["meta"]["crank_check_deg"] > tape_export.G_E1_TOL


def _legs_without_zero_deg(tmp_path):
    """The legs fixture tape with `zero_deg` removed from its header line (#1677)."""
    src = legs_tape0(tmp_path / "legs.jsonl")
    lines = [json.loads(x) for x in open(src)]
    lines[0].pop("zero_deg", None)
    bad = tmp_path / "nozero.jsonl"
    bad.write_text("".join(json.dumps(x) + "\n" for x in lines))
    return bad


def test_a_legs_tape_without_zero_deg_is_refused_not_drawn_at_zero_offset(tmp_path):
    """#1677: without the header's zero offset the crank angles cannot be placed, so the export refuses instead of drawing them at a
    guessed zero offset (an error of 0 that was never measured), and writes nothing."""
    bad = _legs_without_zero_deg(tmp_path)
    with pytest.raises(ValueError, match="zero_deg"):
        tape_export.export(bad, tmp_path / "runs")
    assert not (tmp_path / "runs").exists()


def test_crank_check_is_none_without_zero_deg_and_a_number_with_one(tmp_path):
    """#1677: the crank mapping's check is unknown (None) when the header carries no zero offset; a present offset of all zeros is a
    real offset, not an absence, and still gives a number."""
    bad = _legs_without_zero_deg(tmp_path)
    assert tape_export.crank_check(tape.read(str(bad))) is None
    src = legs_tape0(tmp_path / "legs.jsonl")
    lines = [json.loads(x) for x in open(src)]
    lines[0]["zero_deg"] = [0.0] * 6
    zeroed = tmp_path / "zeroed.jsonl"
    zeroed.write_text("".join(json.dumps(x) + "\n" for x in lines))
    assert tape_export.crank_check(tape.read(str(zeroed))) is not None


def _legs_with_zero_deg(tmp_path, value):
    """The legs fixture tape with `zero_deg` replaced by `value` in its header line (#1677)."""
    src = legs_tape0(tmp_path / "legs.jsonl")
    lines = [json.loads(x) for x in open(src)]
    lines[0]["zero_deg"] = value
    bad = tmp_path / "badzero.jsonl"
    bad.write_text("".join(json.dumps(x) + "\n" for x in lines))
    return bad


@pytest.mark.parametrize(
    "value",
    [
        "not-a-list",  # unparsable: np.asarray(..., float) raises
        {"deg": [0.0] * 6},  # unparsable: a dict is not a float either
        [0.0, 0.0],  # wrong shape: two legs, not six
        [[0.0] * 6],  # wrong shape: (1, 6), not (6,)
        1.5,  # wrong shape: a scalar, not (6,)
    ],
)
def test_crank_check_is_none_for_an_unusable_zero_deg(tmp_path, value):
    """#1677: `_zero_deg`'s contract is None for every header zero offset that carries nothing usable, unparsable or wrong-shaped
    alike: the crank check is then unknown, never a crash and never a guessed zero."""
    assert tape_export.crank_check(tape.read(str(_legs_with_zero_deg(tmp_path, value)))) is None


def test_a_legs_tape_with_an_unparsable_zero_deg_is_refused(tmp_path):
    """#1677: an unparsable zero_deg refuses the legs export with the zero_deg refusal, not numpy's conversion error."""
    bad = _legs_with_zero_deg(tmp_path, "not-a-list")
    with pytest.raises(ValueError, match="zero_deg"):
        tape_export.export(bad, tmp_path / "runs")
    assert not (tmp_path / "runs").exists()


def served_run(n: int = 1000):
    """A served script's RunLog of `n` ticks at 200 Hz from 50 s: a small wave, one HEALTH frame pair, one camera frame pair."""
    from host.tapes.runlog import BUS_FIELDS, FIELDS, LEG_FIELDS, Health, RunLog

    t = 50.0 + np.arange(n) * 0.005
    rng = np.random.default_rng(3)
    wave = 0.01 * np.sin(t[:, None] * 2 + np.arange(6))
    health = Health(
        True,
        np.array([50.4, 50.6]),
        {f: np.array([1, 2], np.uint32) for f in FIELDS + BUS_FIELDS},
        {f: np.arange(12, dtype=np.uint32).reshape(2, 6) for f in LEG_FIELDS},
    )
    return RunLog(
        t,
        wave,
        np.tile(np.array([0.0, 0.0, 1.0, 0, 0, 0]), (n, 1)),
        np.tile(np.arange(6) * 0.1, (n, 1)) + t[:, None],
        rng.normal(size=n) * 0.001,
        wave,
        np.array([50.1, 50.3]),
        [None, np.array([[10.0, 20.0]])],
        health,
        frame_truth_t=np.zeros(0),
        meta={},
        exact=True,
    )


def test_served_recording_export_equals_its_run_document(tmp_path, monkeypatch):
    """A served recording's document is exported from its tape: the tape holds everything the document uses, so the export equals the
    document built straight from the in-memory run (no tape), and exporting the file gives the same bytes."""
    from hwc import run as hwcrun

    from host.served import realrecord
    from host.rules import robotjson
    from core.rig import rig_of

    monkeypatch.setenv("SP2_STATE_DIR", str(tmp_path))
    rig = rig_of()
    n = 1000
    run = served_run(n)
    meta = {
        "script": "excite",
        "params": {"secs": 5.0},
        "machine": "emu",
        "rate": 200.0,
        "fw": 1,
        "cfg": 2,
        "ended": "done",
        "loop": {"ticks": n},
    }
    realrecord.make(run, None, "syn1", "synthetic", meta, str(tmp_path / "runs"))
    made = json.loads((tmp_path / "runs" / "syn1.json").read_text())
    res = tape_export.export(tmp_path / "tapes" / "syn1.tape.mcap", tmp_path / "exported")
    assert res["kind"] == "script" and res["problems"] == []
    exported = json.loads(Path(res["path"]).read_text())
    assert exported == made
    own = {
        k: v for k, v in made["meta"].items() if k not in ("kind", "trim")
    }  # the meta make gave the tape-less document
    direct = tape_export.script_document(rig, run, None, "syn1", "synthetic", own)
    assert (
        json.loads(json.dumps(direct, default=np.ndarray.tolist)) == made
    )  # nothing the document uses is lost on the way through the tape
    assert hwcrun.check(made, robotjson.robot_of(rig)) == []


def test_a_repeated_tick_time_is_no_sample(tmp_path, monkeypatch):
    """A loop catching up under load ticks twice at one host time (felix, load 30): the document's times stay strictly increasing."""
    from hwc import run as hwcrun

    from host.rules import robotjson
    from core.rig import rig_of

    rig = rig_of()
    run = served_run(1000)
    k = np.arange(0, 1000, 5)  # a repeat at every sampled index (the sample stride at 200 Hz is 5)
    run.tick_t[k[1:]] = run.tick_t[k[1:] - 1]
    doc = tape_export.script_document(rig, run, None, "dup", "dup", {})
    assert np.all(np.diff(doc["t"]) > 0) and hwcrun.check(doc, robotjson.robot_of(rig)) == []


def test_served_meta_survives_the_tape(tmp_path, monkeypatch):
    """The served recording's whole meta reaches the document through the tape: the trial's mode, stage and scale, script_t0, and the
    keys the pre-tape writer put in meta (git, calibration_sha, kind, trim, loop, rate, fw, cfg, ended, script, params, machine) are all
    there. A sender that sent nothing (sent=[]) is still a sent_mismatch of [0, N], as it was before the tape."""
    from host.served import realrecord

    monkeypatch.setenv("SP2_STATE_DIR", str(tmp_path))
    run = served_run()
    meta = {
        "script": "excite",
        "params": {"secs": 5.0},
        "machine": "emu",
        "rate": 200.0,
        "fw": 1,
        "cfg": 2,
        "ended": "done",
        "loop": {"ticks": 1000},
        "mode": "balance",
        "stage": "s2",
        "scale": 0.5,
        "script_t0": 52.5,
        "rig": "platform",
    }
    realrecord.make(run, None, "meta1", "synthetic", meta, str(tmp_path / "runs"), sent=[])
    assert tape.header_of(str(runbundle.tape_file("meta1")))["rig"] == "platform"  # (#861)
    doc = json.loads((tmp_path / "runs" / "meta1.json").read_text())
    m = doc["meta"]
    assert np.asarray(doc["extra"]["read"]).shape == (len(doc["t"]), 6) and m["script_t"] == round(
        52.5 - run.tick_t[0], 5
    )  # (a playback's `host.q` and script clock)
    before_the_tape = {
        "script",
        "params",
        "machine",
        "rate",
        "fw",
        "cfg",
        "ended",
        "loop",
        "mode",
        "stage",
        "scale",
        "script_t0",
        "git",
        "calibration_sha",
        "kind",
        "trim",
    }
    assert before_the_tape <= m.keys() and m["tape"]["schema"] == tape.SCHEMA
    assert (m["mode"], m["stage"], m["scale"], m["script_t0"]) == ("balance", "s2", 0.5, 52.5)
    assert m["script_t"] == round(
        52.5 - float(run.tick_t[0]), 5
    )  # the start in the document's own t (#416), beside the host s
    assert m["sent_mismatch"] == [0, len(run.tick_t)]


def test_a_tape_without_meta_exports_the_meta_the_pre_meta_exporter_gave(tmp_path):
    """The exporter of 9666fcab (script_doc over the header's top-level keys) gave this tape's document exactly this meta; the export keeps it
    and adds `script_t0`, which the header held at the top level and the old exporter did not read, `script_t` (its start in the document's
    own t, #416), and `settle_mm` (the replay's band: every run carries the judge's settle)."""
    from hw.drop import judge_table

    p = write_run(
        tmp_path / "old1.tape.mcap", LEGACY_HEADER, served_run(1000), trim=None, loop={"ticks": 1000}, ended="done"
    )
    res = tape_export.export(p, tmp_path / "runs")
    doc = json.loads(Path(res["path"]).read_text())
    m = doc["meta"]
    from host.base.tracking import score
    from host.link.reads import READ_FRESH

    # the tracking is the summary of the document's own samples (a reader of the file gets the same number: #633), and the export says it too
    tracked = m.pop("tracking")
    read = tracked.pop(
        "read"
    )  # (the reads' age: from the tape's stamps; its numbers are pinned in tests/test_runlog_reads.py)
    again = score(
        doc["t"],
        [b["pose"] for b in doc["base"]],
        doc["extra"]["setpoint"],
        age=tape_export.read_age_s(doc),
        fresh_s=READ_FRESH,
    )
    assert (
        again.pop("read")["stale_share"] == read["stale_share"] > 0 and tracked == again
    )  # (no script_T in this old header: the whole run)
    assert {"limit_ms", "age_ms", "stale_share", "legs_ms", "lag_deg", "follow_deg"} <= read.keys() and len(
        read["legs_ms"]
    ) == 6
    assert np.asarray(doc["extra"]["read_age"]).shape == (len(doc["t"]), 6)
    assert m == {
        "calibration_sha": "cafe",
        "cfg": 2,
        "ended": "done",
        "fw": 1,
        "git": "abc1234",
        "kind": "script",
        "loop": {"ticks": 1000},
        "machine": "emu",
        "params": {"secs": 5.0},
        "rate": 200.0,
        "script": "excite",
        "script_t0": 52.5,
        "script_t": 2.5,
        "settle_mm": judge_table()["settle"],
        "tape": {"file": "old1.tape.mcap", "schema": tape.SCHEMA, "sha256": hashlib.sha256(p.read_bytes()).hexdigest()},
        "trim": [0.0] * 6,
    }


def test_a_tape_without_meta_with_an_empty_sender_keeps_the_sent_mismatch(tmp_path):
    """The pre-meta form of a run whose sender sent nothing (sent=[], the tape's `sent_samples` 0): the export's meta says sent_mismatch
    [0, N], as the served document 9666fcab's make wrote for it did (its sent=[] against N ticks)."""
    p = write_run(
        tmp_path / "old2.tape.mcap",
        LEGACY_HEADER,
        served_run(1000),
        trim=None,
        loop={"ticks": 1000},
        ended="done",
        sent=[],
    )
    doc = json.loads(Path(tape_export.export(p, tmp_path / "runs")["path"]).read_text())
    assert doc["meta"]["sent_mismatch"] == [0, 1000]


def test_a_served_recording_with_no_runner_has_no_rate(tmp_path, monkeypatch):
    """A recording attached without a runner has no rate (ServedRecording.attach sets it from the runner): the tape's hz is null, the
    document's meta has neither `rate` nor `hz`, and the export checks clean."""
    from host.served import realrecord

    monkeypatch.setenv("SP2_STATE_DIR", str(tmp_path))
    meta = {"script": "excite", "params": {"secs": 5.0}, "machine": "emu", "fw": 1, "cfg": 2, "ended": "done"}
    realrecord.make(served_run(1000), None, "norun1", "synthetic", meta, str(tmp_path / "runs"))
    doc = json.loads((tmp_path / "runs" / "norun1.json").read_text())
    assert "rate" not in doc["meta"] and "hz" not in doc["meta"] and doc["meta"]["script"] == "excite"
    assert tape.read(str(tmp_path / "tapes" / "norun1.tape.mcap")).header["hz"] is None
    res = tape_export.export(tmp_path / "tapes" / "norun1.tape.mcap", tmp_path / "exported")
    assert res["problems"] == [] and "rate" not in json.loads(Path(res["path"]).read_text())["meta"]


def test_numpy_and_nan_in_the_meta_reach_the_document_as_json(tmp_path, monkeypatch):
    """Numpy values and NaN in a recording's meta are written as their JSON values (native numbers, null for NaN): the tape is written, and
    nothing is dropped."""
    from host.served import realrecord

    monkeypatch.setenv("SP2_STATE_DIR", str(tmp_path))
    meta = {
        "script": "excite",
        "params": {"n": np.int64(3), "w": np.array([1.0, np.nan])},
        "machine": "emu",
        "rate": 200.0,
        "fw": 1,
        "cfg": 2,
        "ended": "done",
        "loop": {"ticks": np.int64(1000), "late": np.float64("nan")},
        "mode": "balance",
        "stage": "s2",
        "scale": np.float32(0.5),
    }
    realrecord.make(served_run(1000), None, "npy1", "synthetic", meta, str(tmp_path / "runs"), sent=[])
    m = json.loads((tmp_path / "runs" / "npy1.json").read_text())["meta"]
    assert (
        m["params"] == {"n": 3, "w": [1.0, None]} and m["loop"] == {"ticks": 1000, "late": None} and m["scale"] == 0.5
    )


def test_unknown_run_kind_refused_with_list(tmp_path):
    from host.tapes.runlog import RunLog

    from host.tapes.runlog import Health

    t = 1.0 + np.arange(20) * 0.005
    z = np.zeros((20, 6))
    run = RunLog(t, z, z, z, np.zeros(20), z, np.zeros(0), [], Health.absent(), meta={}, exact=True)
    p = write_run(
        tmp_path / "x.tape.mcap",
        {"schema": tape.SCHEMA, "run_kind": "mystery", "machine": "emu", "scale": None, "hz": None},
        run,
        trim=None,
        loop=None,
        ended="done",
    )
    with pytest.raises(ValueError, match="one of \\['legs-run', 'script', 'session'\\]"):
        tape_export.export(p, tmp_path / "out")


def test_stream_arrivals_are_tape_events_of_their_own_and_stay_out_of_the_documents_events(tmp_path):
    """#390: a session recording's stream targets (realrecord.ServedRecording.arrived) are written as `stream_in` events with their link time,
    ask and target, counted apart on the end line; the document's `meta.events` (the replay page's list) holds the log's lines only."""
    log = {"t": 52.6, "kind": "mode", "mode": "stream"}
    arr = [
        {"t": 52.6 + k / 60, "kind": "stream_in", "ask": 10 + k, "target": [0.1 * k, 0, 0, 0, 0, 0]} for k in range(3)
    ]
    p = write_run(
        tmp_path / "s.tape.mcap",
        LEGACY_HEADER,
        served_run(1000),
        trim=None,
        loop={"ticks": 1000},
        ended="done",
        events=[log, *arr],
    )
    lines = list(lineio.lines(p))
    got = [x for x in lines if x.get("type") == "stream_in"]
    assert [(x["ask"], x["target"][0]) for x in got] == [(10, 0.0), (11, 0.1), (12, 0.2)]
    assert lines[-1]["log_events"] == 1 and lines[-1]["stream_in"] == 3
    m = json.loads(Path(tape_export.export(p, tmp_path / "runs")["path"]).read_text())["meta"]
    assert [e["kind"] for e in m["events"]] == ["mode"]


def test_the_reads_of_a_document_hold_no_nan_a_row_not_read_yet_is_the_nearest_that_was():
    q = np.full((5, 6), np.nan)
    q[2], q[3] = 1.0, 2.0
    got = np.asarray(tape_export.crank_reads(q))
    assert got[:, 0].tolist() == [1.0, 1.0, 1.0, 2.0, 2.0] and np.isfinite(got).all()
    assert tape_export.crank_reads(np.full((3, 6), np.nan)) is None


def test_the_score_is_over_the_scripts_own_stretch_not_the_way_home_before_it(tmp_path):
    """meta.script_t (the script's start in the document's t) and meta.script_T (its length) are the window the tracking is scored over: a recording
    that has them is scored inside [script_t, script_t + script_T], and the score says so (secs, samples)."""
    header = {
        **LEGACY_HEADER,
        "meta": {"script": "excite", "params": {"secs": 5.0}, "machine": "emu", "script_t0": 52.5, "script_T": 1.0},
    }
    p = write_run(tmp_path / "win1.tape.mcap", header, served_run(1000), trim=None, loop={"ticks": 1000}, ended="done")
    res = tape_export.export(p, tmp_path / "runs")
    doc = json.loads(Path(res["path"]).read_text())
    m = doc["meta"]
    assert m["script_t"] == 2.5 and m["script_T"] == 1.0
    inside = [x for x in doc["t"] if 2.5 <= x <= 3.5]
    assert 150 < len(inside) < len(doc["t"]) / 2  # (the window is a part of the run: 1 s of 5 s)
    assert m["tracking"]["samples"] == len(inside) and m["tracking"]["secs"] == 1.0 and res["tracking"] == m["tracking"]


def test_a_recording_does_not_take_a_name_an_older_gzip_recording_holds(tmp_path, monkeypatch):
    from host.served import realrecord

    monkeypatch.setenv("SP2_STATE_DIR", str(tmp_path))
    (tmp_path / "tapes").mkdir()
    old = tmp_path / "tapes" / "held1.tape.jsonl.gz"
    old.write_bytes(b"x")
    with pytest.raises(FileExistsError):
        realrecord.make(served_run(10), None, "held1", "synthetic", {"machine": "real:/dev/x"}, str(tmp_path / "runs"))
    assert old.read_bytes() == b"x" and not (tmp_path / "tapes" / "held1.tape.mcap").exists()


def test_a_run_that_ends_with_a_leg_unread_is_still_written(tmp_path, monkeypatch):
    """#880: a lost enable leaves a leg's read and its sent angle NaN on the last ticks; the document holds no NaN, so none of it was written."""
    from core.rig import rig_of

    monkeypatch.setenv("SP2_STATE_DIR", str(tmp_path))
    rig = rig_of()
    run = served_run(1000)
    run.read_q[900:, 2] = np.nan
    sent = run.read_q.copy()
    doc = tape_export.script_document(
        rig, run, None, "lost", "lost", {}, sent=cast(Any, SimpleNamespace(arrays=lambda: (run.tick_t, sent)))
    )
    (tmp_path / "runs").mkdir()
    tape_export.write_doc(tmp_path / "runs", doc, rig)  # (refuses a NaN anywhere in q, base or extra)
    assert np.isfinite(doc["extra"]["sent"]).all()


def test_a_runs_tracking_says_whether_its_numbers_count():
    from host.safety.ladder import EMU_LATE_MAX, OVERRUN_MAX, loop_health

    loop = {"ticks": 10_000, "overruns": int(OVERRUN_MAX * 10_000), "skipped": 0, "max_ms": 3.0, "load1": 2.0}
    real, over = loop_health(loop, "real:/dev/x")["loop"], loop_health({**loop, "skipped": 1}, "real:/dev/x")["loop"]
    assert real["valid"] is True and real["why"] is None and real["load1"] == 2.0
    assert over["valid"] is False and "ran late" in over["why"]  # (a tick never run counts as a late one)
    at = {**loop, "overruns": int(EMU_LATE_MAX * 10_000)}
    assert loop_health(at, "emu")["loop"]["valid"] is True
    assert (
        loop_health({**at, "overruns": at["overruns"] + 1}, "emu")["loop"]["valid"] is False
    )  # (the emulator's ceiling is the lower one)
    assert loop_health(loop, "emu")["loop"]["valid"] is False
    assert loop_health(None, "emu") == loop_health({"ticks": 0}, "emu") == loop_health({"ticks": 5}, "emu") == {}


def test_a_loop_with_unmeasured_skipped_is_judged_on_its_overruns_and_keeps_none():
    """#1725: a daemon recording's skipped is None (the daemon counts no never-run ticks: rt_loop.rs ticks each wake and counts a wake a
    period late as an overrun). The verdict rests on the measured overruns; None stays None in the loop block, never read as a measured 0."""
    from host.safety.ladder import OVERRUN_MAX, loop_health

    loop = {"ticks": 10_000, "overruns": int(OVERRUN_MAX * 10_000), "skipped": None, "max_ms": 3.0, "load1": 2.0}
    got = loop_health(loop, "real:/dev/x")["loop"]
    assert got["valid"] is True and got["skipped"] is None, got
    over = loop_health({**loop, "overruns": loop["overruns"] + 1}, "real:/dev/x")["loop"]
    assert over["valid"] is False and over["skipped"] is None, over


def test_a_run_of_identified_legs_is_scored_on_those_legs(tmp_path):
    """The export's measured pose is the FK of the legs the session drove (the recording's `meta.legs_geom`), not CAD's: reads that are
    exactly the identified legs' cranks for the setpoint score 0 there, and millimetres off on CAD's (#931)."""
    from core.rig import rig_of
    from host.cal import geomstore as GS
    from host.emu import geomread
    from host.session.host import Host
    from kin import mech as MK

    rig = rig_of()
    legs = np.zeros((6, MK.NL))
    legs[:, MK.NAMES.index("z")] = [0.025, -0.01, -0.003, -0.027, 0.004, -0.008]
    geom = {geomread.MECH: {"legs": legs.tolist(), "names": list(MK.NAMES)}}
    host = Host(rig)
    host.use_ik(GS.ik(geom, rig), geom)
    run = served_run(1000)
    q = np.zeros(6)
    for k, pose in enumerate(run.setpoint):
        run.read_q[k] = run.sent[k] = q = host.ik.solve(pose, q)
    on = tape_export.script_document(rig, run, None, "id", "id", {"legs_geom": geom})["meta"]["tracking"]
    off = tape_export.script_document(rig, run, None, "cad", "cad", {})["meta"]["tracking"]
    assert on["track_mm"]["max"] < 0.05 and off["track_mm"]["rms"] > 1.0, (on["track_mm"], off["track_mm"])


def test_a_recording_keeps_the_legs_its_host_drives():
    """`meta.legs_geom` is the mechanism section of what the host's IK was built from (Host.use_ik), not the fit's records (#931)."""
    from core.rig import rig_of
    from host.cal import geomstore as GS
    from host.emu import geomread
    from host.served import realrecord
    from host.session.host import Host
    from kin import mech as MK

    rig = rig_of()
    mech = {"legs": np.zeros((6, MK.NL)).tolist(), "names": list(MK.NAMES)}
    geom = {geomread.MECH: mech, geomread.FIT: {"recs": []}}
    host = Host(rig)
    host.use_ik(GS.ik(geom, rig), geom)
    rec = realrecord.ServedRecording("n", "l", {"kind": "session", "machine": "emu"})
    rec.attach(host, cast(Any, SimpleNamespace(msg=None, link=None)))
    rec.detach()
    assert rec.meta["legs_geom"] == {geomread.MECH: mech}


def test_a_manifest_carries_a_balance_trials_ball_score_for_the_listing(tmp_path):
    """`runs list` says a trial's verdict from the catalogue, without opening its document."""
    tape_path, doc_path = tmp_path / "b.mcap", tmp_path / "b.json"
    tape_path.write_bytes(b"t")
    for meta, want in (({"ball": {"score": {"held_s": 9.0}, "off": [[0, 1, 2]]}}, {"held_s": 9.0}), ({}, None)):
        doc = {"name": "b", "t": [0.0, 1.0], "meta": meta}
        doc_path.write_text(json.dumps(doc))
        assert json.loads(runbundle.write_manifest(tape_path, doc_path, doc, None).read_text())["ball"] == want
