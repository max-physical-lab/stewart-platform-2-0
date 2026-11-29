"""The crank rig's derived tracking-error gate (X63 ①, host/crankrig/errgate.py): the thresholds come from the derived file inside their
scope (no external load), fall back to the CURRENT 4 deg when the file is missing, broken or out of scope, and a run's gate defaults to
T_ramp. The derived file is pinned to its 196 runs (provenance, the scope and the per-run maxima), and derive() reproduces it from a run."""

import gzip
import json
from pathlib import Path

import numpy as np
import pytest

from host.crankrig import errgate, crankmap

FIX = Path(__file__).resolve().parent / "fixtures/legs_rollplus_60dps.json.gz"


def _rollplus_jsonl(path: Path) -> Path:
    with gzip.open(FIX, "rt", encoding="utf-8") as f:
        d = json.load(f)
    with open(path, "w", encoding="utf-8") as out:
        for t, c, r in zip(d["t"], d["cmd"], d["read"]):
            out.write(json.dumps({"kind": "tick", "t": t, "theta_cmd": c, "theta_read": r}) + "\n")
    return path


def test_missing_file_falls_back_to_current(tmp_path):
    assert errgate.thresholds(path=tmp_path / "none.json") == {"hold": 4.0, "ramp": 4.0, "source": "current"}


def test_broken_or_foreign_file_falls_back(tmp_path):
    bad = tmp_path / "bad.json"
    bad.write_text("{not json")
    assert errgate.thresholds(path=bad)["source"] == "current"
    other = tmp_path / "other.json"
    other.write_text(json.dumps({"schema": "x", "scope": errgate.SCOPE, "hold": 1, "ramp": 1}))
    assert errgate.thresholds(path=other)["source"] == "current"


def test_the_derived_file_is_pinned_to_its_196_runs():
    d = json.loads(errgate.DATA.read_text())
    assert d["schema"] == errgate.SCHEMA and d["scope"] == errgate.SCOPE
    assert d["n_runs"] == 196 == len(d["provenance"]) == len(d["per_run"])
    assert d["machine"] == "real:/dev/cu.usbmodem101"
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


def test_too_few_runs_refuse_to_derive(tmp_path):
    run = _rollplus_jsonl(tmp_path / "r.jsonl")
    with pytest.raises(ValueError, match="need 100"):
        errgate.derive([run], out=tmp_path / "e.json")


def test_derive_writes_the_file_and_it_is_read_back(tmp_path, monkeypatch):
    monkeypatch.setattr(errgate, "MIN_RUNS", 1)
    run = _rollplus_jsonl(tmp_path / "rollplus.jsonl")
    out = tmp_path / "e.json"
    doc = errgate.derive([run], out=out, machine="test")
    assert doc["n_runs"] == 1 and doc["provenance"] == ["rollplus"] and doc["per_run"]["rollplus"][1] > 0
    assert errgate.thresholds(path=out) == {"hold": doc["hold"], "ramp": doc["ramp"], "source": "derived"}
    assert doc["hold"] == pytest.approx(2 * doc["per_run"]["rollplus"][0])  # q99 of one run is that run
