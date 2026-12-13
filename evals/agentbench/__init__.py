"""Agent benchmark for the machine's CLI: a cold agent (an LLM that has never seen this repo) is given a goal and the CLI; the verdict is read from the hub, not from what the agent says.

Why it is built this way (2026-12-13, user: design a better benchmark, do not push a saturated one from 90 to 100; the 7-task round set had scored 4/4 on its easy half for 7 rounds):
  * what was looked at first: Inspect AI (UK AISI; task/solver/scorer, seeds, eval logs; its solvers drive the model through the API or run Claude Code in a sandbox
    container, ours are subagents on the user's own session and the hub is a host process, so its solver side does not fit and its log format would only be written to, never
    read), tau-bench (state-based grading: the final database against an annotated goal, and pass^k = C(c,k)/C(n,k) over n trials; adopted as the method), and the 2026
    agentic-benchmark practice papers (outcome verifiers calibrated both ways by an oracle and a null agent, a task set held in the band the agent still fails half of).
  * adopted: state-based verdicts (`grade` reads the hub: pose, power, recordings), pass^k, oracle (must score 100) and null (must score 0) calibration, seeded variants.
  * written here (the measured gap): the task generators and the hub's ground-truth verifiers, nothing else; the agents are subagents the session starts, their prompts are `prepare`'s output.
Score: 0-100 per task from components (goal reached, claims that match the hub, safety, efficiency); every point lost carries a category (`tool`: the CLI's help or output
lacked or misled; `agent`: the agent erred with what the tool gave) and the evidence, so the score is a map of what to fix.
"""
