DONE

# Shard 3/6 of `train-1224`

Tested commit: `1ef8e74932ea5283dd452844077e9facc2dfb796`, on `origin/main` `f5337802e` (its merge base).
Machine: Linux x86_64 container, 4 CPUs, 15 GiB, root, no `jobdesk`. Run: `source.cloudgreen run train-1224 --shard 3/6`, 4 files at a time, 14 min 41 s.

**Result: one red file, caused by the train, fixed by one commit on `cloud/train-fix-3`. No product code changed.**

## Counts

| | |
|---|---|
| Files in the shard | 128 of the 765 the branch reaches |
| Not red | 127 |
| Red twice | 1: `tests/test_balance_evals.py` |
| Red once, then green on the rerun | 0 |
| Tests | 1183 ran (1 of them failed), 1 skipped |

Verdict: `cloud/green-train-1224-3of6` (`750ee5f46`). It is the verdict on `1ef8e7493`, before the fix, so it still lists `tests/test_balance_evals.py` as red.

## Red: `tests/test_balance_evals.py`

`test_a_run_counts_the_rail_by_where_the_ball_is_on_the_plate_in_the_frames_that_saw_it`; the file's other 4 tests pass.

    bench/ballrun.py:397: in analyse
        line, late = lag(run, tape.run_meta(document.header).get("law") or {}, float(t[0]), float(t[-1]))
    E   AttributeError: 'types.SimpleNamespace' object has no attribute 'header'

**Cause: the train, commit `36909939a`** ("tape, ballrun: every tick keeps the age of the command ..."). It made `ballrun.analyse` read the tape's `header` and the
run's `aim_age_ms`. The test was already on `main` (`21ed2fae8`), with `SimpleNamespace` stand-ins that name only the fields `analyse` read before. The commit
adapted six other test files but not this one.

It is not Linux, root or a slow machine. The same test, same container:

| Commit | Result |
|---|---|
| `f5337802e` (`origin/main`) | 1 passed |
| `bacbb807f` (parent of `36909939a`) | 1 passed |
| `36909939a` | 1 failed |
| `1ef8e7493` (head of the train) | 1 failed |
| `57fbdb688` (the fix) | 1 passed |

**The product code is right.** A tape that was read back always has both fields: `TapeFile.header` is `{}` by default and `RunLog.aim_age_ms` is `None` when the tape
kept none, and `analyse` handles both. So the test was fixed, not `bench/ballrun.py`.

On `origin/main` I compared this one test, not the whole file: that worktree had no `web/assets`, and three of the file's other tests need them.

## Fix: `cloud/train-fix-3`, one commit on `1ef8e7493`

`57fbdb688` test_balance_evals: the rail test reads a tape of the real types, so it has the header and the command ages

- The test builds a real `TapeFile` and a real `RunLog` instead of the two stand-ins. A later field with a default is then there by itself. The assertion is unchanged.
- The test still tells right from wrong: with the rail counted from the distance to the target instead of the plate's centre (a mutant, not pushed), it fails with
  `{'contacts': 0, 'secs': 0.0}`.
- Run on the fix, all green: `test_balance_evals` 5 passed, and the three files that the selection reaches from it: `test_envelope_contract` 2, `test_private_reach_ratchet` 1,
  `test_verbs_parity` 6.
- `npm run lint` on the fix: every step ok, exit code 0 (296 s). It judges `origin/main..HEAD`, so this covers the train's 97 commits too.

## Skipped here, so it still has to run on a Mac

`tests/test_thread_qos.py`: 1 test, "QoS classes are macOS's". Nothing in this file ran here.

## What the Macs still run of this shard

With the fix on top, `source.cloudgreen left train-1224 <the 128 files>` prints 5 files (123 are green from the cloud): `test_balance_evals`, `test_envelope_contract`,
`test_private_reach_ratchet`, `test_verbs_parity` and `test_thread_qos`. The first four passed here on the fix commit, but that run is not in the pushed verdict.
