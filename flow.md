# Tests and lint: from a push to a verdict in under five minutes, on many cloud machines

Branch: `cloud/flow`, cut from `origin/main`. Report: `review/flow`. Rules: `common.md`.

## Goal
A merge should only move `main` to a tree that is already judged. The judging happens before the queue, on many small machines at once (each a Claude cloud session: 4 CPUs, 15 GB; the account may have only about 20 of them at work at once, writers and reviewers included, so the gate gets 8, at most 12). Today `source/cloudgreen.py` splits the files a branch reaches by count, one shard a machine, and `tools/ship.sh` skips what is green. Two things keep that slow:

1. **The split is by file count, and a file is never divided.** Measured on `train-1224` (765 files, six machines): 18,400 s of one core in all; one file takes 1177 s (`tests/test_fault_matrix_emu.py`), 67 files over 60 s hold 65 % of the time. `seconds.json` and `slowest.txt` on this branch hold the seconds of every file. The slowest file is the floor of any split.
2. **The lint verdict only comes from the user's Macs** (3.9 GB asked, it queues there). In a cloud machine `npm run lint` took 296 s cold.

## Wanted
- **A plan by measured time.** Work goes to K machines so that the longest one is as short as it can be. Files over about 60 s are divided by test. Every machine computes the same plan from the same inputs without talking to the others. The seconds come from the verdicts themselves (extend what a verdict records as far as needed: per test, not only per file), from one place that updates itself; a new or unknown test has a sane default; no hand-kept table in the source tree. Files whose tests share one expensive module or session fixture must not get slower in total than they gain: measure it.
- **A verdict of a divided file counts only when every test of the file ran green on the same commit**, nothing skipped; `left` says so. Two machines with different plans can never make a file look green that did not run whole.
- **Memory is respected**: four at a time in 15 GB. Record the peak of each unit if that is what it takes; a machine that runs out of memory must give a red or no verdict, never a green one.
- **Lint as a verdict**: `cloudgreen` runs the gate in the cloud and publishes the result, and `tools/ship.sh` takes it instead of `jobdesk lint` when the branch's own commits are the ones judged. The merge queue's required check judges the rebased tree again, so main moving on does not void it; a change of the branch does. Divide the gate over machines or make it faster if one machine takes over three minutes; find out what the 296 s are.
- **One script a machine runs**, in the repo (today it lives on the branch `cloud/runner`, a copy is `run.sh` here): start in the background, wait in steps under ten minutes, report. The machine is driven by a small model that must not have to think: one line to start, one to wait, one to report. It measures itself: seconds from start to checkout, to ready, to the last test, to the push; the peak of memory; how busy the four CPUs were.
- **Machines that stay.** Starting a machine and its setup cost minutes (measured: 4 to 8 before the first test), and the number of machines is the limit, not the number of starts. So the script has a mode `serve I K`: the machine looks once a minute (not more often: GitHub must not see polling) at ONE ref, `refs/heads/cloud/gate`, whose file names the branches to judge with their commits; it takes its share of the newest one it has not judged, updates its warm checkout (`uv sync`, products, Rust build, all incremental), runs, pushes its verdict, and looks again. A newer commit of the branch it is on ends the old run. It ends by itself after a stated idle time. The Mac asks with one command that pushes the branch and the ref. Lint is one more share of the same plan. One-shot runs (`shard`, `cmd`) stay possible.
- **One command on the Mac** that says for a branch: what is judged, what is red (with the last lines), what is missing, and the wall time from the push to the last verdict.
- Update `docs/workflow.md` where it describes shipping. `tests/test_cloudgreen.py` and `tests/test_ship.py` hold the tests.

## Limits
- Files that are yours: `source/cloudgreen.py`, `source/affected.py` (only if needed), `tools/ship.sh`, `tools/lint.sh`, `tools/test-one.sh`, the runner script, their tests and docs. Another session owns `tools/bootstrap.sh`, `tools/products-*.sh`, `tools/ci_products.py`, `source/assetsfresh.py`; a third one makes the slowest test files themselves faster (`tests/`). Do not touch those.
- No GitHub Actions, no new function in `jobdesk`, no server, no speculative queue. git branches carry the verdicts, as now.
- Prefer what pytest and its plugins offer (`--junitxml`, node ids, `pytest-split`, `pytest-shard`) if they fit; say what you looked at.
- Commit in steps that each stand alone, so that a first part can ship while you work on the next. Push `cloud/flow` after each finished step, lint green.

## Proof
On `origin/main` you have nothing to test against, so prove it on a real branch: check out `origin/train-1224` plus your commits in a scratch branch, compute the plan for K = 6, 8, 12 and print the predicted seconds of the longest machine for each; run two of the K = 8 machines' shares, the second on the warm machine for real, one after the other, and compare the predicted with the measured time. The coordinator then starts all K machines.
