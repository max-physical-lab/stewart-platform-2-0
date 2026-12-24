# Rules for every cloud session that reads this branch

**Before anything else, claim your task**: the same task may have been started more than once. ID = the brief's name without `.md`, plus `-LENS` if you have one (for example `flow`, `read-push-filter`):
```
ID=…; git push -q origin "$(git commit-tree "$(git mktree </dev/null)" -m "$ID $(hostname) $(date -u +%FT%TZ)"):refs/heads/cloud/claim-$ID" && echo MINE
```
No `MINE`: another session has it. Say so in one line and end at once; do nothing else.

You work alone in a cloud machine (4 CPUs, 15 GB, about 30 GB disk) for the coordinator of `max-physical-lab/stewart-platform-2-0`. Nobody answers questions: decide, and say what you decided.

- Read the repo's `CLAUDE.md` first; its rules bind you. Here there is no `jobdesk`: `export SP2_NO_JOBDESK='cloud session: no jobdesk'` and run tests with `sh tools/test-one.sh <file>`, the gate with `npm run lint`, the setup with `npm run bootstrap`. Python only through `uv run`.
- Long commands: in the background with a log, then wait in the foreground in steps of at most 9 minutes. Never end your turn while work is running.
- Never push to `main`, never open a pull request, never start a GitHub Actions run, never poll GitHub. Push only the branches your brief names. Never force-push a branch you did not make.
- Find the root cause before editing. Look for what the repo or an established tool already does before writing new code. The smallest change that fixes the cause. A loosened check or tolerance is not a fix. Test first: red on the old code, green on the new.
- No half-built code, no placeholder, no TODO, no stub, no dead code. Inline comments only where the reason is not obvious; no change history in comments.
- Before you hand back, read your whole diff line by line as a hostile reviewer, run the thing the way it is really used, fix what you find, read again.
- Commit messages: what and why, in plain words; `Fixes #N` where it closes an issue; a line `Test-changed: <why> (Refs #N)` when an existing assertion changes; the trailer `Co-Authored-By: Claude Opus 5.6 <noreply@anthropic.com>`.
- The repo is public: no secrets, addresses, personal data or machine recordings in anything you push.
- A problem you find outside your task: one GitHub issue per root cause (root cause as the title; what, why, evidence, fix, repo paths product file first; label `severity:high|mid|low`). Do not fix it in your branch.
- The report is a file `REPORT.md`, pushed on the branch your brief names, on top of the commit you worked on: result in the first line; numbers in a table; what you decided and why; what differs from the brief; what is not verified.
- **One machine per session, and use all of it.** Only about 20 cloud machines may run at once for the whole account, so never ask for another one. Your 4 cores are yours alone: run every test, mutant and sweep here, about four processes at a time. If you have the Agent tool, give pure runs (a list of commands, wait, report the numbers) to Haiku subagents on this same machine while you read and write, and independent reading to Opus subagents. End the session as soon as the report is pushed: a session that waits holds a machine.
