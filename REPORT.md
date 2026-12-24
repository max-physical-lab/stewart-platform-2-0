DONE

# Shard 1/6 of `train-1224`

Tested commit: `1ef8e74932ea5283dd452844077e9facc2dfb796`, on `origin/main` `f5337802e` (its merge base).
Machine: Linux x86_64 container, 4 CPUs, 15 GiB, root, no `jobdesk`. Run: `source.cloudgreen run train-1224 --shard 1/6`, 4 files at a time.

**Result: one red file. The train causes it (`9913fbed4`, the new rolling law). A fix is on `cloud/train-fix-1`; it changes the balance law, so read "What the fix
costs" before it is merged.**

**When it is needed: together with the rolling law, not before.** `train-1225` landed in `main` without that law, and passes this file without the fix. The law is now on
`batch-1224b` (`45adeb417`). That branch is green here only because it left `main` before the red test was written. Measured on `main` at `78ab059f6`:

| Code | `test_balance_target` and `test_pointplan` |
|---|---|
| `main` + `45adeb417` | 1 failed (the same test, the same 128.90288768625214), 56 passed |
| `main` + `45adeb417` + the fix | 59 passed |

## Counts

| | |
|---|---|
| Files in the shard | 128 of the 765 the branch reaches |
| Not red | 127 |
| Red twice | 1: `tests/test_balance_target.py` |
| Red once, then green on the rerun | 0 |
| Tests | 1384 ran (1 of them failed), 2 counted as skipped |

Verdict: `cloud/green-train-1224-1of6` (`5acc844d0`). It is the verdict on `1ef8e7493`, before the fix, so it still lists the file as red.

The two "skipped" are not about macOS. `tests/test_arrays.py`: one test cannot run as root ("root writes through mode 0o500"). `tests/test_ident_validate.py`: one known xfail
(#1837), which the junit count takes for a skip. By the tool's rule both files still run on a Mac.

## Red: `tests/test_balance_target.py`

`test_targets_told_before_the_ball_arrives_keep_it_off_the_rail_on_the_bench_too`; the file's other 6 tests pass.

    out = float(np.hypot(*log["pos"].T).max())
    assert out < plate_radius_mm(plant) - realtarget.EDGE_MARGIN_MM, out
    E   AssertionError: 128.90288768625214   (the rail is at 120)

It is not Linux, root or a slow machine: the number is the same to the last digit loaded, alone, and on another session's machine (`review/run-t1225-reds`). Same container:

| Code | The file |
|---|---|
| `f5337802e` (`origin/main` when the train was cut) | 7 passed |
| `1ef8e7493` (the train) | 1 failed, 6 passed |
| the train with only `9913fbed4` reverted | 7 passed |
| `c1c9b076f` (the fix) | 7 passed |

**Cause: two lines of work that are each green alone.** The way planner of #1911 is on `main` and was tuned on a tennis ball that breaks loose at 3.9° (`roll_s` 2.3e-3).
`9913fbed4` has a ball that has lain hold to 7.2° (`roll_s` 4.2e-3), as measured on REAL. That number alone does it, not the new aging law:

| `roll_s` | on `main`'s code | on the train's code |
|---|---|---|
| 2.3e-3 (3.9°) | 102.6 mm | 102.6 mm |
| 4.2e-3 (7.2°) | 128.9 mm | 128.9 mm |

What happens: the planned way goes on while the ball still lies. The law chases it, so the plate leans on past what the ball needs (1257 mm/s² of tilt; 7.2° is 793). The ball leaves at
296 mm/s where the way asks for 177, the plate at its rate bound needs 0.25 s to come back, and the ball passes the rail. All four seeds tried fail (124.5 to 128.9 mm).
The ball at 7.2° is the measured one, so on REAL this is the law's fault to expect, not the test's.

## Fix: `cloud/train-fix-1`, one commit on `1ef8e7493`

`c1c9b076f` A way waits for a ball that static friction holds, until it sets off (`control/balancer.py`, 2 tests, 1 passage of `docs/balance-limits.md`)

- The way's clock stands, 3 mm ahead of the ball, while the ball is held under a leaning plate. It is not waited for when its target is within `rest`, where it may stay. A target told
  before it has set off is planned for from where it lies.
- The red test: 128.9 to 105.8 mm; seeds 0 to 3: 105.2 to 105.8 mm. No test was changed or skipped.
- The two new unit tests catch each of four planted faults: no wait, no `rest` exemption, going on from a way not set off on, never setting off. The first new test is red on the train.
- The 84 files the fix reaches (1643 tests): 83 not red. The other, `tests/test_balance_evals.py`, is red on the train too and is fixed by `cloud/train-fix-3`. That run was
  on an earlier, unpushed version; the pushed one only splits one function of it, and the simulated logs of the two are the same bits (3 runs compared). On the pushed code `test_balance_target`,
  `test_pointplan` and `test_balancer` ran again: 71 passed. `npm run lint` on it: every step ok, exit code 0.
- Tried and dropped: a wider `ON_WAY_MM` (no effect), a new way once the ball is loose (116 to 123 mm: too late), a wait 5 to 12 mm ahead (106 to 122 mm, no better on the card).

## What the fix costs

`evals.randomballs`, the train against the fix, the same balls. Differences are the mean per ball with a 95 % bootstrap interval.

80 balls (seeds 0 to 79), 6 targets, 4 s each:

| | Train | Fix | Difference |
|---|---|---|---|
| Balls passed | 73 | 75 | |
| Targets settled, of 480 | 469 | 472 | |
| Rail contacts | 0 | 0 | |
| Farthest out, mm | 86.7 | 85.5 | -1.26 [-1.42, -1.11] |
| Peak tilt, ° | 9.21 | 7.51 | -1.70 [-1.90, -1.50] |
| Overshoot, mm | 5.62 | 4.68 | -0.94 [-1.04, -0.84] |
| Settling, s, mean | 1.17 | 1.25 | +0.08 [0.00, 0.15] |
| Settling, s, median / 90th percentile | 0.96 / 1.78 | 1.13 / 1.69 | |
| Final error, mm | 4.04 | 3.88 | -0.16 [-0.37, +0.07] |

The balls not passed are sticky ones on both sides (they break loose at 4.9 to 7.2°) that end 10.1 to 13.0 mm off, where 10 is allowed. The first 40 balls alone read 40 to 38 and the next 40
read 33 to 37, so neither difference in passes says anything.

40 balls (seeds 0 to 39), 8 targets 0.6 s apart. The card counts no passes at this pace, so only the rail and the effort count:

| | Train | Fix | Difference |
|---|---|---|---|
| Rail contacts | 0 | 0 | |
| Farthest out, mm, mean / worst | 68.4 / 100.9 | 68.5 / 93.2 | +0.13 [-2.39, +2.64] |
| Peak tilt, ° | 8.21 | 9.16 | +0.95 [+0.21, +1.78] |
| Peak crank acceleration, deg/s² | 1077 | 1134 | +57 [+2, +111] |

So the cost is about 0.17 s on the median settling, and about 1° more tilt when targets come faster than the ball can settle. Overshoot, tilt and distance out are better on targets it has time for.

## Before anyone merges it

- It was judged in simulation only. Nothing here ran on REAL.
- The wait ends because the filter's bias winds the tilt up until the ball breaks loose. With that bias forced to zero (a point-ball model, not the served law) the ball never starts. A change to
  the filter's integral action (`KFSpec.bias_walk`) has to keep this in mind.
- `mode-path`, `three-modes` and `law-edge-lab` still have the 3.9° ball, so they cannot show this fault.
- It applies cleanly on `main` at `78ab059f6`, also with `45adeb417` on it. `batch-1224b` as it stands conflicts in its three files, because its
  `Balancer._way` is older than `main`'s: bring it up to `main` first. `mode-path` and `three-modes` conflict in the same files because theirs is newer (it also throws the ball): there
  the wait has to be carried over by hand.

## What the Macs still run of this shard

With the fix on top, `source.cloudgreen left train-1224 <the 128 files>` prints 15 files (113 are green from the cloud). 13 of them were green here in the run named above, which is not in the
pushed verdict; the other two are `test_arrays` and `test_ident_validate`, above.
