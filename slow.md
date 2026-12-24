# The slowest test files made fast without losing what they check

Branch: `cloud/slow-tests`, cut from `origin/train-1225` (it already holds a change that lets the emulated machine run at full speed; work on top of it). Report: `review/slow-tests`. Rules: `common.md`.

## Goal
A push should be judged in a few minutes on many machines, so the total test time and the longest single test are what counts. `slowest.txt` on this branch lists the slowest files (seconds of one core in a cloud machine, on `train-1224`): 67 files hold 65 % of 18,400 s. The first two: `tests/test_fault_matrix_emu.py`, 1177 s; `tests/test_ident_servo.py`, 649 s for 10 tests.

## Wanted
- Measure first: the slowest files again on this branch, per test, with a profile of where the time goes (`--durations=0`, py-spy or cProfile): compute, waiting on a real clock, starting processes, building the same fixture again.
- Then make them faster by cause, the largest gain first: a wait on the wall clock that can be simulated time; a fixture built once per test that is the same every time; a sweep that proves nothing more with 500 points than with 50 (show it: the mutant that the test exists for is still caught); a product function that is simply slow (fix it there, that also helps the product, unless it belongs to motor, firmware or fault handling: then file an issue instead).
- For every file you change: what it guards stays guarded. Break the product code in the way the test is for, and show that it still goes red. No test deleted, skipped or marked away to win time.
- Tests that are red once and green on a second run: look for them while you measure (three runs of the slowest twenty, four at a time as the gate does). Fix the cause, or file an issue with the numbers.
- Stop when the next gain is small; say what the new total and the new longest test are.

## Limits
Another session owns `source/cloudgreen.py`, `tools/ship.sh`, `tools/lint.sh`, `tools/test-one.sh`; a second one `tools/bootstrap.sh`, `tools/products-*`, `source/assetsfresh.py`. Do not touch those. One commit per cause, so that they can be taken one by one. Push after each commit that is green with lint.
