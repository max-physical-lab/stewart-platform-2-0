"""The acceleration cap is ONE rule: host/safety/accel.py defines it and nothing else under host/ does (legsd keeps no
copy). A grep, so a second copy fails here, not on the machine."""

import pathlib
import re

ROOT = pathlib.Path(__file__).resolve().parents[1]
SELECTED_BY = ("host/*.py",)
DEFINED = re.compile(r"^\s*(A_LIM|A_LIM_NOTE|A_CLEAN_OBS|A_SLIP_OBS|A_MOTOR_BOUND)\s*(:[^=\n]+)?=", re.M)
LITERAL = re.compile(r"\b5[_,]?000(\.0)?\b")


def _sources():
    return sorted((ROOT / "host").rglob("*.py"))


def test_the_cap_names_are_assigned_only_in_safety_accel():
    own = ROOT / "host" / "safety" / "accel.py"
    hits = [
        f"{f.relative_to(ROOT)}: {m.group(0).strip()}"
        for f in _sources()
        if f != own
        for m in DEFINED.finditer(f.read_text())
    ]
    assert hits == []


def test_no_module_writes_the_5000_literal_next_to_an_acceleration():
    own = ROOT / "host" / "safety" / "accel.py"
    hits = []
    for f in _sources():
        if f == own:
            continue
        for n, line in enumerate(f.read_text().splitlines(), 1):
            if LITERAL.search(line) and re.search(r"accel|deg/s²|A_LIM", line, re.IGNORECASE):
                hits.append(f"{f.relative_to(ROOT)}:{n}: {line.strip()}")
    assert hits == []
