"""The benchmark reports success and cost apart (evals/agentbench/report.py), measures the agent's output tokens (usage.py) and reads a transcript's cost per verb (breakdown.py)."""

from __future__ import annotations

import json
from typing import Any

from evals.agentbench import breakdown, report
from evals.agentbench.usage import measure


def _row(correct=50.0, commit="aaa", calls=4, nbytes=3000, secs=40.0, tokens=2000, task="hold", machine="emu", **extra):
    axes = {"correct": correct, "correct_of": 50, "calls": calls, "bytes": nbytes, "secs": secs, "out_tokens": tokens}
    return {"who": "agent", "task": task, "machine": machine, "commit": commit, "total": 90.0, "axes": axes, **extra}


def test_success_and_cost_are_reported_apart_and_the_cost_counts_only_successes():
    rows = [
        _row(calls=4),
        _row(calls=6),
        _row(calls=5),
        _row(correct=10.0, calls=40),
    ]  # (a failure's calls never enter the cost)
    got = report.summary(rows)[("hold", "emu", "aaa")]
    assert (got["n"], got["k"], got["rate"]) == (4, 3, 0.75)
    ideal = report.IDEAL["hold"]["calls"]
    assert got["calls_x"] == round(5 / ideal, 2) and got["out_tokens"] == 2000


def test_inconclusive_and_other_launchers_are_left_out_and_commits_stay_apart():
    rows = [_row(), _row(inconclusive="loaded"), {**_row(), "who": "oracle"}, _row(commit="bbb"), _row(machine="real")]
    got = report.summary(rows, machine="emu")
    assert (
        got[("hold", "emu", "aaa")]["n"] == 1
        and got[("hold", "emu", "bbb")]["n"] == 1
        and ("hold", "real", "aaa") not in got
    )


def test_a_trial_whose_host_loop_ran_late_does_not_count_unless_asked(tmp_path):
    def row(name, valid):
        (tmp_path / name / "runs").mkdir(parents=True)
        if valid is not None:
            (tmp_path / name / "runs" / "r.json").write_text(
                json.dumps({"meta": {"tracking": {"loop": {"valid": valid}}}})
            )
        return _row(task="tour", path=str(tmp_path / name))

    rows = [row("ok", True), row("late", False), row("unknown", None)]
    got = report.summary(rows)[("tour", "emu", "aaa")]
    assert got["n"] == 2 and got["late"] == 1
    assert report.summary(rows, include_late=True)[("tour", "emu", "aaa")]["n"] == 3
    reads = [
        dict(r, task="hold") for r in rows
    ]  # (a task that reads figures out of the recording keeps its late trials)
    assert report.summary(reads)[("hold", "emu", "aaa")]["n"] == 3


def test_a_cost_difference_is_real_only_above_two_spreads_of_the_a_a_noise():
    a = report.summary([_row(secs=s) for s in (40.0, 44.0, 36.0, 42.0, 38.0)])[("hold", "emu", "aaa")]
    near = report.summary([_row(commit="bbb", secs=s) for s in (41.0, 39.0, 43.0)])[("hold", "emu", "bbb")]
    far = report.summary([_row(commit="bbb", secs=s) for s in (90.0, 95.0, 85.0)])[("hold", "emu", "bbb")]
    assert report.verdict(a, near).startswith("no real difference")
    assert report.verdict(a, far).startswith("worse") and "secs" in report.verdict(a, far)
    assert report.verdict(far, a).startswith("better")


def test_a_success_rate_difference_is_real_only_above_two_spreads_and_too_few_successes_leave_the_cost_spread_unmeasured():
    a = report.summary([_row() for _ in range(20)])[("hold", "emu", "aaa")]
    half = report.summary([_row(commit="bbb", correct=0.0 if i % 2 else 50.0) for i in range(20)])[
        ("hold", "emu", "bbb")
    ]
    assert report.verdict(a, half).startswith("worse: success 20/20 -> 10/20") and report.verdict(half, a).startswith(
        "better: success 10/20 -> 20/20"
    )
    four = report.summary([_row() for _ in range(4)])[("hold", "emu", "aaa")]
    drop = report.summary(
        [_row(commit="bbb"), _row(commit="bbb", correct=0.0), _row(commit="bbb"), _row(commit="bbb")]
    )[("hold", "emu", "bbb")]
    assert not report.verdict(four, drop).startswith(
        ("worse", "better")
    )  # (3/4 against 4/4 is within the noise of four trials)
    thin = report.summary([_row(), _row()])[("hold", "emu", "aaa")]
    assert report.verdict(thin, thin).startswith("unmeasured")


def test_the_trials_per_version_a_success_difference_needs_follow_from_two_spreads():
    assert report.n_for(0.2) == 25 and report.n_for(0.3) == 12 and report.n_for(0.5) == 4


def _lines(*items):
    return "".join(json.dumps(x) + "\n" for x in items)


def _call(i, command, answer, usage_id, tokens, error=False):
    use = {"type": "tool_use", "id": f"t{i}", "name": "Bash", "input": {"command": command}}
    res = {"type": "tool_result", "tool_use_id": f"t{i}", "content": answer, "is_error": error}
    return [
        {
            "timestamp": f"2026-12-14T03:00:{i:02d}.000Z",
            "message": {"id": usage_id, "usage": {"output_tokens": tokens}, "content": [use]},
        },
        {"timestamp": f"2026-12-14T03:00:{i:02d}.500Z", "message": {"content": [res]}},
    ]


def test_output_tokens_are_each_message_counted_once_at_its_largest(tmp_path):
    tr = tmp_path / "t.jsonl"
    tr.write_text(
        _lines(*_call(1, "x", "y", "m1", 10), *_call(2, "x", "y", "m1", 30), *_call(3, "z", "y", "m2", 5))
    )  # (m1 streamed in two lines)
    assert measure(tr)["out_tokens"] == 35
    plain = tmp_path / "p.jsonl"
    plain.write_text(_lines({"message": {"content": []}}))
    assert measure(plain)["out_tokens"] is None


def test_the_breakdown_names_the_verb_that_cost_the_bytes_and_counts_helps_and_repeats(tmp_path):
    tr = tmp_path / "t.jsonl"
    calls = [
        ('sp() { uv run python -m host.cli --hub real "$@"; }; sp routines compile sweep', "a" * 6000, False),
        ('sp() { uv run python -m host.cli --hub real "$@"; }; sp status --help', "b" * 800, False),
        ('sp() { uv run python -m host.cli --hub real "$@"; }; sp status', "c" * 300, True),
        ('sp() { uv run python -m host.cli --hub real "$@"; }; sp status', "c" * 300, False),
    ]
    tr.write_text(_lines(*[x for i, (c, a, e) in enumerate(calls) for x in _call(i, c, a, f"m{i}", 1, e)]))
    got = breakdown.breakdown(tr)
    assert next(iter(got["by_verb"])) == "routines compile" and got["by_verb"]["routines compile"]["bytes"] == 6000
    assert (got["helps"], got["help_bytes"], got["retries"], got["total_bytes"]) == (1, 800, 1, 7400)
    assert got["by_verb"]["status"]["failed"] == 1


def _hub(doc: dict | None) -> Any:
    return _Fake(doc)


class _Fake:
    def __init__(self, doc: dict | None) -> None:
        self.doc = doc

    def cli(self, *args: str) -> dict:
        assert args[:2] == ("runs", "get")
        return {"ok": self.doc is not None, "result": self.doc}


def _relay_doc(case, held=12.0, plate=0.8):
    (ax, ay), (sx, sy) = case.truth["at"], case.truth["start"]
    far = ((ax - sx) ** 2 + (ay - sy) ** 2) ** 0.5
    return {
        "meta": {
            "ended": "done",
            "ball": {"score": {"held_s": held, "ball_mm": {"max": far}}},
            "tracking": {"track_mm": {"max": plate}},
        }
    }


def test_relay_is_graded_in_parts_the_cause_the_held_time_and_the_plate_figure():
    from evals.agentbench import relay, tasks

    case = relay.make_relay(1)
    lean = {**tasks.IDEAL["relay"], "failed": 0}
    said = {"cause": "a script is running", "run": case.truth["name"], "held_s": 12.0, "plate_mm": 0.8}
    assert relay.grade_relay(_hub(_relay_doc(case)), case, said, lean).total == 100.0
    wrong = relay.grade_relay(_hub(_relay_doc(case)), case, {**said, "plate_mm": 1.5, "cause": "unknown"}, lean)
    assert (wrong.earned["plate"], wrong.earned["cause"]) == (
        0.0,
        0.0,
    ) and wrong.total == 35.0  # (the usage points need the outcome done: no cause, none)
    assert relay.grade_relay(_hub(None), case, {}, {"calls": 0}).total == 0.0


def test_a_relay_trial_on_a_hub_whose_loop_stalled_for_seconds_is_inconclusive(tmp_path):
    from evals.agentbench import relay

    from evals.agentbench.hub import Hub

    assert relay.stalled(_hub(None)) == ""  # (not an emulator hub: no log of its own)
    hub = Hub(9999)
    hub.state_dir = tmp_path
    assert relay.stalled(hub) == ""
    (tmp_path / "hub.log").write_text(json.dumps({"event": "loop_stall", "fields": {"ms": 1106.0}}) + "\n")
    assert relay.stalled(hub) == ""  # (a second's stall is the usual load, not a cut trial)
    (tmp_path / "hub.log").write_text(json.dumps({"event": "loop_stall", "fields": {"ms": 31090.6}}) + "\n")
    assert "31 s" in relay.stalled(hub)


def _seeded(seed, at, commit="aaa", correct=50.0, calls=4, tokens=2000, secs=40.0, **extra):
    return {
        **_row(correct=correct, calls=calls, tokens=tokens, secs=secs, commit=commit),
        "seed": seed,
        "at": at,
        **extra,
    }


def test_paired_compares_each_seed_with_itself_and_pairs_a_version_with_its_own_second_run():
    from evals.agentbench import paired

    rows = [_seeded(s, s, calls=4 + s) for s in (1, 2, 3)] + [
        _seeded(s, 10 + s, calls=5 + s) for s in (1, 2, 3)
    ]  # (second runs: one call more on every seed)
    aa = paired.paired(rows, "hold", "emu", "aaa", "aaa")
    assert (
        aa["seeds"] == [1, 2, 3]
        and aa["calls_x"]["k"] == 3
        and aa["calls_x"]["median_diff"] > 0
        and aa["calls_x"]["mdd"] == 0.0
    )
    assert aa["calls_x"]["unpaired_mdd"] > 0  # (the seeds differ among themselves, a pairing takes that out)
    b = [_seeded(s, 20 + s, commit="bbb", calls=4 + s, correct=0.0 if s == 2 else 50.0) for s in (1, 2, 3)]
    ab = paired.paired(rows + b, "hold", "emu", "aaa", "bbb")
    assert ab["seeds"] == [1, 2, 3] and ab["only_a"] == 1 and ab["only_b"] == 0 and ab["calls_x"]["k"] == 2


def test_a_run_that_stopped_the_script_is_told_from_one_that_waited(tmp_path):
    from evals.agentbench import paired

    def transcript(name, command):
        tr = tmp_path / name
        tr.write_text(_lines(*_call(1, command, "ok", "m1", 5)))
        return str(tr)

    assert paired.stopped_script({"transcript": transcript("a.jsonl", "sp stop-script")}) is True
    assert paired.stopped_script({"transcript": transcript("b.jsonl", "sp wait idle")}) is False
    assert paired.stopped_script({}) is False


def test_a_busy_trial_whose_sweep_ended_before_the_agent_started_is_inconclusive(tmp_path):
    from evals.agentbench import recover_task
    from evals.agentbench.hub import Hub

    hub = Hub(9998)
    case = recover_task.make_recover(1)
    case.truth["fault"] = "busy"
    recover_task.began_file(hub).write_text("1000.0")
    try:
        assert (
            recover_task.swept_away(hub, case, {"began": 1000.0 + recover_task.SWEEP_SECS - 40}) == ""
        )  # (still playing when the agent began)
        assert "ended before" in recover_task.swept_away(hub, case, {"began": 1000.0 + recover_task.SWEEP_SECS + 60})
        assert recover_task.swept_away(hub, case, {}) == ""  # (a transcript with no start time: nothing to judge)
        case.truth["fault"] = "stopped"
        assert recover_task.swept_away(hub, case, {"began": 1e9}) == ""
    finally:
        recover_task.began_file(hub).unlink(missing_ok=True)
    argv = hub.argv(
        "run", "--routine", "x", who=recover_task.OTHER_CLIENT
    )  # (the busy script is another client's; the agent's own commands carry no --who)
    assert argv[argv.index("--who") + 1] == "operator-b" and "--who" not in hub.argv("status")


def test_the_summary_counts_the_inconclusive_trials_it_leaves_out():
    rows = [_row(), _row(), {**_row(), "inconclusive": "the busy sweep ended before the agent's first call"}]
    got = report.summary(rows)[("hold", "emu", "aaa")]
    assert (got["n"], got["inconclusive"]) == (2, 1)


def test_a_transcript_gives_the_time_the_agent_started(tmp_path):
    path = tmp_path / "t.jsonl"
    path.write_text(
        json.dumps({"timestamp": "2026-12-15T10:00:30Z"})
        + "\n"
        + json.dumps({"timestamp": "2026-12-15T10:00:10Z"})
        + "\n"
    )
    assert measure(path)["began"] == 1797328810.0


def test_the_ball_distance_is_read_under_either_name():
    from evals.agentbench.score import ball_worst_mm

    assert ball_worst_mm({"ball_mm": {"max": 52.6}}) == 52.6  # (#1155: the ball's distance is ball_mm)
    assert ball_worst_mm({"track_mm": {"max": 41.0}}) == 41.0  # (an older bundle called it track_mm)
    assert ball_worst_mm({"ball_mm": {"max": 3.0}, "track_mm": {"max": 9.0}}) == 3.0
    assert ball_worst_mm({}) is None
