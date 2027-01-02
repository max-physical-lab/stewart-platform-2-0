"""The routines' catalogue (host/served/routinebook.py): state derived from the run folder by the compiled routine's id, and the `runs` message that carries it."""

import numpy as np
import pytest
from hwc.serve.routines import model
from hwc.serve.routines.model import Routine, plot
from hwc.serve.routines.store import Shelf

from host import routines
from host.routines import compiled
from host.served import routinebook
from tests.helpers import stamp


def routine(k: float) -> Routine:
    rows = np.zeros((51, 6))
    rows[1:, 2] = k * np.sin(np.arange(1, 51) * 0.1)
    return Routine(np.rint(rows * 1e6).astype("<i4"), 10_000)


@pytest.fixture
def folders(monkeypatch, tmp_path):
    monkeypatch.setenv("SP2_STATE_DIR", str(tmp_path / "state"))
    monkeypatch.setenv("SP2_ROUTINES_DIR", str(tmp_path / "routines"))
    return tmp_path


def run(name, rid, at, ended="done"):
    return {"name": name, "at": at, "ended": ended, "routine": {"name": "any", "id": rid} if rid else None}


def test_state_is_ran_for_a_routine_a_run_names_by_id_and_unrun_otherwise(folders):
    a, b = routine(3.0), routine(4.0)
    root = folders / "routines"
    Shelf(root, routines.kind()).save("a", a, None, stamp())
    Shelf(root, routines.kind()).save("b", b, None, stamp())
    aid = model.id_of(a.id, stamp())
    runs = [run("later", aid, 30), run("plain", None, 20), run("first", aid, 10, "stopped")]  # (newest first)
    got = {d["name"]: d for d in routinebook.catalogue(runs)}
    assert (got["a"]["state"], got["a"]["runs"], got["a"]["last"]) == (
        "ran",
        2,
        {"name": "later", "at": 30, "ended": "done"},
    )
    assert (got["b"]["state"], got["b"]["runs"], got["b"]["last"]) == ("unrun", 0, None)
    assert got["a"]["conditions"] == compiled.brief(stamp()) and got["a"]["conditions"].startswith(
        "space ssssssss"
    )  # (what it was compiled for, in a line)


def test_the_same_table_compiled_for_another_machine_is_another_routine_with_its_own_runs(folders):
    r = routine(3.0)
    root = folders / "routines"
    Shelf(root, routines.kind()).save("here", r, None, stamp(space="a" * 16))
    Shelf(root, routines.kind()).save(
        "there", r, None, stamp(space="b" * 16)
    )  # (the same table: saved, not refused as the same routine)
    by = {d["name"]: d for d in routinebook.catalogue([run("r", model.id_of(r.id, stamp(space="b" * 16)), 1)])}
    assert (by["here"]["state"], by["there"]["state"]) == ("unrun", "ran") and by["here"]["id"] != by["there"]["id"]


def test_the_join_is_the_id_so_a_run_of_a_deleted_name_does_not_count_for_a_new_routine_of_that_name(folders):
    old, new = routine(3.0), routine(5.0)
    root = folders / "routines"
    Shelf(root, routines.kind()).save("w", old, None, stamp())
    Shelf(root, routines.kind()).delete("w")
    Shelf(root, routines.kind()).save("w", new, None, stamp())
    (got,) = routinebook.catalogue([run("r", model.id_of(old.id, stamp()), 1)])
    assert got["state"] == "unrun"


def test_a_document_that_cannot_be_read_is_listed_with_its_error_and_no_state_claim(folders):
    root = folders / "routines"
    Shelf(root, routines.kind()).save("ok", routine(3.0), None, stamp())
    (root / "bad.routine.json").write_text("{")
    got = {d["name"]: d for d in routinebook.catalogue([])}
    assert "error" in got["bad"] and got["bad"]["state"] == "unrun"
    assert got["ok"]["state"] == "unrun"


def test_the_message_is_one_listing_of_the_runs_folder_for_both_lists(folders):
    Shelf(folders / "routines", routines.kind()).save("a", routine(3.0), None, stamp())
    m = routinebook.message(7)
    assert (m["type"], m["to"], m["runs"], [d["name"] for d in m["routines"]]) == ("runs", 7, [], ["a"])
    assert "to" not in routinebook.message()
    asked = routinebook.message(
        7, "cli-3"
    )  # (host.client's `runs list`: the id it asked with and ok, which its ask waits for)
    assert (asked["id"], asked["ok"]) == ("cli-3", True) and "id" not in m


def test_plot_keeps_the_swing_of_a_fast_sweep_that_a_spread_of_points_would_alias():
    n = 20_001
    t = np.arange(n) * 0.0025
    rows = np.zeros((n, 6))
    rows[:, 0] = 5.0 * np.sin(2 * np.pi * 37.0 * t) * np.minimum(1, t)  # 37 Hz: ~7 rows per period at 2.5 ms
    r = Routine(np.rint(rows * 1e6).astype("<i4"), 2_500)
    p = plot(r, bins=100)
    assert len(p["t"]) == len(p["lo"]) == len(p["hi"]) == 100 and p["end"] == pytest.approx(r.duration)
    assert (
        max(h[0] for h in p["hi"]) > 4.5 and min(low[0] for low in p["lo"]) < -4.5
    )  # the envelope reaches the amplitude
    assert all(all(low[a] <= h[a] for a in range(6)) for low, h in zip(p["lo"], p["hi"], strict=True))
