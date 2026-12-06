"""The verbs that touch only data, not the machine (the routines' compile, get, save, delete; the runs' list and delete) take no lease and need no power state,
and are taken while the simulation is paused: the routines page plans and manages run data with no one driving (docs/entrypoints.md). The verbs that do
move the machine keep the lease."""

import pytest

from host.contract import verbs

DATA = [("routines", "compile"), ("routines", "get"), ("routines", "save"), ("routines", "delete"), ("routines", "list"), ("runs", "list"), ("runs", "delete")]
MOVES = [("script", None), ("stopScript", None), ("mode", None), ("power", "enable")]


def row(t, a):
    (v,) = [r for r in verbs.rows() if (r.type, r.action) == (t, a)]
    return v


@pytest.mark.parametrize(("t", "a"), DATA)
def test_a_data_verb_needs_no_lease_no_power_and_is_taken_paused(t, a):
    v = row(t, a)
    assert v.lease == "free" and v.power == "any" and v.paused_ok and not v.drives and not v.needs_device


@pytest.mark.parametrize(("t", "a"), [m for m in MOVES if m != ("stopScript", None)])
def test_a_verb_that_moves_or_records_the_machine_keeps_the_lease(t, a):
    assert row(t, a).lease == "lease"
