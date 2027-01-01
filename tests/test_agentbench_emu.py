"""The cold-operator bench (evals/agentbench): that it sets its machine up, and judges by what the hub shows. Its cases themselves are proven by a round of it."""

from __future__ import annotations

import json
import sys

import pytest

from evals.agentbench import __main__ as bench
from evals.agentbench.cases import CASES, SCRIPT, SECS
from evals.agentbench.hub import Hub, HubAt, free_port
from evals.agentbench.operate import read
from host.base.ballscore import ball_score
from tests.rtstub import sp2_daemon_binary


def test_a_motion_of_somebody_else_and_a_planted_doubt_are_seen_and_so_is_their_end():
    """On one emulated hub: the other's script through a second hand on it (`HubAt`, as `--hub` works), then the emulator's own fault."""
    sp2_daemon_binary()  # (the hub subprocess runs the daemon: ask for it here, not only when another test has built it)
    with Hub(free_port()) as own:
        at = HubAt(own.url)
        for name, hub in (("stop", at), ("doubted", own)):
            case = CASES[name]
            goal = case.setup(hub)
            assert case.missing(hub, goal), f"{name}: reached with nobody at work"
            case.solve(hub, goal)
            assert case.missing(hub, goal) == "", name
        at.close()
        assert own.state()["power"] == "on", "a hub that is up outlives the bench's hand on it"


def state(**other: object) -> dict:
    return {"state": {"power": "on", "pose": [5.0, 0.0, 32.5, 1.0, 0.0, 0.0], "busy": False} | other}


def record(ended: str, far: float) -> dict:
    """A balance trial as `runs get` gives it: a second at `far` mm from the trial's goal, then by it."""
    off = [(t / 60, far if t < 60 else 5.0, 0.0) for t in range(SECS * 60)]
    return {"result": {"meta": {"ended": ended, "ball": {"score": ball_score(off, SECS, 20.0)}}}}


@pytest.mark.parametrize(
    ("name", "shown", "short"),
    [
        ("off", state(), ""),
        ("off", state(power="off"), "power off"),
        ("off", state(held="turn_doubt: leg 3"), "turn_doubt"),
        ("off", state(pose=[5.0, 1.5, 32.5, 1.0, 0.0, 0.0]), "the plate stands at"),
        ("balance", record("done", 55.0), ""),
        ("balance", record("stopped", 55.0), "no finished run"),
        ("balance", record("done", 21.0), "another start or goal"),
        ("stop", state() | {"result": {"runs": [{"name": f"{SCRIPT}-1", "at": 1, "ended": "done"}]}}, "to its end"),
    ],
)
def test_a_goal_is_judged_by_what_the_hub_shows(monkeypatch, name, shown, short):
    monkeypatch.setattr(HubAt, "cli", lambda *_a, **_k: {"ok": True} | shown)
    goal = {"pose": [5.0, 0.0, 32.5, 1.0, 0.0, 0.0], "start": [35, 0], "at": [-20, 0], "name": "x"}
    said = CASES[name].missing(HubAt("none"), goal)
    assert short in said and bool(short) == bool(said)


def test_a_hub_that_is_up_refuses_the_planted_cases(monkeypatch, capsys):
    monkeypatch.setattr(sys, "argv", ["agentbench", "off", "doubted", "supply", "--hub", "emu:1"])
    with pytest.raises(SystemExit):
        bench.asked()
    assert "doubted, supply: only on an emulated machine started here" in capsys.readouterr().err


def test_the_operators_stream_is_read_to_his_steps_and_account():
    fine, refused = '{"ok": true, "move": {"ok": false}}', '{"ok": false, "error": "off"}'

    def said(kind: str, **block: object) -> str:
        return json.dumps({"type": kind, "message": {"content": [{"type": "text", "text": "."}, block]}})

    did = read(
        [
            said("assistant", type="tool_use", id="a", input={"command": "c readiness"}),
            said("user", type="tool_result", tool_use_id="a", content=[{"type": "text", "text": fine}]),
            said("assistant", type="tool_use", id="b", input={"command": "c move"}),
            said("user", type="tool_result", tool_use_id="b", content=refused),
            json.dumps({"type": "result", "result": "It was off.", "usage": {"output_tokens": 70}}),
            '{"type": "resu',
        ]
    )
    assert did["steps"] == [["c readiness", fine], ["c move", refused]]
    assert (did["account"], did["failed"], did["tokens"]) == ("It was off.", 1, 70)
