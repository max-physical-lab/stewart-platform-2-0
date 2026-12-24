# Batch 1226: open issues that no waiting branch fixes

Read `common.md` first. You are one of three writers; your LENS is `camera`, `start` or `tools`. Base: `origin/train-1225`.
Your branch: `cloud/batch-1226-LENS`. Your report: `review/batch-1226-LENS`. Read each issue in full with `gh issue view N` (or the REST API) before you touch code.

| LENS | issues |
|---|---|
| `camera` | #1939 a ball that moved half its diameter during one search is taken for another one; #1938 BallGate blind while pictures come more than 50 ms apart; #1903 a balance whose targets pause over 1 s loses its certified cone for good; #1935 the routine timing test that is red to the bit |
| `start` | #1924 a drive with one read is given speed zero, so an unmeasured platform counts as at rest; #1941 and #1944 refusals without a code pin the idle park for good; #1945 the end of a bench hold does not cancel the start being certified under it; #1864 `host.moved` keeps only the outcome; #1891 a Hold during a recovery is logged as lost camera evidence |
| `tools` | #1925 source.affected has no edge from the emulator tests to the Rust and G474 code; #1946 `script pause` waits for the run to end; #1890 the bench release cuts the idle park of the job's own keeper (this repo's half only: say what the jobdesk repo would need); #1943 the page keeps the last session's power across a reconnect; #1853 the locked matplotlib selects a flagged Pillow; #1909 test_timeout_order |

For each issue:
1. Reproduce it on the base with a test that is red. If it does not reproduce because the train already fixed it, say which commit did and go on; do not write a fix for it.
2. Fix the cause in the one place that owns it. No second path, no new setting unless the issue cannot be solved without it, no TODO.
3. One commit per issue: what was wrong, why, what holds it now, and a line `Fixes #N`. A changed assertion needs a `Test-changed:` line.
4. If two issues of your list have one cause, one commit fixes both.
Files of the balance control law, the way planner, the ball filter and the ball ladder (`control/`, `engine/limits.rs`, `evals/balltests*`) are being joined by someone else right now: stay out of them, and if an issue needs them, write in the report what has to change there instead.
`start` and the cone part of `camera` decide when the machine may move or keeps power: add to the report the list of planted faults a reviewer should try, and for each the test that catches it.

You may use subagents (Opus) for separate issues, each in its own git worktree, and Haiku subagents to run tests. Put long test runs on your own four cores. When all are done: `npm run lint`, the tests your diff reaches (`uv run python -m source.cloudgreen run cloud/batch-1226-LENS --shard 1/1`), read the whole diff once more as a hostile reviewer, then the report (at most 60 lines).
