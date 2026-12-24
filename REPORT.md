DONE

# Shard 4/6 of `train-1224`: green, nothing to fix

Tested commit: `1ef8e74932ea5283dd452844077e9facc2dfb796`, 97 commits on top of `origin/main` at `f5337802e`.
Verdict: `cloud/green-train-1224-4of6` (`6a0811419`), exit code 0.
Machine: a cloud container, Linux x86_64, 4 CPUs, 15 GiB, root, after `npm run bootstrap` (exit code 0). The shard took 14 min 52 s, 4 files at a time.

## Counts

| | |
|---|---|
| Files the train reaches (files that are all timing tests left out by the tool) | 765 |
| Files in this shard | 127 |
| Red twice | 0 |
| Red once, green on the rerun | 0 |
| Tests that ran, all passed | 962 |
| Tests skipped | 1, in 1 file |

## Red files

None, so no file was run on `origin/main` for comparison.

## Fix commits

None. `cloud/train-fix-4` was not pushed.

## Left for the Macs from this shard

`uv run python -m source.cloudgreen left train-1224 <the 127 files>` prints one file, because a file with a skipped test does not count as green:

- `tests/test_rawlog_golden.py` (3 passed, 1 skipped): `test_rust_clock_is_the_clock_time_monotonic_reads` needs macOS, where `time.monotonic()` reads `CLOCK_MONOTONIC_RAW`. The train does not change this file, so the skip is not the train's.

## Not covered here

- Timing tests: none are in these 127 files (`--collect-only -m timing` selects 0 of 963), so nothing was left out silently.
- The node tests and the lint gate are not part of a shard and were not run.
- Each file ran once. A test that fails only now and then can still be in this shard.
