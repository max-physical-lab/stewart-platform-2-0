# flow: the gate's work is cut by measured time and pulled by machines; on 8 machines the full train is predicted at 742 s, not under five minutes

`cloud/flow` 680702c21, three commits on `origin/main` 78ab059f6. The tool works end to end on this machine. Two things keep a full run above five minutes, and neither is the split: 19,100 s of tests (605 s on 8 machines if nothing were ever idle), and one 629 s fixture in one file. A small branch is quick: `cloud/flow` itself went from `ask` to its last verdict in **78 s** on one warm machine (21 files and lint; 85 s predicted).

One file is red on `cloud/flow`: `tests/test_lane_place.py`. It fails the same way on plain `origin/main` (3 of 3 runs here). That is #1957, already open: the background `felix-gc.sh` of one send writes into the next send's call log. In this machine it is not "once under load" but every time.

## What there is now

| Who | Command |
|---|---|
| Mac: ask | `uv run python -m source.cloudgreen ask [--machines 8]` pushes the branch and the plan |
| Mac: look | `uv run python -m source.cloudgreen status` (exit 0 green, 1 red, 3 not finished) |
| Mac: ship | `sh tools/ship.sh` takes tests and lint that are green in the cloud |
| Machine | `sh tools/cloud-runner.sh start serve`, then `wait` until `ENDED`, then `report` |
| Machine, once | `start shard BRANCH I/K`, `start shard BRANCH lint`, `start cmd BRANCH NAME CMD` |

## Numbers

The plan for `train-1224` plus these commits (767 files), from the seconds of the brief and, for 13 of the longest files, per-test seconds measured here:

| Machines | Parts | Shares | If never idle | Predicted, longest machine |
|---|---|---|---|---|
| 6 | 783 | 34 | 804 s | 824 s |
| 8 | 792 | 41 | 605 s | 742 s |
| 12 | 801 | 52 | 404 s | 742 s |

742 s is `tests/test_ident_servo.py`.

Predicted against measured, one machine, branch `cloud/flow-proof`. The second ask came while the first ran, on the same warm machine:

| Ask | Share | Predicted, s of one core | Measured | Ratio |
|---|---|---|---|---|
| 1 | 1 of 41 | 1205 | 1149 | 0.95 |
| 1 | 2 of 41 | 1129 | 1108 | 0.98 |
| 1 | 3 of 41 | 1059 | 933 | 0.88 |
| 1 | 4 of 41 | 993 | 738 | 0.74 |
| 2 | 1 of 38 | 1006 | 967 | 0.96 |
| 2 | 2 of 38 | 943 | 778 | 0.83 |

| What | Measured |
|---|---|
| First ask: four shares, wall time | 1001 s (4386 core-s predicted, 1097 s of four cores) |
| Second ask: first share, wall time | 267 s |
| A new `ask` ends the old run | within 18 s, up to 60 s by design |
| Checkout and bootstrap, warm | 7 to 8 s; 88 s when main's products had changed; 280 s cold |
| Cores busy, memory peak | 91 to 96 %; 2.6 GB of 15 for tests, 4.9 GB with lint beside another run |
| Lint on `train-1224`, before | 207 s cold |
| Lint on `train-1224`, now | 104 s cold, 75 s warm, 236 s beside four tests |
| The same files on two commits, by shard (`train-1224`, `train-1225`) | 0.65 to 1.43 times the first run |

Dividing a file cost nothing measurable: `test_fault_matrix_emu` 1443 s whole and 1406 s in five parts, `test_calrecord_emu` 180 s and 188 s in two. The peak of the first fell from 2.6 to 1.2 GB. My own test runs shared the machine during the per-test measurement, so those seconds are somewhat high.

**For the session on slow tests:** two files cannot be divided. `test_ident_servo.py` spends 629 s in the module fixture `fits`, and `test_ident_validate.py` 414 s before its first test, at import. Until the first is split, more than 8 machines gain nothing on a full run.

## What I decided

- **Machines pull; there is no `serve I K`, only `serve`.** Measured seconds are off by a third either way, so a fixed split ends with its unluckiest machine. Shares get smaller towards the end, and an overdue share is taken over by another machine.
- **`ask` computes the plan once** and writes it to `cloud/gate`; machines read it. "Everybody computes the same plan" would break on anything local to a machine. The one-shot `shard` still computes its own.
- **The claim and the verdict of a share are one branch**, `cloud/green-<branch>-<commit>-<ask>-<i>of<k>`. The server lets one machine create it. That is two pushes a share, about 80 for a full run.
- **A divided file is green only as a whole.** Every run records a digest of all the tests it saw in the file. The file counts when the digests agree and the tests that passed on that commit make up exactly that set, after the last red run.
- **Memory:** each part's peak is recorded, and parts start only while their last peaks fit in 85 % of the machine. If the kernel killed any process while a part ran, that part is red.
- **Seconds** live in `seconds.json` on `cloud/gate`; every `ask` folds in the verdicts. Verdicts of branches that no longer exist are then deleted.
- **Lint** counts for ship while the branch's commits have the same messages and patches. The 207 s were the type check (82 s) and the rule tests (98 s) one after the other; `SP2_LINT_AT_ONCE=1`, set only on cloud machines, runs them side by side. That was enough, so the gate is not divided.
- **pytest's own tools:** `--junitxml` has neither node ids nor fixture times; pytest-split and pytest-shard cannot say that a file ran whole. `tests/part.py` (116 lines) does both.

## Different from the brief, or left out

- `serve` takes no I and K, as above.
- The `pool` mode for free commands stays on `cloud/runner`.
- Node tests still run on the Mac in every ship (43 s here for 172 files). A verdict could not say which change reaches them.
- `CLAUDE.md` rule 8 still says ship always runs `jobdesk lint`. It is not my file; it needs half a sentence.
- I pushed two branches the brief does not name, because the proof needs them: `cloud/gate` and `cloud/flow-proof`. Verdicts of the old format are not counted, and `left` says so.

## Checked

18 deliberate breaks of the code each turn a test red. Two survived at first and got a test. Lint is green on 680702c21, judged by the tool itself. Of the 21 files reached in the last ask, 20 are green.

## Not verified

- More than one real machine at a time. Two machines are tested against a temporary origin only.
- `ask`, `status` and `ship.sh` on a Mac.
- What GitHub says to about 80 pushes in ten minutes.
- `test_real_modes_emu` and `test_fault_matrix_emu` were red once here while I overloaded the machine, and green when run again in parts. I did not keep the output.

## Next

Start 8 machines with `git show origin/cloud/flow:tools/cloud-runner.sh > /tmp/cr.sh && sh /tmp/cr.sh start serve`. `cloud/flow-proof` 763a6fc98 is still asked for: 35 of its 38 shares are open, 563 s predicted on 8 machines. Read the result with `status cloud/flow-proof`.
