"""#737: delivery's signature is its timing(); -o elsewhere always measures, and each checkout records its own provenance (the
sharing itself: tests/test_kept.py)."""

import json
import sys

import pytest

from host.session import delivery


@pytest.fixture
def checkout(tmp_path, monkeypatch):
    """main() of a checkout, run over a fake measurement: (run(name, argv) -> its product, the measurements, the records)."""
    measured, records, terms = [], [], {"rate": 1}

    def measure(n):
        measured.append(n)
        return {"spread": len(measured), "timing": dict(terms)}

    monkeypatch.setenv("SP2_PRODUCT_CACHE", str(tmp_path / "cache"))
    monkeypatch.delenv("SP2_REMAKE", raising=False)
    monkeypatch.setattr(delivery, "measure", measure)
    monkeypatch.setattr(delivery, "timing", lambda: dict(terms))
    monkeypatch.setattr(delivery.provenance, "record", lambda product, *a: records.append(a[-1]))

    def run(name, argv=()):
        out = tmp_path / name
        out.mkdir(exist_ok=True)
        monkeypatch.setattr(delivery, "OUT", out / "delivery.json")
        monkeypatch.setattr(sys, "argv", ["delivery", "-j", "1", *argv])
        delivery.main()
        return json.loads((out / "delivery.json").read_text()) if (out / "delivery.json").exists() else None

    return run, measured, records, terms


def test_a_second_checkout_copies_the_measurement_and_records_it(checkout):
    run, measured, records, _ = checkout
    assert run("a") == run("b") == {"spread": 1, "timing": {"rate": 1}}
    assert len(measured) == 1 and records == [{"rate": 1}] * 2


def test_another_signature_is_measured(checkout):
    run, measured, _, terms = checkout
    run("a")
    terms["rate"] = 2
    assert run("b") == {"spread": 2, "timing": {"rate": 2}}


def test_an_output_elsewhere_is_always_measured(checkout, tmp_path):
    run, measured, records, _ = checkout
    run("a")
    run("a", ["-o", str(tmp_path / "x.json")])
    assert len(measured) == 2 and len(records) == 1
