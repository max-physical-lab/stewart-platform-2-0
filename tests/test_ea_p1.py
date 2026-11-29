"""EA-P1's rules (tools/ea_p1.py), pure: the p99, each row's limit at its boundary, the runbook over a fake client, the verdict.
The felix side (tools/ea_p1_run.py) needs the P1 hub; it is exercised by `sh tools/ea-p1.sh` after the merges, not here."""

import importlib.util
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parent.parent
_spec = importlib.util.spec_from_file_location("ea_p1", ROOT / "tools" / "ea_p1.py")
ea = importlib.util.module_from_spec(_spec)
sys.modules["ea_p1"] = ea  # dataclasses looks the module up by name
_spec.loader.exec_module(ea)


def test_p99_is_the_nearest_rank_and_none_without_samples():
    assert ea.p99([]) is None
    assert ea.p99([5.0]) == 5.0
    assert ea.p99(list(range(1, 101))) == 99  # rank ceil(0.99 * 100) = 99
    assert ea.p99(list(range(1000))) == 989  # rank 990 (1-based): the 989th value (0-based)
    assert ea.p99([9.0, 1.0, 5.0]) == 9.0  # unsorted input: sorted first


def test_loop_row_passes_on_the_limits_and_fails_just_past_them():
    ok = {"p99_ms": 7.5, "overruns": 10, "loops": 1000, "loop_ms_max": 40.0}  # exactly 1 % overruns, p99 at the limit
    assert ea.loop_row(ok).ok
    assert not ea.loop_row({**ok, "p99_ms": 7.51}).ok
    assert not ea.loop_row({**ok, "overruns": 11}).ok  # 1.1 %


def test_loop_row_without_a_p99_is_a_failure_that_says_why():
    row = ea.loop_row({"overruns": 0, "loops": 12000, "loop_ms_max": 6.0})
    assert not row.ok and row.value == "no p99" and "LoopStats" in row.note


def test_loop_row_without_loops_is_a_failure():
    assert not ea.loop_row(None).ok and not ea.loop_row({"loops": 0}).ok


def test_takeover_row_boundary_and_missing():
    assert ea.takeover_row("platform", 6.0).ok
    assert not ea.takeover_row("platform", 6.01).ok
    row = ea.takeover_row("platform", None, "refused until the time ran out")
    assert not row.ok and row.note.startswith("refused")


def test_run_row_passes_a_clean_run_and_names_the_step_that_stopped_it():
    clean = [{"name": "claim", "ok": True, "s": 0.1, "error": ""}, {"name": "enable", "ok": True, "s": 1.0, "error": ""}]
    assert ea.run_row("platform", 1, clean).ok
    bad = clean + [{"name": "move", "ok": False, "s": 0.2, "error": "Refused: move: out of range"}]
    row = ea.run_row("platform", 2, bad)
    assert not row.ok and row.value == "stopped at move" and "out of range" in row.note
    assert not ea.run_row("platform", 3, []).ok


def test_an_expected_refusal_is_not_a_failure(monkeypatch):
    monkeypatch.setattr(ea, "EXPECTED_REFUSALS", frozenset({"Refused"}))
    steps = [{"name": "move", "ok": False, "s": 0.0, "error": "Refused: the rig is busy"}]
    assert ea.run_row("platform", 1, steps).ok


class FakeClient:
    def __init__(self, on_after: int = 1, fail: str | None = None):
        self.calls, self.fail, self.state, self.on_after = [], fail, "off", on_after
        self.polls = 0

    def claim(self):
        self.calls.append("claim")

    def power(self, action):
        self.calls.append(f"power {action}")
        if action == "enable":
            self.state = "on"
        elif action == "release":
            self.state = "off"

    def wait(self, state, timeout):
        self.calls.append(f"wait {state}")
        return self.state == state and self.fail != f"wait {state}"

    def close(self):
        self.calls.append("close")


def fake_clock():
    t = [0.0]

    def clock():
        t[0] += 0.5
        return t[0]
    return clock


def move_ok(client):
    client.calls.append("move")


def test_the_runbook_runs_steps_9_to_12_in_order_on_a_clean_hub():
    a, b = FakeClient(), FakeClient()
    steps = ea.runbook(a, "platform", move_ok, lambda: b, fake_clock())
    assert [s["name"] for s in steps] == ["claim", "enable", "release", "enable again", "move", "move (fresh client)"]
    assert all(s["ok"] for s in steps)
    assert a.calls == ["claim", "power enable", "wait on", "power release", "wait off", "power enable", "wait on", "move"]
    assert b.calls == ["move"]


def test_the_runbook_stops_at_the_first_step_that_fails_and_says_why():
    a = FakeClient(fail="wait on")
    steps = ea.runbook(a, "platform", move_ok, lambda: FakeClient(), fake_clock())
    assert [s["name"] for s in steps] == ["claim", "enable"]
    assert not steps[-1]["ok"] and "not on within" in steps[-1]["error"]


def test_the_runbook_fails_its_last_step_when_a_fresh_client_cannot_connect():
    def no_connect():
        raise ConnectionError("no hub")
    steps = ea.runbook(FakeClient(), "crank-level", move_ok, no_connect, fake_clock())
    assert steps[-1]["name"] == "move (fresh client)" and not steps[-1]["ok"] and "no hub" in steps[-1]["error"]


def test_the_runbook_never_raises_from_a_refused_move():
    def refuse(client):
        raise RuntimeError("Refused: move: theta out of range")
    steps = ea.runbook(FakeClient(), "crank-level", refuse, lambda: FakeClient(), fake_clock())
    assert steps[-1]["name"] == "move" and "out of range" in steps[-1]["error"]


def passing_rows():
    rows = [ea.run_row(rig, k, [{"name": "claim", "ok": True, "s": 0.1, "error": ""}])
            for rig in ea.RIGS for k in range(1, ea.RUNS + 1)]
    rows += [ea.takeover_row(rig, 4.2) for rig in ea.RIGS]
    rows.append(ea.loop_row({"p99_ms": 6.1, "overruns": 0, "loops": 12000}))
    return rows


def test_the_gate_passes_only_when_every_required_row_passes():
    code, full = ea.verdict(passing_rows())
    assert code == 0 and len(full) == len(ea.required()) == 9
    assert all(r.ok for r in full)


def test_a_missing_row_is_a_failure_not_a_skip():
    rows = [r for r in passing_rows() if r.item != "TAKEOVER.platform"]
    code, full = ea.verdict(rows)
    missing = next(r for r in full if r.item == "TAKEOVER.platform")
    assert code == 1 and not missing.ok and missing.value == "not run"


def test_an_extra_failing_row_fails_the_gate():
    code, _ = ea.verdict(passing_rows() + [ea.Row("E3.x.9", False, "no", "-")])
    assert code == 1


def test_no_rows_at_all_is_a_failing_gate():
    code, full = ea.verdict([])
    assert code == 1 and len(full) == 9 and not any(r.ok for r in full)


def test_the_table_shows_failing_rows_with_their_note():
    text = ea.table([ea.Row("LOOP.crank-level", False, "no p99", "p99 <= 7.5 ms", "why")])
    assert "FAIL | LOOP.crank-level" in text and "note: why" in text


def test_find_locates_a_key_in_a_nested_frame():
    run = importlib_find()
    frame = {"host": {"power": {"state": "on"}}, "legs": {"loop": {"overruns": 3, "loops": 9}}}
    assert run(frame, "overruns") == {"overruns": 3, "loops": 9}
    assert run(frame, "absent") is None


def importlib_find():
    """tools/ea_p1_run.py's find, loaded alone (it imports host.paths only inside its functions)."""
    spec = importlib.util.spec_from_file_location("ea_p1_run", ROOT / "tools" / "ea_p1_run.py")
    mod = importlib.util.module_from_spec(spec)
    sys.modules["ea_p1_run"] = mod
    spec.loader.exec_module(mod)
    return mod.find


@pytest.mark.parametrize("rig", ea.RIGS)
def test_every_rig_has_its_three_runs_and_a_takeover(rig):
    names = ea.required()
    assert {f"E3.{rig}.{k}" for k in range(1, 4)} <= set(names) and f"TAKEOVER.{rig}" in names
