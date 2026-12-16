"""A record keeps what it ran on (host/tapes/pins.py, #1006): the writer attaches the rig and the calibration its header names by sha (the
calibration found in its history too), a reader takes them back on a machine that has neither, and a record whose input is nowhere is
refused by name, never read with today's. The offline readers (bench/inputs.py) read each tape with its own."""

from __future__ import annotations

import json
import math

import pytest

from bench import inputs
from core import paths
from host.cal import calhist
from host.tapes import mcaptape, pins

CAMERA = {
    "position": [0.0, 0.0, 42.9],
    "dir": [0.0, 0.0, 1.0],
    "up": [0.0, -1.0, 0.0],
    "right": [1.0, 0.0, 0.0],
    "resolution": [1280, 960],
    "fov_v_deg": 73.0,
    "acrylic": {"n": 1.49, "slabs_home_z": [[47.0, 49.0], [183.6, 189.6]]},
    "home_plate_top": {"z": 189.6},
}
RIG = {"camera": CAMERA, "platform": {"center": [0.0, 0.0, 200.0], "radius": 140.0}, "note": "the run's"}
CAL = {"rev": 3, "lens": {"f": 1.0}}


def _machine(tmp_path, monkeypatch, *, rig: dict | None, live: dict | None, history: tuple[dict, ...] = ()) -> None:
    """This machine's served rig, calibration file and the calibration's history (rev 1, 2, ...)."""
    tmp_path.mkdir(parents=True, exist_ok=True)
    rig_file = tmp_path / "rig.json"
    rig_file.unlink(missing_ok=True)
    if rig is not None:
        rig_file.write_bytes(json.dumps(rig).encode())
    monkeypatch.setattr(paths, "rig_json", lambda: rig_file)
    cal = tmp_path / "calibration.json"
    monkeypatch.setenv("SP2_CALIBRATION", str(cal))
    cal.unlink(missing_ok=True)
    if live is not None:
        cal.write_bytes(calhist.canonical(live))
    for rev, doc in enumerate(history, 1):
        data = calhist.canonical(doc)
        f = calhist.write_snapshot(
            tmp_path / "calibration.history", rev, "test", "2026-12-14T00:00:00Z", data, fsync=False
        )
        calhist.append_index(
            tmp_path / "calibration.history", {"rev": rev, "file": f.name, "sha256": calhist.digest(data)}, fsync=False
        )


def _sha(doc: dict, canonical: bool = False) -> str:
    return calhist.digest(calhist.canonical(doc) if canonical else json.dumps(doc).encode())


def _tape(path, header: dict, ticks: int = 3):
    lines = [{"kind": "header", "t": 1.0, "git": "abc1234", **header}]
    lines += [{"kind": "tick", "t": 1.0 + i * 0.001, "theta": [0.0] * 6} for i in range(ticks)]
    return mcaptape.write(path, [*lines, {"kind": "end", "t": 2.0}])


def test_a_record_reads_back_with_what_it_ran_on_where_neither_is(tmp_path, monkeypatch):
    old = {**CAL, "rev": 2, "lens": {"f": 0.9}}
    _machine(
        tmp_path / "felix", monkeypatch, rig=RIG, live=CAL, history=(CAL, old)
    )  # the run used rev 2: found in the history
    made = _tape(tmp_path / "run.tape.mcap", {"rig_sha": _sha(RIG), "calibration_sha": _sha(old, canonical=True)})
    assert set(pins.attached(made)) == {pins.RIG, pins.CALIBRATION}
    today = {**RIG, "camera": {**CAMERA, "fov_v_deg": 60.0}, "note": "today's"}
    _machine(tmp_path / "laptop", monkeypatch, rig=today, live=None)  # another rig served, no calibration at all
    rec = pins.Record.of(made, {"rig_sha": _sha(RIG), "calibration_sha": _sha(old, canonical=True)})
    assert rec.rig() == RIG and rec.calibration() == old
    got = inputs.of(str(made))  # the offline reader: the header from the file, the camera from the record's calibration
    assert (
        got.rig == RIG and got.file == made and got.cam.f == pytest.approx(480 / math.tan(math.radians(73.0) / 2))
    )  # the run's lens, not today's


def test_a_cut_record_keeps_its_inputs(tmp_path, monkeypatch):
    _machine(tmp_path / "m", monkeypatch, rig=RIG, live=CAL)
    made = _tape(
        tmp_path / "run.tape.mcap", {"rig_sha": _sha(RIG), "calibration_sha": _sha(CAL, canonical=True)}, ticks=2000
    )
    cut = tmp_path / "cut.tape.mcap"
    cut.write_bytes(
        made.read_bytes()[: made.stat().st_size // 2]
    )  # (a writer killed mid-run: no footer, a chunk half there)
    assert pins.attached(cut) == pins.attached(made) and len(pins.attached(cut)) == 2


def test_an_input_nowhere_is_refused_by_name_and_a_run_without_calibration_reads_with_none(tmp_path, monkeypatch):
    _machine(tmp_path / "m", monkeypatch, rig=RIG, live=None)
    made = _tape(
        tmp_path / "run.tape.mcap", {"rig_sha": "0" * 64, "calibration_sha": None}
    )  # a rig gone; a SIM run (no calibration file)
    assert pins.attached(made) == {}
    rec = pins.Record.of(made, {"rig_sha": "0" * 64, "calibration_sha": None, "git": "abc1234"})
    assert rec.calibration() is None
    with pytest.raises(pins.NotPinned, match="rig.json .sha256 000000000000, commit abc1234"):
        rec.rig()
    with pytest.raises(SystemExit, match="--rig FILE"):
        inputs.of(str(made))
    given = tmp_path / "given-rig.json"
    given.write_text(json.dumps(RIG))
    assert inputs.of(str(made), rig=given).rig == RIG  # a file given reads it
    with pytest.raises(
        pins.NotPinned, match="names no calibration.json"
    ):  # a header from before the key: unknown, not "none"
        pins.Record.of(made, {"rig_sha": _sha(RIG)}).calibration()


def test_a_record_before_attachments_is_read_by_its_shas_here(tmp_path, monkeypatch):
    _machine(tmp_path / "m", monkeypatch, rig=RIG, live=CAL)
    old = (
        tmp_path / "run.tape.jsonl"
    )  # (a JSON-lines tape: no attachments; its inputs are looked up by sha on this machine)
    old.write_text(
        json.dumps({"kind": "header", "rig_sha": _sha(RIG), "calibration_sha": _sha(CAL, canonical=True)}) + "\n"
    )
    rec = pins.Record.of(old, {"rig_sha": _sha(RIG), "calibration_sha": _sha(CAL, canonical=True)})
    assert pins.attached(old) == {} and rec.rig() == RIG and rec.calibration() == CAL
