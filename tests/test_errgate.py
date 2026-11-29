"""The crank rig's derived tracking-error gate (X63 ①, host/crankrig/errgate.py): the thresholds come from the derived file inside their
scope (no external load, planned at most the sampled peak), fall back to the CURRENT 4 deg when the file is missing, broken or out of
scope, and a run's gate defaults to T_ramp. A run planned above the sampled peak is out of range: ramp None (record only), hold CURRENT.
The derived file is pinned to its 196 runs (provenance, the scope and the per-run maxima), and derive() reproduces it from a run."""

import gzip
import json
import math
from pathlib import Path

import numpy as np
import pytest

from host.crankrig import errgate, crankmap

FIX = Path(__file__).resolve().parent / "fixtures/legs_rollplus_60dps.json.gz"


def _rollplus_jsonl(path: Path) -> Path:
    """The fixture's ticks as a run file, with a header of a 20 deg/s roundtrip (far 10 deg: dur = far * pi / peak, size_run)."""
    with gzip.open(FIX, "rt", encoding="utf-8") as f:
        d = json.load(f)
    header = {"kind": "header", "mode": "roundtrip", "to": [10.0] * 6, "th0": [0.0] * 6, "dur": 10 * math.pi / 20}
    with open(path, "w", encoding="utf-8") as out:
        out.write(json.dumps(header) + "\n")
        for t, c, r in zip(d["t"], d["cmd"], d["read"]):
            out.write(json.dumps({"kind": "tick", "t": t, "theta_cmd": c, "theta_read": r}) + "\n")
    return path


def _cap() -> float:
    return json.loads(errgate.DATA.read_text())["scope"]["peak_dps_max"]


def test_missing_file_falls_back_to_current(tmp_path):
    assert errgate.thresholds(path=tmp_path / "none.json") == {"hold": 4.0, "ramp": 4.0, "source": "current"}


def test_broken_or_foreign_file_falls_back(tmp_path):
    bad = tmp_path / "bad.json"
    bad.write_text("{not json")
    assert errgate.thresholds(path=bad)["source"] == "current"
    other = tmp_path / "other.json"
    other.write_text(json.dumps({"schema": "x", "scope": {"no_external_load": True}, "hold": 1, "ramp": 1}))
    assert errgate.thresholds(path=other)["source"] == "current"


def test_the_derived_file_is_pinned_to_its_196_runs():
    d = json.loads(errgate.DATA.read_text())
    assert d["schema"] == errgate.SCHEMA and d["scope"]["no_external_load"] is True
    assert d["n_runs"] == 196 == len(d["provenance"]) == len(d["per_run"])
    assert d["machine"] == "real:/dev/cu.usbmodem101"
    peaks = [v[2] for v in d["per_run"].values()]
    assert max(peaks) <= d["scope"]["peak_dps_max"] < max(peaks) + 0.1  # the cap is the sampled max, rounded up to 0.1 deg/s
    t = errgate.thresholds()
    assert t["source"] == "derived" and t["hold"] == pytest.approx(d["hold"]) and t["ramp"] == pytest.approx(d["ramp"])
    assert t["hold"] == pytest.approx(2 * d["q99"]["hold_max"]) and t["ramp"] == pytest.approx(2 * d["q99"]["ramp_max"])
    assert abs(t["hold"] - 0.455) < 0.01 and abs(t["ramp"] - 4.636) < 0.02


def test_outside_the_scope_the_current_values_stand():
    assert errgate.thresholds("envelope") == {"hold": 4.0, "ramp": 4.0, "source": "current"}
    assert errgate.scope_of("ball") == errgate.scope_of("catch") == errgate.scope_of("rally") == "envelope"
    assert errgate.scope_of("roundtrip") == errgate.SCOPE


def test_a_run_gate_defaults_to_t_ramp_and_err_limit_reads_the_scope():
    start = crankmap.parse_start({"to": 10, "peak": 20}, np.zeros(6))
    assert start.gate == errgate.thresholds()["ramp"]
    assert crankmap.parse_start({"to": 10, "peak": 20, "gate": 2.5}, np.zeros(6)).gate == 2.5
    assert crankmap.err_limit([], 0, "running", start.gate) == start.gate
    assert crankmap.err_limit((), 0, None, None, scope="envelope") == 4.0


def test_a_run_planned_above_the_sampled_peak_falls_back(tmp_path, monkeypatch, capsys):
    monkeypatch.setattr(errgate, "_HINTED", set())
    cap = _cap()
    assert errgate.thresholds(peak_dps=cap)["source"] == "derived"  # the sampled max itself is in range
    fast = cap + 7.25
    assert errgate.thresholds(peak_dps=fast) == {"hold": 4.0, "ramp": None, "source": "out-of-range", "peak_dps": fast, "peak_dps_max": cap}
    assert "rederive" in capsys.readouterr().err.lower()
    start = crankmap.parse_start({"to": 10, "peak": fast}, np.zeros(6))
    assert start.gate is None  # record only, no ramp gate
    assert crankmap.err_limit([0], 0, None, None, peak_dps=fast) is None  # a ramp leg: no gate
    assert crankmap.err_limit([0], 1, None, None, peak_dps=fast) == 4.0  # a held leg: the CURRENT 4 deg


def test_too_few_runs_refuse_to_derive(tmp_path):
    run = _rollplus_jsonl(tmp_path / "r.jsonl")
    with pytest.raises(ValueError, match="need 100"):
        errgate.derive([run], out=tmp_path / "e.json")


def test_derive_writes_the_file_and_it_is_read_back(tmp_path, monkeypatch):
    monkeypatch.setattr(errgate, "MIN_RUNS", 1)
    run = _rollplus_jsonl(tmp_path / "rollplus.jsonl")
    out = tmp_path / "e.json"
    doc = errgate.derive([run], out=out, machine="test")
    assert doc["n_runs"] == 1 and doc["provenance"] == ["rollplus"]
    assert doc["per_run"]["rollplus"][2] == pytest.approx(20.0)  # the planned peak is the header's requested one
    assert doc["scope"] == {"no_external_load": True, "peak_dps_max": 20.0}
    assert doc["hold"] == pytest.approx(2 * doc["per_run"]["rollplus"][0])  # q99 of one run is that run
    assert errgate.thresholds(path=out) == {"hold": doc["hold"], "ramp": doc["ramp"], "source": "derived"}
    assert errgate.thresholds(path=out, peak_dps=21.0)["source"] == "out-of-range"
