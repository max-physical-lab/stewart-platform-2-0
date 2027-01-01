"""The verbs that touch only data, not the machine (the routines' compile, get, save, delete; the runs' list and delete; the job journal's lookup) take no lease and need no power state,
and are taken while the simulation is paused: the routines page plans and manages run data with no one driving (docs/entrypoints.md). The verbs that do
move the machine keep the lease."""

import pytest

from host.contract.verbtable import VERBS as verbs

DATA = [
    ("routines", "compile"),
    ("routines", "get"),
    ("routines", "save"),
    ("routines", "delete"),
    ("routines", "list"),
    ("runs", "list"),
    ("runs", "delete"),
    ("job", None),
]
MOVES = [("script", None), ("stopScript", None), ("mode", None), ("power", "enable")]


def row(t, a):
    (v,) = [r for r in verbs.rows() if (r.type, r.action) == (t, a)]
    return v


@pytest.mark.parametrize(("t", "a"), DATA)
def test_a_data_verb_needs_no_lease_no_power_and_is_taken_paused(t, a):
    v = row(t, a)
    assert v.lease == "free" and v.power == "any" and v.paused_ok and not v.drives and not v.needs_device
    assert v.data  # (published in hello.verbs: a page playing a recording leaves it open, web/control/gate/gate.js)


@pytest.mark.parametrize(("t", "a"), [m for m in MOVES if m != ("stopScript", None)])
def test_a_verb_that_moves_or_records_the_machine_keeps_the_lease(t, a):
    assert row(t, a).lease == "lease"


def test_the_data_rows_are_these_and_no_verb_that_moves_the_machine_is_one():
    assert {r.key for r in verbs.rows() if r.data} == set(DATA)
    assert not any(row(t, a).data for t, a in MOVES)
    assert all(h.get("data") is True for h in verbs.hello_verbs("emu") if (h["type"], h["action"]) in DATA)
