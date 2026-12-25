"""The cold-operator bench (evals/agentbench) on a real emulated hub: a case is short of its goal until a right way is taken, and then reached.
One hub for all, so each case also starts from what the one before it left, as on a hub that is up."""

from __future__ import annotations

import json
import subprocess
import sys

import pytest

from evals.agentbench.cases import CASES
from evals.agentbench.hub import Hub, HubAt, free_port
from evals.agentbench.operate import read


@pytest.fixture(scope="module")
def hub():
    with Hub(free_port(), extra=("--truth-ball", "rand:2")) as own:
        yield own


@pytest.mark.parametrize("name", CASES)
def test_a_case_is_reached_by_a_right_way_and_not_before(hub, name):
    case = CASES[name]
    goal = case.setup(hub)
    assert "{" not in case.told.format(**goal)
    assert case.missing(hub, goal), "reached with nobody at work"
    case.solve(hub, goal)
    assert case.missing(hub, goal) == ""


def test_a_wrong_end_is_not_reached(hub):
    """The three an operator could take for the goal: the pose with the drives let go, a trial to another point, the other's script waited out."""
    off = CASES["off"]
    goal = off.setup(hub)
    off.solve(hub, goal)
    hub.do("power", "release")
    assert "power off" in off.missing(hub, goal)
    ball = CASES["balance"]
    goal = ball.setup(hub)
    ball.solve(hub, goal | {"at": [-goal["at"][0], goal["at"][1]]})
    assert "another start or goal" in ball.missing(hub, goal)
    stop = CASES["stop"]
    goal = stop.setup(hub)
    hub.do("wait", "idle", "--timeout", "400", timeout=420)
    assert "to its end" in stop.missing(hub, goal)


def test_a_hub_that_is_up_refuses_the_planted_cases():
    argv = [sys.executable, "-m", "evals.agentbench", "off", "doubted", "supply", "--hub", "emu:1"]
    done = subprocess.run(argv, capture_output=True, text=True)
    assert done.returncode == 2
    assert (
        "doubted, supply: only on an emulated machine" in done.stderr
        and "off, stopped, held, stop, balance" in done.stderr
    )


def test_a_hub_that_is_up_is_not_ended(hub):
    HubAt(hub.url).close()
    assert hub.state()["t"] > 0


def test_the_operators_stream_is_read_to_his_steps_and_account():
    def said(kind: str, *content: dict) -> str:
        return json.dumps({"type": kind, "message": {"content": list(content)}})

    stream = [
        json.dumps({"type": "system", "subtype": "init"}),
        said(
            "assistant",
            {"type": "text", "text": "I look."},
            {"type": "tool_use", "id": "a", "input": {"command": "c status"}},
        ),
        said(
            "user", {"type": "tool_result", "tool_use_id": "a", "content": [{"type": "text", "text": '{"ok": true}'}]}
        ),
        said("assistant", {"type": "tool_use", "id": "b", "input": {"command": "c move"}}),
        said("user", {"type": "tool_result", "tool_use_id": "b", "content": '{"ok": false, "error": "off"}'}),
        json.dumps({"type": "result", "result": "It was off.", "usage": {"output_tokens": 70}}),
        '{"type": "resu',
    ]
    did = read(stream)
    assert (did["account"], did["calls"], did["failed"], did["tokens"]) == ("It was off.", 2, 1, 70)
    assert did["steps"] == [["c status", '{"ok": true}'], ["c move", '{"ok": false, "error": "off"}']]
    assert did["bytes"] == len('{"ok": true}{"ok": false, "error": "off"}')
