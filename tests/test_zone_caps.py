"""The net-line ratchet per zone (tools/complexity_gate.py, #1028): a zone over its cap fails, a cap only goes down, and the caps file may not be
raised against BASE (tools/allowance_gate.py)."""

import json

import pytest

from tools import allowance_gate as ag
from tools import complexity_gate as cg

SELECTED_BY = ("tools/complexity_gate.py", "tools/allowance_gate.py", "tools/zone_caps.json")


@pytest.fixture
def caps(tmp_path, monkeypatch):
    path = tmp_path / "zone_caps.json"
    monkeypatch.setattr(cg, "CAPS", path)
    monkeypatch.setattr(cg, "ROOT", tmp_path)
    return path


def test_a_zone_over_its_cap_is_named_with_the_excess(caps):
    caps.write_text(json.dumps({"host": 100, "tests": 100}))
    problems = cg.check_zones({"host": 130, "tests": 100})
    assert len(problems) == 1 and "zone host/ is 30 lines over its cap (130 > 100)" in problems[0]


def test_a_missing_caps_file_or_zone_fails(caps):
    assert "is missing" in cg.check_zones({"host": 1, "tests": 1})[0]
    caps.write_text(json.dumps({"host": 5}))
    assert cg.check_zones({"host": 1, "tests": 1}) == ["zone tests/ has no cap in tools/zone_caps.json"]


def test_a_cap_only_goes_down(caps):
    allow = cg.ALLOWANCE
    cg.write_caps({"host": 1000, "tests": 2000})
    assert json.loads(caps.read_text()) == {"host": 1000 + allow["host"], "tests": 2000 + allow["tests"]}
    cg.write_caps({"host": 900, "tests": 3000})  # deleted in host, grew in tests: host's cap drops, tests' stays
    assert json.loads(caps.read_text()) == {"host": 900 + allow["host"], "tests": 2000 + allow["tests"]}


def test_the_caps_file_is_judged_against_base_and_a_new_file_is_adopted():
    base = ag.parse("json", '{"host": 100}')
    assert ag.compare(base, ag.parse("json", '{"host": 101}')) == ["host raised: 100 -> 101"]
    assert ag.compare(base, ag.parse("json", '{"host": 99}')) == []
    assert ag.at_base("HEAD", "tools/no-such-file-at-any-commit.json") is None
