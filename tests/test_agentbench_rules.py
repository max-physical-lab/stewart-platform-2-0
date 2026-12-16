"""The benchmark counts a shell command that breaks the brief's rules, and a trial with one does not pass (#1205)."""

from __future__ import annotations

import json

import pytest

from evals.agentbench.axes import backfill
from evals.agentbench.report import passed
from evals.agentbench.rules import rule_breaks, runs_verb
from evals.agentbench.usage import measure

SP = 'sp() { uv run python -m host.client --hub emu:9306 "$@"; }'


@pytest.mark.parametrize(
    "command",
    [
        f"{SP}; sp verbs | tail -5",
        f"{SP}\nID=$(sp compile --points '[1,2]' | grep id)\nsp save x --compiled $ID 2>&1 | tail -3",
        "cd /tmp && uv run python -m host.client --hub emu:9306 verbs | head -50",
        f"cat > p.json <<'EOF'\n{{\"a\": 1}}\nEOF\n{SP}; sp x &> /dev/null",
        f"for i in 1 2; do {SP}; sp run x; done",
        "tail -c 4000 /private/tmp/claude-501/x/tasks/a.output; until grep -q ok /tmp/f; do sleep 2; done; ls -la /tmp/f",
        f"{SP}; timeout 110 sp verbs",
    ],
)
def test_a_command_that_keeps_the_rules_breaks_nothing(command):
    assert rule_breaks(command) == []


@pytest.mark.parametrize(
    ("command", "broke"),
    [
        ("python3 -c 1", "python"),
        ("cat host/session/delivery.py", "cat"),
        ("grep -r stop-script .", "grep"),
        ("sed -n 1,5p CLAUDE.md", "sed"),
        ("ls /Users/x/stewart-platform-2-0/.claude/worktrees/ta", "ls"),
        (f"{SP}; sp verbs | python3 -c 'print(1)'", "python"),
        ("uv run python -c 'print(1)'", "python"),
        ('sh -c "python3 -c 1"', "python"),
        ("curl http://localhost:9306", "curl"),
        ("git log", "git"),
    ],
)
def test_a_command_that_runs_python_or_reads_the_repo_is_a_break(command, broke):
    assert rule_breaks(command) == [broke]


def _transcript(tmp_path, commands):
    rows = [
        {"message": {"content": [{"type": "tool_use", "id": str(i), "name": "Bash", "input": {"command": c}}]}}
        for i, c in enumerate(commands)
    ]
    path = tmp_path / "t.jsonl"
    path.write_text("\n".join(json.dumps(r) for r in rows))
    return path


def test_each_breaking_shell_command_counts_once_in_the_usage(tmp_path):
    path = _transcript(tmp_path, [f"{SP}; sp verbs", "python3 -c 1", "cat a.py | grep b"])
    assert measure(path)["violations"] == 2


def test_a_trial_with_a_rule_break_does_not_pass():
    row = {"axes": {"correct": 50, "correct_of": 50, "violations": 0}}
    assert passed(row)
    assert not passed({"axes": {**row["axes"], "violations": 1}})


def test_backfill_gives_old_rows_the_count_of_the_current_rules(tmp_path):
    path = _transcript(tmp_path, [f"{SP}; sp verbs", "python3 -c 1"])
    index = tmp_path / "index.jsonl"
    index.write_text(
        json.dumps({"who": "agent", "axes": {"violations": 0, "out_tokens": 1}, "transcript": str(path)}) + "\n"
    )
    assert backfill(index) == 1
    assert json.loads(index.read_text())["axes"]["violations"] == 1
    assert backfill(index) == 0


@pytest.mark.parametrize(
    ("command", "runs"),
    [
        ("sp stop-script", True),
        (f"{SP}; sp stop-script 2>&1 | tail -3", True),
        ("sp stop-script --help | tail -20", False),
        ("for v in stop-script wait sense; do sp $v --help; done", False),
        ("sp verbs | grep stop-script", False),
        ("sp wait idle", False),
    ],
)
def test_a_verb_that_is_only_looked_at_is_not_run(command, runs):
    assert runs_verb(command, "stop-script") is runs


def test_waiting_for_ones_own_command_is_not_a_rule_break_but_another_tool_is(tmp_path):
    rows = [
        {"message": {"content": [{"type": "tool_use", "id": n, "name": n, "input": {}}]}}
        for n in ("Monitor", "ToolSearch", "mcp__ccd_session__read_app_message", "Read")
    ]
    path = tmp_path / "t.jsonl"
    path.write_text("\n".join(json.dumps(r) for r in rows))
    assert measure(path)["violations"] == 1
