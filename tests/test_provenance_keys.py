"""The provenance keys are one list (tape.PROVENANCE_KEYS): every header carries them, a script recording's export echoes them in its meta,
and a key added to the list reaches both. The calibration a recording stamps is the one it armed with, not the file at write time."""

import json
from pathlib import Path

import numpy as np

from host.served import realrecord
from host.tapes import tape
from host.served import tape_export
from host.tapes.runlog import Health, RunLog


def _run(n: int = 1000) -> RunLog:
    t = 50.0 + np.arange(n) * 0.005
    home = np.zeros(6)
    rng = np.random.default_rng(3)
    return RunLog(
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


def _meta(n: int = 1000) -> dict:
    return {
        "script": "excite",
        "params": {},
        "machine": "emu",
        "rate": 200.0,
        "fw": 1,
        "cfg": 2,
        "ended": "done",
        "loop": {"ticks": n},
    }


def test_header_carries_every_provenance_key(monkeypatch):
    monkeypatch.setattr(tape, "calibration_identity", lambda: {"calibration_sha": "c" * 64})
    h = tape.header("script", channels={}, machine="emu", scale=None, hz=200.0, fw=1, cfg=2)
    assert set(tape.PROVENANCE_KEYS) <= h.keys()
    assert h["calibration_sha"] == "c" * 64


def test_export_meta_echoes_every_provenance_key(tmp_path, monkeypatch):
    monkeypatch.setenv("SP2_STATE_DIR", str(tmp_path))
    out = realrecord.make(_run(), None, "prov1", "synthetic", _meta(), str(tmp_path / "runs"))
    m = json.loads(Path(str(out["path"])).read_text())["meta"]
    assert set(tape.PROVENANCE_KEYS) <= m.keys()
    assert set(realrecord.TAPE_OWNED) >= set(
        tape.PROVENANCE_KEYS
    )  # the recorder's run meta never holds a provenance key twice


def test_a_new_provenance_key_shows_in_the_header_and_the_export_meta(tmp_path, monkeypatch):
    """Adding a key to PROVENANCE_KEYS (with a value the header builder supplies) puts it in the recorded header and the document's meta."""
    monkeypatch.setenv("SP2_STATE_DIR", str(tmp_path))
    base = tape.static_provenance()
    monkeypatch.setattr(tape, "static_provenance", lambda: {**base, "probe": "p1"})
    monkeypatch.setattr(tape, "PROVENANCE_KEYS", (*tape.PROVENANCE_KEYS, "probe"))
    out = realrecord.make(_run(), None, "prov2", "synthetic", _meta(), str(tmp_path / "runs"))
    assert tape.read(tmp_path / "tapes" / "prov2.tape.mcap").header["probe"] == "p1"
    assert json.loads(Path(str(out["path"])).read_text())["meta"]["probe"] == "p1"


def test_the_recording_stamps_the_calibration_it_armed_with(tmp_path, monkeypatch):
    monkeypatch.setenv("SP2_STATE_DIR", str(tmp_path))
    monkeypatch.setattr(
        tape, "calibration_identity", lambda: {"calibration_sha": "write-time" * 4}
    )  # the file changed since the arm
    out = realrecord.make(
        _run(), None, "cal1", "synthetic", {**_meta(), "calibration_sha": "a" * 64}, str(tmp_path / "runs")
    )
    assert tape.read(tmp_path / "tapes" / "cal1.tape.mcap").header["calibration_sha"] == "a" * 64
    assert json.loads(Path(str(out["path"])).read_text())["meta"]["calibration_sha"] == "a" * 64


def test_sha1_label():
    assert tape.sha1_label("0" * 40) and tape.sha1_label("ab12" * 10)
    assert not tape.sha1_label("A" * 40) and not tape.sha1_label("a" * 39) and not tape.sha1_label("a" * 41)
    assert not tape.sha1_label(None) and not tape.sha1_label(b"a" * 40)


def test_export_reads_the_key_list_it_is_given():
    """tape_export echoes tape.PROVENANCE_KEYS itself (no copy of its own): a header's provenance keys reach the document's meta."""
    assert "calibration_sha" in tape.PROVENANCE_KEYS and not hasattr(tape_export, "PROVENANCE_META")
