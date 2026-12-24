DONE

# Shard 2/6 of `train-1224`

**Two files were red at the tested commit. Neither is red any more at the train's present head `5f9712374`, so nothing in this shard blocks the merge.**
`cloud/train-fix-2` (`d641c158b`, one commit on top of `5f9712374`) is optional: it makes the one test that is now skipped for root run there. No product code changed.

Tested commit: `1ef8e74932ea5283dd452844077e9facc2dfb796`, 97 commits on top of `origin/main` at `f5337802e`.
Verdict: `cloud/green-train-1224-2of6` (`875593bab`). It is the verdict on `1ef8e7493`, so it still lists both files as red.
Machine: a cloud container, Linux x86_64, 4 CPUs, 15 GiB, root, after `npm run bootstrap` (exit code 0). The shard took 27 min, 4 files at a time.

## Counts at `1ef8e7493`

| | |
|---|---|
| Files the train reaches (timing files left out by the tool) | 765 |
| Files in this shard | 128 |
| Not red | 126 |
| Red twice | 2: `tests/test_pose_sot.py`, `tests/test_move_job_emu.py` |
| Red once, green on the rerun | 0 |
| Tests that ran | 1895, of which 2 failed |
| Tests skipped | 2, both in `tests/test_assets_pull_lock.py` ("root opens a mode-000 file") |

## Red 1: `tests/test_pose_sot.py` (one part from `main`, one from the train)

`test_no_named_pose_or_built_copy_outside_its_owner` is a scan of the source. It named two lines:

| Line | Came with | On `origin/main` |
|---|---|---|
| `tests/test_rtclient_cone.py:22`, named pose key `home` | `2e930da51`, on `main` | red there too: run at `f5337802e` and at `d7f3df9d2`, 1 failed, 2 passed, this line only |
| `tests/test_move_jobs.py:29`, built home z 32.5 as a literal | the train's Move job record commit (`ca214448c`, now `6b94c0d5d`) | the file is not on `main` |

The train's head commit removes both: 3 passed at `5f9712374`. I had a fix of the second line of my own and dropped it, unpushed.

`main` itself stays red on this file until the train lands.
How the first line got there: `test_pose_sot.py` reads the whole repo but has no `SELECTED_BY`, so `source.affected` does not select it for `2e930da51` (27 other files are selected).
The next copy of a pose can land the same way. Not changed here, since it is not the train's.

## Red 2: `tests/test_move_job_emu.py`, acceptance 4 (red only because this session is root on Linux)

`test_4_an_unwritable_journal_...` makes the journal read-only with mode 0444 and expects the Move to be refused. Root passes every mode check, and Linux Python has no `os.chflags`, which
is the test's second lock on macOS. So the write succeeded:

    AssertionError: a Move with the journal unwritable was admitted: {'type': 'planned', ..., 'job': '...-2'}

Proof: the same commit, machine and user, with only root's right to pass a file's mode taken away (`setpriv --bounding-set=-dac_override,-dac_read_search`): 1 passed. The product refuses
the Move as the contract says. The other 7 tests of the file passed. The file is not on `main`, so there is nothing to compare there.

The train now skips this test for root, declared with `allowed(...)`. At `5f9712374`: 7 passed, 1 skipped, and `tests/test_skip_rules.py` 7 passed. (The first form of that commit,
`535767ff5`, had the skip undeclared: `test_skip_rules.py`, a step of `tools/lint.sh`, was red there. The amended commit has it right.)

## `cloud/train-fix-2`: optional

`d641c158b`, "test_move_job_emu: the unwritable-journal test runs for root too, its hub held to file modes".

It takes the skip out and starts the test's hub behind `MODES_HOLD`, which the train already has for the deploy scripts' tests (`f1c215b96`). As root the hub then runs without the right
to pass a file's mode; for a normal user nothing changes. What it buys: acceptance 4 runs in cloud sessions too, and since `source.cloudgreen` never counts a file with a skipped test as
green, the Macs no longer have to repeat this file (about 4 min) after a green cloud run. 2 files, 3 lines added, 5 removed, no assertion touched.

| Check | `5f9712374` | `d641c158b` |
|---|---|---|
| `tests/test_move_job_emu.py` | 7 passed, 1 skipped | 8 passed |
| `tests/test_skip_rules.py` | 7 passed | 7 passed |
| `tests/test_move_job_control_emu.py`, the other user of that hub | not run | 1 passed |
| All 21 files the fix reaches, plus `test_skip_rules.py` and `test_pose_sot.py` | not run | 23 files green, 934 tests, 0 skipped |
| `sh tools/lint.sh` | not run | exit code 0 |
| `tools/test_weaken_check.py` | - | exit code 0 |

The right-hand column, but for the last row, ran on `c96dd44f7`, the same change on top of `535767ff5`. Its tree is identical to that of `d641c158b` (`d7ab22c1e`).

## Left for the Macs from this shard

`source.cloudgreen left` names 8 of the 128 files, since they changed or were red or skipped here. I ran them on the later commits, but those runs are in no pushed verdict, so `ship.sh`
will run them again.

| File | Here |
|---|---|
| `tests/test_pose_sot.py`, `tests/test_entrypoints.py`, `tests/test_hub_startup_heavy_imports.py`, `tests/test_assets_cache.py`, `tests/test_estimate.py`, `tests/test_strict_gate.py` | green |
| `tests/test_move_job_emu.py` | 7 passed, 1 skipped for root (8 passed with the fix) |
| `tests/test_assets_pull_lock.py` | 8 passed, 2 skipped for root |

Not run: timing files, node tests, macOS. The fix was not run on a Mac or as a normal user; `MODES_HOLD` is an empty list there, so the hub's command line is the one from before.
