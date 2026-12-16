"""Every verb a cold agent can run is measured by a task, exempt for a stated reason, or a named gap: a new verb row cannot slip past the benchmark."""

from __future__ import annotations

from evals.agentbench import coverage
from evals.agentbench.registry import TASKS


def test_every_agent_verb_is_placed_exactly_once():
    tables = (coverage.COVERED, coverage.EXEMPT, coverage.GAP)
    placed = [v for t in tables for v in t]
    assert len(placed) == len(set(placed)), (
        f"a verb is in two tables: {sorted(v for v in placed if placed.count(v) > 1)}"
    )
    missing = coverage.agent_verbs() - set(placed)
    assert not missing, (
        f"new verb(s) with no task, exemption or planned task (evals/agentbench/coverage.py): {sorted(missing)}"
    )


def test_no_table_names_a_verb_that_is_gone_or_not_for_agents():
    stale = (set(coverage.COVERED) | set(coverage.EXEMPT) | set(coverage.GAP)) - coverage.agent_verbs()
    assert not stale, f"not agent-facing verbs of the table any more: {sorted(stale)}"


def test_covered_verbs_name_a_registered_task_and_exemptions_a_reason():
    assert set(coverage.COVERED.values()) <= set(TASKS), sorted(set(coverage.COVERED.values()) - set(TASKS))
    assert all(len(why) > 10 for why in coverage.EXEMPT.values())
